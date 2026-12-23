//! Completion requests and validation of caret edits and same-file imports.
use super::{Client, Encoding, Language, Source, file_uri, line_text};
use crate::{
    document::Edit,
    workspace::completion::{Candidate, Import, Kind},
};
use crop::Rope;
use serde_json::{Value, json};
use std::{collections::HashSet, io, path::Path, time::Duration};
use tokio::{
    sync::{oneshot, watch},
    time::{Instant, timeout, timeout_at},
};

const MAX_ITEMS: usize = 2048;
const MAX_EDIT: usize = 1024;
const STARTUP_RETRY_WINDOW: Duration = Duration::from_secs(8);

pub struct CompletionRequest {
    pub(crate) id: u64,
    pub(crate) source: Source,
    pub(crate) start: usize,
    pub(crate) cursor: usize,
    pub(crate) trigger: Option<char>,
    pub(crate) retry_for: Option<watch::Receiver<Option<bool>>>,
    pub(crate) resolve: Option<Box<Value>>,
}

impl CompletionRequest {
    pub fn id(&self) -> u64 {
        self.id
    }
    pub fn is_resolve(&self) -> bool {
        self.resolve.is_some()
    }
    pub fn path(&self) -> &Path {
        &self.source.path
    }
    pub fn unavailable(self) -> CompletionResponse {
        CompletionResponse {
            id: self.id,
            items: Vec::new(),
            startup_retry: None,
        }
    }
}

pub struct CompletionResponse {
    pub(crate) id: u64,
    pub(crate) items: Vec<Candidate>,
    pub(crate) startup_retry: Option<StartupRetry>,
}

/// One chance to retry against the same server, without occupying the LSP client.
pub struct StartupRetry {
    request: CompletionRequest,
    ready: watch::Receiver<Option<bool>>,
    deadline: Instant,
}

impl StartupRetry {
    pub fn id(&self) -> u64 {
        self.request.id
    }

    pub async fn wait(&mut self) -> bool {
        timeout_at(
            self.deadline,
            self.ready.wait_for(|status| *status == Some(true)),
        )
        .await
        .is_ok_and(|ready| ready.is_ok())
    }

    pub fn into_request(self) -> CompletionRequest {
        CompletionRequest {
            retry_for: Some(self.ready),
            ..self.request
        }
    }
}

pub(super) struct Provider {
    triggers: Vec<char>,
    resolves: bool,
}

impl Provider {
    pub(super) fn parse(value: &Value) -> Option<Self> {
        let options = value.as_object()?;
        let triggers = options
            .get("triggerCharacters")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .take(32)
            .filter_map(|value| {
                let mut chars = value.as_str()?.chars();
                let ch = chars.next()?;
                chars.next().is_none().then_some(ch)
            })
            .collect();
        Some(Self {
            triggers,
            resolves: options.get("resolveProvider").and_then(Value::as_bool) == Some(true),
        })
    }

    fn context(&self, trigger: Option<char>) -> Value {
        match trigger.filter(|ch| self.triggers.contains(ch)) {
            Some(ch) => json!({"triggerKind": 2, "triggerCharacter": ch.to_string()}),
            None => json!({"triggerKind": 1}),
        }
    }
}

impl Client {
    pub fn can_complete(&self, path: &Path) -> bool {
        self.server.as_ref().is_some_and(|server| {
            server.completion.is_some() && !server.connection.closed() && server.owns(path)
        })
    }

    pub async fn complete(
        &mut self,
        request: CompletionRequest,
        sources: Vec<Source>,
        mut canceled: oneshot::Receiver<()>,
    ) -> CompletionResponse {
        let ready = self.server.as_ref().and_then(|server| {
            let ready = server.connection.readiness();
            (server.language == Language::Rust
                && request.resolve.is_none()
                && request.retry_for.is_none()
                && *ready.borrow() != Some(true))
            .then(|| ready.clone())
        });
        let items = match self.complete_inner(&request, &sources, &mut canceled).await {
            Ok(items) => items,
            Err(error) => {
                if !matches!(
                    error.kind(),
                    io::ErrorKind::Interrupted | io::ErrorKind::InvalidInput
                ) {
                    self.discard_server(); // A failed write can leave an incomplete frame.
                }
                Vec::new()
            }
        };
        CompletionResponse {
            id: request.id,
            items,
            startup_retry: ready.map(|ready| StartupRetry {
                request,
                ready,
                deadline: Instant::now() + STARTUP_RETRY_WINDOW,
            }),
        }
    }

    async fn complete_inner(
        &mut self,
        request: &CompletionRequest,
        sources: &[Source],
        canceled: &mut oneshot::Receiver<()>,
    ) -> io::Result<Vec<Candidate>> {
        let Some(server) = &mut self.server else {
            return Ok(Vec::new());
        };
        if request
            .retry_for
            .as_ref()
            .is_some_and(|ready| !ready.same_channel(server.connection.readiness()))
        {
            return Ok(Vec::new());
        }
        if !server.owns(request.path()) {
            return Ok(Vec::new());
        }
        let wanted = server.bounded_sources(sources).await;
        let Some(provider) = &server.completion else {
            return Ok(Vec::new());
        };
        let source = &request.source;
        if !wanted
            .iter()
            .any(|doc| doc.path == source.path && doc.revision == source.revision)
        {
            return Ok(Vec::new());
        }
        let (method, params) = match &request.resolve {
            Some(item) if provider.resolves => ("completionItem/resolve", Value::clone(item)),
            Some(_) => return Ok(Vec::new()),
            None => (
                "textDocument/completion",
                json!({"textDocument": {"uri": file_uri(&source.path)},
                "position": server.encoding.position(&source.text, request.cursor),
                "context": provider.context(request.trigger)}),
            ),
        };
        let resolves = provider.resolves;
        // Finish writes before honoring cancellation so framing and sync stay intact.
        timeout(Duration::from_secs(2), server.sync(wanted.into_iter())).await??;
        if canceled.try_recv().is_ok() {
            return Ok(Vec::new());
        }
        let id = timeout(
            Duration::from_millis(250),
            server.connection.start_request(method, params),
        )
        .await??;
        tokio::select! {
            biased;
            _ = &mut *canceled => {},
            result = timeout(Duration::from_secs(2), server.connection.reply(id)) => {
                if let Ok(reply) = result {
                    // A refused or obsolete resolve must not insert a name without its import.
                    return match reply {
                        Ok(value) => Ok(if let Some(item) = &request.resolve {
                            decode_resolved(request, server.encoding, item, value)
                        } else {
                            decode(request, server.encoding, &value, resolves)
                        }),
                        Err(_) if request.resolve.is_some() => Ok(Vec::new()),
                        Err(error) => Err(error),
                    };
                }
            }
        }
        timeout(
            Duration::from_millis(250),
            server
                .connection
                .notify("$/cancelRequest", json!({"id": id})),
        )
        .await??;
        Ok(Vec::new())
    }
}

fn text(value: &Value, limit: usize) -> Option<&str> {
    value.as_str().filter(|text| {
        !text.is_empty() && text.len() <= limit && !text.chars().any(char::is_control)
    })
}

// A restarted TypeScript server can reuse a numeric cache ID. The echoed
// item label alone doesn't identify the entry looked up by that server.
fn matches_ts_resolution(path: &Path, original: &Value, reply: &Value) -> bool {
    let data = &reply["data"];
    if data["file"]
        .as_str()
        .is_some_and(|file| Path::new(file) != path)
    {
        return false;
    }
    let source = original["detail"].as_str();
    if !data["entryNames"].is_null() {
        let entry = &data["entryNames"][0];
        let name = if source.is_some() {
            &entry["name"]
        } else {
            entry
        };
        if *name != original["label"] {
            return false;
        }
    }
    if let Some(line) = reply["detail"].as_str().and_then(|s| s.lines().next())
        && line.starts_with("Auto import from ")
    {
        return source.is_some_and(|source| {
            line == format!("Auto import from '{source}'")
                || line == format!("Auto import from \"{source}\"")
        });
    }
    true
}

fn decode_resolved(
    request: &CompletionRequest,
    encoding: Encoding,
    original: &Value,
    mut reply: Value,
) -> Vec<Candidate> {
    if reply["label"] != original["label"] || !reply["command"].is_null() {
        return Vec::new();
    }
    let js = Language::for_path(request.path()) == Some(Language::JsTs);
    if js && !matches_ts_resolution(request.path(), original, &reply) {
        return Vec::new();
    }
    // Resolve may supply the import edits, but may not replace the caret edit
    // or change which symbol the user chose.
    let mut item = original.clone();
    item["additionalTextEdits"] = reply["additionalTextEdits"].take();
    // Keep TypeScript's module detail for import validation. Only the resolved
    // declaration is eligible for call synthesis, under the same context checks
    // as a signature supplied with the initial list.
    let signature = reply["detail"]
        .as_str()
        .filter(|value| js && value.len() <= 512)
        .and_then(|detail| {
            if original["detail"].is_null() {
                Some(detail)
            } else {
                detail
                    .strip_prefix("Auto import from ")?
                    .split_once('\n')
                    .map(|(_, signature)| signature)
            }
        })
        .filter(|signature| !signature.chars().any(char::is_control));
    decode_items(
        request,
        encoding,
        &Value::Array(vec![item]),
        false,
        signature,
    )
}

fn import_edits(
    request: &CompletionRequest,
    encoding: Encoding,
    start: usize,
    value: &Value,
) -> Option<Vec<Edit>> {
    let source = &request.source.text;
    let offset = |pos: &Value| {
        let line = usize::try_from(pos["line"].as_u64()?).ok()?;
        let content = line_text(source, line)?;
        if content.byte_len() > 16 * 1024 {
            return None;
        }
        let column = usize::try_from(pos["character"].as_u64()?).ok()?;
        let line_start = if line == source.line_len() {
            source.byte_len()
        } else {
            source.byte_of_line(line)
        };
        let byte = line_start + encoding.exact_byte_column(content, column)?;
        is_grapheme_boundary(source, byte).then_some(byte)
    };
    let items = value.as_array()?;
    if items.is_empty() || items.len() > 8 {
        return None;
    }
    let mut edits = Vec::with_capacity(items.len());
    let mut budget: usize = 8 * 1024;
    for item in items {
        let lo = offset(&item["range"]["start"])?;
        let hi = offset(&item["range"]["end"])?;
        let text = item["newText"].as_str()?;
        budget = budget
            .checked_sub(hi.checked_sub(lo)?)?
            .checked_sub(text.len())?;
        // At byte zero both servers prepend import lines before replacing the
        // first word. Only a nonempty prefix gives these edits a clear order.
        let prepend =
            start == 0 && request.cursor > 0 && lo == 0 && hi == 0 && text.ends_with('\n');
        if (!prepend && hi >= start && lo <= request.cursor)
            || (lo == hi && text.is_empty())
            || text
                .chars()
                .any(|ch| ch.is_control() && !matches!(ch, '\r' | '\n' | '\t'))
        {
            return None;
        }
        edits.push(Edit {
            range: lo..hi,
            text: text.into(),
        });
    }
    edits.sort_unstable_by_key(|edit| edit.range.start);
    if edits
        .windows(2)
        .any(|pair| pair[0].range.end >= pair[1].range.start)
    {
        return None;
    }
    Some(edits)
}

/// Outer None rejects a malformed import signal. Never downgrade one to a bare name.
fn import_hint(language: Option<Language>, item: &Value) -> Option<Option<String>> {
    // typescript-language-server caches *every* item. Source display goes in
    // detail (except file extensions); external actions carry a U+FFFF sort prefix.
    if language == Some(Language::JsTs)
        && (item["sortText"]
            .as_str()
            .is_some_and(|s| s.starts_with('\u{ffff}'))
            || (item["kind"] != 17 && !item["detail"].is_null()))
    {
        let source = text(&item["detail"], 256)?.trim();
        if source.is_empty() {
            return None;
        }
        return Some(Some(format!("(import {source})")));
    }
    let detail = &item["labelDetails"]["detail"];
    let raw = detail.as_str().unwrap_or_default().trim();
    let prefix = match language {
        Some(Language::Rust) => "(use ",
        Some(Language::Python) => "(import ",
        _ => "",
    };
    if !prefix.is_empty() && raw.starts_with(prefix) {
        let hint = text(detail, 512)?.trim();
        let module = hint.strip_prefix(prefix)?.strip_suffix(')')?;
        return (!module.trim().is_empty()).then(|| Some(hint.to_owned()));
    }
    if item["data"]["imports"]
        .as_array()
        .is_some_and(|imports| !imports.is_empty())
    {
        return None;
    }
    Some(None)
}

fn decode(
    request: &CompletionRequest,
    encoding: Encoding,
    reply: &Value,
    resolves: bool,
) -> Vec<Candidate> {
    decode_items(request, encoding, reply, resolves, None)
}

fn decode_items(
    request: &CompletionRequest,
    encoding: Encoding,
    reply: &Value,
    resolves: bool,
    resolved_signature: Option<&str>,
) -> Vec<Candidate> {
    let defaults = &reply["itemDefaults"];
    // We don't advertise list defaults. Never silently reinterpret a response
    // that supplies an inherited edit range or snippet format anyway.
    if !defaults["editRange"].is_null()
        || !(defaults["insertTextFormat"].is_null() || defaults["insertTextFormat"] == 1)
    {
        return Vec::new();
    }
    let Some(items) = reply.as_array().or_else(|| reply["items"].as_array()) else {
        return Vec::new();
    };
    let source = &request.source.text;
    let line = source.line_of_byte(request.cursor);
    let Some(content) = line_text(source, line) else {
        return Vec::new();
    };
    // Avoid repeatedly scanning a pathological line for server-supplied ranges.
    if content.byte_len() > 16 * 1024 || !is_grapheme_boundary(source, request.cursor) {
        return Vec::new();
    }
    let line_start = if line == source.line_len() {
        source.byte_len()
    } else {
        source.byte_of_line(line)
    };
    let offset = |pos: &Value| {
        if pos["line"].as_u64()? != line as u64 {
            return None;
        }
        let column = usize::try_from(pos["character"].as_u64()?).ok()?;
        Some(line_start + encoding.exact_byte_column(content, column)?)
    };
    let language = Language::for_path(request.path());
    let line = content.to_string();
    let Some((before, after)) = line.split_at_checked(request.cursor - line_start) else {
        return Vec::new();
    };
    let allow_call = !after.trim_start().starts_with('(')
        && !["from ", "import "]
            .iter()
            .any(|prefix| before.trim_start().starts_with(prefix));
    let mut call_budget: usize = 256 * 1024;
    let mut doc_budget = 512 * 1024;
    let mut resolve_budget: usize = 256 * 1024;
    let mut decoded: Vec<_> = items
        .iter()
        .take(MAX_ITEMS)
        .filter_map(|item| {
            let snippet = item["insertTextFormat"] == 2;
            if !item["command"].is_null()
                || !(item["insertTextFormat"].is_null() || item["insertTextFormat"] == 1 || snippet)
            {
                return None;
            }
            let label = text(&item["label"], 256)?;
            let hint = import_hint(language, item)?;
            let import_label = hint.as_deref();
            let suffix = import_label.or_else(|| text(&item["labelDetails"]["detail"], 512));
            let detail = text(&item["labelDetails"]["description"], 256).or_else(|| {
                text(&item["detail"], 256)
                    .filter(|_| !(language == Some(Language::JsTs) && import_label.is_some()))
            });
            let edit = &item["textEdit"];
            let (start, replacement) = if edit.is_null() {
                let insertion = &item["insertText"];
                (
                    request.start,
                    if insertion.is_null() {
                        label
                    } else {
                        text(insertion, MAX_EDIT)?
                    },
                )
            } else {
                let range = edit.get("range").or_else(|| edit.get("insert"))?;
                if offset(&range["end"])? != request.cursor {
                    return None;
                }
                (offset(&range["start"])?, text(&edit["newText"], MAX_EDIT)?)
            };
            if start > request.cursor
                || request.cursor - start > MAX_EDIT
                || !is_grapheme_boundary(source, start)
            {
                return None;
            }
            let extras = &item["additionalTextEdits"];
            let has_extras = !(extras.is_null() || extras.as_array().is_some_and(Vec::is_empty));
            let import = if import_label.is_some() {
                if has_extras {
                    Some(Import::Edits(import_edits(
                        request, encoding, start, extras,
                    )?))
                } else if resolves
                    && !item["data"].is_null()
                    && (language != Some(Language::JsTs) || item["data"]["cacheId"].is_u64())
                {
                    let bytes = serde_json::to_vec(item).ok()?.len();
                    if bytes > 32 * 1024 {
                        return None;
                    }
                    resolve_budget = resolve_budget.checked_sub(bytes)?;
                    Some(Import::Resolve(Box::new(item.clone())))
                } else {
                    return None;
                }
            } else if has_extras {
                return None;
            } else {
                None
            };
            let filter = text(&item["filterText"], 256).unwrap_or(label);
            let sort = text(&item["sortText"], 256).unwrap_or(label);
            let kind = kind(item["kind"].as_u64());
            let plain_callable = allow_call
                && !snippet
                && label == replacement
                && matches!(kind, Kind::Method | Kind::Function);
            let resolve_call = if plain_callable
                && language == Some(Language::JsTs)
                && import.is_none()
                && resolves
                && item["data"]["cacheId"].is_u64()
            {
                let bytes = serde_json::to_vec(item).ok()?.len();
                (bytes <= 32 * 1024 && bytes <= call_budget).then(|| {
                    call_budget -= bytes;
                    Box::new(item.clone())
                })
            } else {
                None
            };
            let signature = match language {
                Some(Language::Python) => detail,
                Some(Language::JsTs) => resolved_signature,
                _ => None,
            };
            let (replacement, call) = if snippet {
                if !matches!(kind, Kind::Method | Kind::Function | Kind::Constructor) {
                    return None;
                }
                let signature = text(&item["detail"], 256)
                    .or(detail)
                    .filter(|text| text.contains("fn("))
                    .map(|signature| format!("{filter}  {signature}"));
                let (text, call) = super::call::expand(replacement, signature)?;
                (text, Some(call))
            } else if plain_callable
                && let (Some(language), Some(signature)) = (language, signature)
                && let Some((text, call)) = super::call::from_signature(language, label, signature)
            {
                (text, Some(call))
            } else {
                (replacement.to_owned(), None)
            };
            let docs = (doc_budget > 0)
                .then(|| documentation(&item["documentation"]))
                .flatten();
            let documentation = match (import_label, docs) {
                (Some(hint), Some(docs)) => Some(format!("{hint}\n\n{docs}")),
                (Some(hint), None) => Some(hint.to_owned()),
                (None, docs) => docs,
            }
            .filter(|text| text.len() <= doc_budget);
            doc_budget -= documentation.as_ref().map_or(0, String::len);
            let candidate = Candidate {
                kind,
                label: label.into(),
                suffix: suffix.map(str::to_owned),
                detail: detail.map(str::to_owned),
                filter: filter.into(),
                start,
                replacement,
                call,
                documentation,
                resolve_call,
                import,
            };
            Some((sort, candidate))
        })
        .collect();
    decoded.sort_by(|a, b| a.0.cmp(b.0));
    let mut seen = HashSet::new();
    decoded
        .into_iter()
        .map(|(_, candidate)| candidate)
        .filter(|candidate| {
            seen.insert((
                candidate.label.clone(),
                candidate.start,
                candidate.replacement.clone(),
                candidate
                    .import
                    .as_ref()
                    .and_then(|_| candidate.suffix.clone()),
            ))
        })
        .collect()
}

fn documentation(value: &Value) -> Option<String> {
    let content = value.as_str().or_else(|| value.get("value")?.as_str())?;
    let mut result: String = content
        .chars()
        .take(4096)
        .filter_map(|ch| match ch {
            '\t' => Some(' '),
            '\n' => Some(ch),
            _ if ch.is_control() => None,
            _ => Some(ch),
        })
        .collect();
    result.truncate(result.trim_end().len());
    (!result.trim().is_empty()).then_some(result)
}

fn is_grapheme_boundary(source: &Rope, offset: usize) -> bool {
    source.byte_slice(..).is_grapheme_boundary(offset)
}

fn kind(kind: Option<u64>) -> Kind {
    match kind {
        Some(2) => Kind::Method,
        Some(3) => Kind::Function,
        Some(4) => Kind::Constructor,
        Some(5) => Kind::Field,
        Some(6) => Kind::Variable,
        Some(7) => Kind::Class,
        Some(8) => Kind::Interface,
        Some(9) => Kind::Module,
        Some(10) => Kind::Property,
        Some(12) => Kind::Value,
        Some(13) => Kind::Enum,
        Some(14) => Kind::Keyword,
        Some(17) => Kind::File,
        Some(19) => Kind::Folder,
        Some(20) => Kind::EnumMember,
        Some(21) => Kind::Constant,
        Some(22) => Kind::Struct,
        Some(24) => Kind::Operator,
        Some(25) => Kind::TypeParameter,
        _ => Kind::Text,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn callable_resolution_rejects_stale_entries_edits_and_replies_after_typing() {
        use crate::{
            editing::Input,
            workspace::{Effect, Workspace},
        };
        let root = tempfile::tempdir().unwrap();
        let path = root.path().join("app.ts");
        std::fs::write(&path, "").unwrap();
        let mut editor = Workspace::open(&path).unwrap();
        editor.handle(Input::Char('i'));
        let Some(Effect::Completion(fetch)) = editor.handle(Input::Char('d')) else {
            panic!("expected completion")
        };
        let item = json!({"label":"double","kind":3,"data":{"cacheId":9}});
        let items = decode(&fetch, Encoding::Utf16, &json!([item]), true);
        editor.finish_completion(CompletionResponse {
            id: fetch.id(),
            items,
            startup_retry: None,
        });
        let Some(Effect::Completion(resolve)) = editor.handle(Input::Tab) else {
            panic!("expected resolve")
        };
        assert_eq!(resolve.resolve.as_deref(), Some(&item));
        assert_eq!(editor.completion_view().unwrap().tab_hint, "Call pending…");
        assert!(editor.handle(Input::Tab).is_none());
        for invalid in [
            json!({"label":"double", "data":{"entryNames":["wrong"]}}),
            json!({"label":"double", "command":{}}),
            json!({"label":"double", "additionalTextEdits":[{}]}),
            json!({"label":"double", "detail":"Auto import from './lib'"}),
        ] {
            assert!(decode_resolved(&resolve, Encoding::Utf16, &item, invalid).is_empty());
        }
        let reply = json!({"label":"double", "insertText":"unexpected", "detail":"function double(n: number): number"});
        let items = decode_resolved(&resolve, Encoding::Utf16, &item, reply);
        assert_eq!(items[0].replacement, "double(n)");
        editor.handle(Input::Char('o'));
        assert!(!editor.completion_pending(resolve.id()));
        editor.finish_completion(CompletionResponse {
            id: resolve.id(),
            items,
            startup_retry: None,
        });
        assert_eq!(editor.document.line(0), "do");
    }

    #[test]
    fn python_callable_preserves_explicit_calls_and_import_statements() {
        let item = json!({"label":"double", "kind":3, "detail":"def double(value: int) -> int"});
        for (content, expected) in [
            ("dou", "double(value)"),
            ("dou (3)", "double"),
            ("from lib import dou", "double"),
        ] {
            let start = content.find("dou").unwrap();
            let request = CompletionRequest {
                id: 1,
                source: Source {
                    path: "/tmp/demo.py".into(),
                    text: Rope::from(content),
                    revision: 1,
                    dirty: true,
                },
                start,
                cursor: start + 3,
                trigger: None,
                retry_for: None,
                resolve: None,
            };
            let items = decode(&request, Encoding::Utf16, &json!([item]), false);
            assert_eq!(items[0].replacement, expected);
        }
    }

    #[test]
    fn completion_validates_negotiated_ranges_and_uses_only_the_insert_range() {
        let content = "// first\r\n😀e\u{301}.puZZ\r\n";
        let request = CompletionRequest {
            id: 1,
            source: Source {
                path: "/tmp/fixture.rs".into(),
                text: Rope::from(content),
                revision: 1,
                dirty: true,
            },
            start: content.find("pu").unwrap(),
            cursor: content.find("pu").unwrap() + 2,
            trigger: None,
            retry_for: None,
            resolve: None,
        };
        let range = |start, end| json!({"start":{"line":1,"character":start}, "end":{"line":1,"character":end}});
        let reply = json!({"items":[
            {"label":"push", "kind":2, "labelDetails":{"detail":"(…)", "description":"fn(T)"},
             "textEdit":{"insert":range(5,7), "replace":range(5,9), "newText":"push"}},
            {"label":"surrogate", "textEdit":{"range":range(1,7),"newText":"invalid"}},
            {"label":"combining", "textEdit":{"range":range(3,7),"newText":"invalid"}},
            {"label":"newline", "textEdit":{"range":range(5,7),"newText":"push\n"}},
            {"label":"command", "command":{"command":"not-supported"}},
            {"label":"push", "insertText":"push"},
        ]});
        let decoded = decode(&request, Encoding::Utf16, &reply, false);
        assert_eq!(decoded.len(), 1);
        let item = &decoded[0];
        assert!(matches!(item.kind, Kind::Method));
        assert_eq!(item.start, request.start);
        assert_eq!(item.replacement, "push");
        assert_eq!(item.detail.as_deref(), Some("fn(T)"));
        assert_eq!(item.suffix.as_deref(), Some("(…)"));
    }

    #[test]
    fn ty_and_typescript_imports_accept_and_undo_both_edits_or_neither() {
        use crate::{
            document::Document,
            editing::Input,
            workspace::{Effect, Workspace},
        };
        let dir = tempfile::tempdir().unwrap();
        let range = |line, end| json!({"start":{"line":line,"character":0},"end":{"line":line,"character":end}});
        let name = "uniquely_named_helper";
        let original = "uniquely_na";
        for (ext, import) in [
            ("py", "from lib import uniquely_named_helper\n"),
            ("ts", "import { uniquely_named_helper } from \"./lib\";\n\n"),
        ] {
            let path = dir.path().join(format!("demo.{ext}"));
            std::fs::write(&path, original).unwrap();
            let mut editor = Workspace::new(Document::open(&path).unwrap());
            editor.handle(Input::Char('G'));
            editor.handle(Input::Char('A'));
            let Some(Effect::Completion(fetch)) = editor.handle(Input::Char('m')) else {
                panic!("expected completion request");
            };
            let edit = json!({"range":range(0,0),"newText":import});
            let mut item = if ext == "py" {
                json!({"label":name,"kind":3,"insertText":name,"labelDetails":{"detail":" (import lib)"},"additionalTextEdits":[edit]})
            } else {
                json!({"label":name,"kind":3,"detail":"./lib","sortText":"\u{ffff}16","data":{"cacheId":1031},
                    "textEdit":{"insert":range(0,12),"replace":range(0,12),"newText":name}})
            };
            let items = decode(&fetch, Encoding::Utf16, &json!([item]), true);
            assert_eq!(items.len(), 1);
            assert!(items[0].import.is_some());
            editor.finish_completion(CompletionResponse {
                id: fetch.id(),
                items,
                startup_retry: None,
            });
            let effect = editor.handle(Input::Tab);
            if ext == "ts" {
                let Some(Effect::Completion(resolve)) = effect else {
                    panic!("expected resolve")
                };
                assert_eq!(resolve.resolve.as_deref(), Some(&item));
                assert!(decode(&fetch, Encoding::Utf16, &json!([item]), false).is_empty());
                let reply = json!({"label":name,"detail":"Auto import from './lib'\nfunction uniquely_named_helper(): void", "additionalTextEdits":[edit]});
                for invalid in [
                    json!({"label":name}),
                    json!({"label":name,"detail":"Auto import from './other'","additionalTextEdits":[edit]}),
                    json!({"label":name,"data":{"entryNames":[{"name":"wrong"}]},"additionalTextEdits":[edit]}),
                    json!({"label":name,"data":{"file":"/other.ts"},"additionalTextEdits":[edit]}),
                    json!({"label":name,"additionalTextEdits":[{"range":range(0,1),"newText":"bad"}]}),
                    json!({"label":name,"additionalTextEdits":[{"range":range(0,0),"newText":"bad"}]}),
                    json!({"label":name,"additionalTextEdits":[edit],"command":{}}),
                ] {
                    assert!(decode_resolved(&resolve, Encoding::Utf16, &item, invalid).is_empty());
                }
                let items = decode_resolved(&resolve, Encoding::Utf16, &item, reply);
                editor.finish_completion(CompletionResponse {
                    id: resolve.id(),
                    items,
                    startup_retry: None,
                });
                item["detail"] = Value::Null;
            } else {
                item["additionalTextEdits"] = Value::Null;
            }
            assert!(decode(&fetch, Encoding::Utf16, &json!([item]), true).is_empty());
            editor.handle(Input::Escape);
            let call = if ext == "ts" { "()" } else { "" };
            assert_eq!(
                editor.document.snapshot().to_string(),
                format!("{import}{name}{call}")
            );
            editor.handle(Input::Char('u'));
            assert_eq!(editor.document.snapshot().to_string(), original);
            assert_eq!(std::fs::read_to_string(path).unwrap(), original);
        }
    }

    #[test]
    fn ts_package_subpath_import_preserves_existing_parentheses() {
        let request = CompletionRequest {
            id: 1,
            source: Source {
                path: "/tmp/app.tsx".into(),
                text: Rope::from("const x = hel()"),
                revision: 1,
                dirty: true,
            },
            start: 10,
            cursor: 13,
            trigger: None,
            retry_for: None,
            resolve: None,
        };
        let item = json!({"label":"helper","kind":3,"detail":"@org/pkg/util","data":{"cacheId":9}});
        let reply = json!({
            "label":"helper",
            "detail":"Auto import from \"@org/pkg/util\"\nfunction helper(n: number): void",
            "data":{"entryNames":[{"name":"helper","source":"/root/node_modules/@org/pkg/util/index"}]},
            "additionalTextEdits":[{"newText":"import { helper } from '@org/pkg/util';\n",
                "range":{"start":{"line":0,"character":0},"end":{"line":0,"character":0}}}]
        });
        let resolved = decode_resolved(&request, Encoding::Utf16, &item, reply);
        assert_eq!(resolved[0].replacement, "helper");
        assert!(resolved[0].call.is_none());
        assert!(matches!(resolved[0].import, Some(Import::Edits(_))));
    }

    #[test]
    fn import_resolution_validates_the_whole_edit_and_keeps_the_selected_name() {
        let content = "// 😀\r\nfn main() {}\r\nHa\r\n";
        let request = CompletionRequest {
            id: 1,
            source: Source {
                path: "/tmp/fixture.rs".into(),
                text: Rope::from(content),
                revision: 1,
                dirty: true,
            },
            start: content.find("Ha").unwrap(),
            cursor: content.find("Ha").unwrap() + 2,
            trigger: None,
            retry_for: None,
            resolve: None,
        };
        let original = json!({"label": "HashMap", "data": {"imports": [{}]},
            "labelDetails": {"detail": "(use std::collections::HashMap)"}});
        assert!(decode(&request, Encoding::Utf16, &json!([original]), false).is_empty());
        let candidates = decode(&request, Encoding::Utf16, &json!([original]), true);
        assert!(matches!(candidates[0].import, Some(Import::Resolve(_))));
        let extra = |line, start, end| {
            json!({"newText":"use std::collections::HashMap;\n",
            "range":{"start":{"line":line,"character":start},"end":{"line":line,"character":end}}})
        };
        let valid = extra(1, 0, 0);
        for invalid in [
            extra(0, 4, 4),
            extra(1, 50, 51),
            extra(2, 0, 1),
            extra(7, 0, 0),
        ] {
            let reply = json!({"label": "HashMap", "additionalTextEdits": [valid, invalid]});
            assert!(decode_resolved(&request, Encoding::Utf16, &original, reply).is_empty());
        }
        for reply in [
            json!({"label":"HashMap"}),
            json!({"label":"Other", "additionalTextEdits":[valid]}),
            json!({"label":"HashMap", "additionalTextEdits":[valid, valid]}),
            json!({"label":"HashMap", "command":{}, "additionalTextEdits":[valid]}),
        ] {
            assert!(decode_resolved(&request, Encoding::Utf16, &original, reply).is_empty());
        }
        let reply =
            json!({"label":"HashMap", "insertText":"unexpected", "additionalTextEdits":[valid]});
        let resolved = decode_resolved(&request, Encoding::Utf16, &original, reply);
        let candidate = &resolved[0];
        assert_eq!(candidate.replacement, "HashMap");
        let Some(Import::Edits(edits)) = &candidate.import else {
            panic!("missing import")
        };
        let start = content.find("fn main").unwrap();
        assert_eq!(edits[0].range, start..start);
    }
}
