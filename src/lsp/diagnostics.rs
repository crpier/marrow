//! Validate pushed diagnostics against the exact text sent to this server instance.
mod live;
pub(super) use live::Live;

use super::{Encoding, Source, line_text, uri_path};
use crate::document::{Diagnostic, DiagnosticBatch, Severity};
use crop::Rope;
use serde_json::Value;
use std::{
    collections::{HashMap, HashSet},
    path::{Path, PathBuf},
    sync::Arc,
};

const MAX_DIAGNOSTICS: usize = 256;
// Once this fills up, require verified results instead of evicting history.
const MAX_CLOSED_PATHS: usize = 1024;

#[derive(Clone, Default)]
pub struct Diagnostics {
    files: HashMap<PathBuf, Tracked>,
    closed: Arc<HashSet<PathBuf>>,
    changed_component: bool,
    pub(super) generation: u64,
}

#[derive(Clone)]
struct Tracked {
    version: u64,
    revision: u64,
    text: Rope,
    encoding: Encoding,
    unversioned: bool,
    latest: Option<Arc<DiagnosticBatch>>,
    action_context: Arc<[(usize, usize, Value)]>,
}

pub(super) struct Publication<'a> {
    path: PathBuf,
    file: Tracked,
    items: &'a [Value],
}

pub(super) struct Decoded {
    path: PathBuf,
    version: u64,
    unversioned_allowed: bool,
    issues: Vec<Diagnostic>,
    action_context: Vec<(usize, usize, Value)>,
}

impl Diagnostics {
    pub(crate) fn latest(&self, path: &Path) -> Option<&Arc<DiagnosticBatch>> {
        self.files.get(path)?.latest.as_ref()
    }

    fn invalidate_templates(&mut self, path: &Path) {
        if path.extension().is_some_and(|ext| ext == "ts") {
            self.changed_component = true;
            for (path, file) in &mut self.files {
                if path.extension().is_some_and(|ext| ext == "html") {
                    file.unversioned = false;
                }
            }
        }
    }

    pub(super) fn track(&mut self, source: &Source, version: u64, encoding: Encoding) {
        let latest = self.latest(&source.path).cloned();
        self.generation += 1;
        // A clean reopen can have a nonzero revision. Only trust a first snapshot on
        // this connection: didClose cannot fence late pushes from a previous open.
        let unversioned = !source.dirty
            && !self.files.contains_key(&source.path)
            && self.closed.len() < MAX_CLOSED_PATHS
            && !self.closed.contains(&source.path)
            && !(self.changed_component
                && source.path.extension().is_some_and(|ext| ext == "html"));
        if !unversioned {
            self.invalidate_templates(&source.path);
        }
        self.files.insert(
            source.path.clone(),
            Tracked {
                version,
                revision: source.revision,
                text: source.text.clone(),
                encoding,
                unversioned,
                latest,
                action_context: Arc::default(),
            },
        );
    }

    pub(super) fn code_action_context(
        &self,
        path: &Path,
        revision: u64,
        line: usize,
    ) -> Vec<Value> {
        self.files
            .get(path)
            .filter(|file| file.revision == revision)
            .map_or_else(Vec::new, |file| {
                file.action_context
                    .iter()
                    .filter(|(first, last, _)| (*first..=*last).contains(&line))
                    .map(|(_, _, raw)| raw.clone())
                    .collect()
            })
    }

    pub(super) fn close(&mut self, path: &Path) -> bool {
        self.generation += 1;
        self.invalidate_templates(path);
        if self.closed.len() < MAX_CLOSED_PATHS {
            Arc::make_mut(&mut self.closed).insert(path.to_owned());
        }
        self.files
            .remove(path)
            .is_some_and(|file| file.latest.is_some())
    }

    pub(super) fn prepare<'a>(&self, params: &'a Value) -> Option<Publication<'a>> {
        let uri = params["uri"]
            .as_str()
            .filter(|uri| uri.len() <= 16 * 1024)?;
        let path = uri_path(uri)?;
        let file = self.files.get(&path)?;
        if match &params["version"] {
            Value::Null => !file.unversioned,
            version => version.as_u64() != Some(file.version),
        } {
            return None;
        }
        Some(Publication {
            path,
            file: file.clone(),
            items: params["diagnostics"].as_array()?,
        })
    }

    pub(super) fn publish(&mut self, decoded: Decoded) -> bool {
        let Some(file) = self.files.get_mut(&decoded.path).filter(|file| {
            file.version == decoded.version && file.unversioned == decoded.unversioned_allowed
        }) else {
            return false;
        };
        file.latest = Some(Arc::new(DiagnosticBatch {
            revision: file.revision,
            issues: Arc::from(decoded.issues),
        }));
        file.action_context = decoded.action_context.into();
        true
    }
}

impl Publication<'_> {
    pub(super) fn decode(self) -> Decoded {
        let mut issues = Vec::new();
        let mut action_context = Vec::new();
        let mut remaining = 64 * 1024;
        for item in self.items.iter().take(MAX_DIAGNOSTICS) {
            if let Some((issue, end_line)) = self.file.decode(item) {
                // Preserve server-owned diagnostic codes/data for explicit quick fixes.
                if remaining > 0 {
                    let bytes = item.to_string().len();
                    if bytes <= remaining {
                        remaining -= bytes;
                        action_context.push((issue.line, end_line, item.clone()));
                    }
                }
                issues.push(issue);
            }
        }
        issues.sort_by_key(|issue| {
            (
                issue.line,
                issue.range.start,
                issue.range.end,
                issue.severity,
            )
        });
        Decoded {
            path: self.path,
            version: self.file.version,
            unversioned_allowed: self.file.unversioned,
            issues,
            action_context,
        }
    }
}

impl Tracked {
    fn offset(&self, position: &Value) -> Option<(usize, usize)> {
        let line = usize::try_from(position["line"].as_u64()?).ok()?;
        let character = usize::try_from(position["character"].as_u64()?).ok()?;
        if character > 64 * 1024 {
            return None;
        }
        let content = line_text(&self.text, line)?;
        let column = self.encoding.byte_column(content, character)?;
        let start = if line == self.text.line_len() {
            self.text.byte_len()
        } else {
            self.text.byte_of_line(line)
        };
        Some((line, start + column))
    }

    fn decode(&self, item: &Value) -> Option<(Diagnostic, usize)> {
        let (line, start) = self.offset(&item["range"]["start"])?;
        let (end_line, end) = self.offset(&item["range"]["end"])?;
        if end < start {
            return None;
        }
        let severity = match item["severity"].as_u64() {
            Some(1) | None => Severity::Error,
            Some(2) => Severity::Warning,
            Some(3) => Severity::Information,
            Some(4) => Severity::Hint,
            _ => return None,
        };
        let message: String = item["message"].as_str()?.chars().take(2048).collect();
        if message.trim().is_empty() {
            return None;
        }
        let source = item["source"]
            .as_str()
            .filter(|text| !text.is_empty())
            .map(|text| text.chars().take(80).collect());
        Some((
            Diagnostic {
                range: start..end,
                line,
                severity,
                message,
                source,
            },
            end_line,
        ))
    }
}

#[derive(Clone, Default)]
pub struct Events {
    pub progress: super::Progress,
    pub diagnostics: Diagnostics,
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn first_clean_open_can_have_a_nonzero_revision_but_reuse_needs_a_version() {
        let mut files = Diagnostics::default();
        let mut source = Source {
            path: PathBuf::from("/tmp/app.ts"),
            text: Rope::from("a"),
            revision: 6,
            dirty: false,
        };
        let mut payload = json!({"uri":"file:///tmp/app.ts", "diagnostics":[]});
        files.track(&source, 7, Encoding::Utf16);
        let first = files.prepare(&payload).unwrap().decode();
        files.close(&source.path);
        source.revision += 1;
        files.track(&source, 8, Encoding::Utf16);
        assert!(!files.publish(first));
        assert!(files.prepare(&payload).is_none());
        payload["version"] = json!(8);
        assert!(files.prepare(&payload).is_some());
    }

    #[test]
    fn component_edits_also_invalidate_unversioned_template_publications() {
        let mut files = Diagnostics::default();
        let template = Source {
            path: PathBuf::from("/tmp/app.html"),
            text: Rope::from("{{ name }}"),
            revision: 0,
            dirty: false,
        };
        let component = Source {
            path: PathBuf::from("/tmp/app.ts"),
            text: Rope::from("const x = 1"),
            revision: 1,
            dirty: true,
        };
        let payload = json!({"uri":"file:///tmp/app.html", "diagnostics":[]});
        files.track(&template, 1, Encoding::Utf16);
        let stale = files.prepare(&payload).unwrap().decode();
        files.track(&component, 2, Encoding::Utf16);
        assert!(!files.publish(stale));
        assert!(files.prepare(&payload).is_none());
        let mut reversed = Diagnostics::default();
        reversed.track(&component, 2, Encoding::Utf16);
        reversed.track(&template, 1, Encoding::Utf16);
        assert!(reversed.prepare(&payload).is_none());
    }

    #[test]
    fn diagnostics_use_synced_positions_and_recheck_the_version_after_decode() {
        let mut files = Diagnostics::default();
        let mut source = Source {
            path: PathBuf::from("/tmp/space name.rs"),
            text: Rope::from("😀\r\nabc\r\n"),
            revision: 0,
            dirty: false,
        };
        files.track(&source, 1, Encoding::Utf16);
        let payload = json!({"uri":"file:///tmp/space%20name.rs","version":1,"diagnostics":[
            {"range":{"start":{"line":0,"character":0},"end":{"line":0,"character":2}},"message":"hello"},
            {"range":{"start":{"line":0,"character":1},"end":{"line":0,"character":2}},"message":"half a surrogate"},
            {"range":{"start":{"line":1,"character":0},"end":{"line":2,"character":0}},"severity":2,"message":"through EOF"}
        ]});
        let first = files.prepare(&payload).unwrap().decode();
        assert_eq!(first.issues.len(), 2);
        assert_eq!(first.issues[0].range, 0..4);
        assert_eq!(first.issues[1].range, 6..11);
        assert!(files.publish(first));
        assert_eq!(files.latest(&source.path).unwrap().issues.len(), 2);
        let in_flight = files.prepare(&payload).unwrap().decode();
        source.revision = 1;
        source.dirty = true;
        files.track(&source, 2, Encoding::Utf16);
        assert!(!files.publish(in_flight));
        assert!(files.prepare(&payload).is_none());
        let mut unversioned = payload;
        unversioned["version"] = Value::Null;
        assert!(files.prepare(&unversioned).is_none());
        assert_eq!(files.latest(&source.path).unwrap().revision, 0);
    }
}
