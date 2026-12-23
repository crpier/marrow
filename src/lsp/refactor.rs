//! Explicit refactor requests. Decode a whole workspace edit or reject it.
use super::{
    Client, Encoding, Language, MAX_SOURCE, MAX_SYNC_BYTES, Position, Source, file_uri, js_ts_root,
    line_text, python_root, uri_path,
};
use crate::document::{Edit, Transaction};
use crop::Rope;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, File},
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::{Component, Path, PathBuf},
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tokio::time::timeout;

const MAX_FILES: usize = 128;
const MAX_EDITS: usize = 4096;
const MAX_REPLACEMENT_BYTES: usize = 4 * 1024 * 1024;
const MAX_ACTIONS: usize = 64;

#[derive(Clone)]
pub(crate) struct RefactorSource {
    pub(crate) source: Source,
    pub(crate) disk: Arc<Option<Vec<u8>>>,
}

pub(crate) enum RefactorKind {
    Rename(String),
    QuickFix,
}

pub struct RefactorRequest {
    pub(crate) id: u64,
    pub(crate) kind: RefactorKind,
    pub(crate) sources: Vec<RefactorSource>, // First entry is the origin.
    pub(crate) cursor: usize,
    pub(crate) started: SystemTime,
}

impl Language {
    pub(crate) fn for_refactor(path: &Path) -> Option<Self> {
        match Self::for_path(path)? {
            language @ (Self::Rust | Self::Python | Self::JsTs) => Some(language),
            _ => None,
        }
    }
}

impl RefactorRequest {
    // Resolve markers off the editor thread. A subdirectory can belong to a
    // different server even when the language and path prefix both match.
    fn in_project(mut self, root: &Path) -> io::Result<Self> {
        let origin = self.sources[0].source.path.clone();
        let language = Language::for_refactor(&origin);
        self.sources.retain(|item| {
            Language::for_path(&item.source.path) == language
                && supported_path(root, &item.source.path)
        });
        if self
            .sources
            .first()
            .is_none_or(|item| item.source.path != origin)
        {
            return Err(invalid("buffer is outside the language server project"));
        }
        Ok(self)
    }

    pub fn id(&self) -> u64 {
        self.id
    }
}

pub struct RefactorResponse {
    pub(crate) id: u64,
    pub(crate) result: Result<RefactorResult, String>,
}

pub(crate) enum RefactorResult {
    Rename(RefactorPlan),
    QuickFixes(Vec<(String, RefactorPlan)>),
}

pub(crate) struct RefactorPlan {
    pub(crate) root: PathBuf,
    pub(crate) files: Vec<RefactorFile>,
}

pub(crate) struct RefactorFile {
    pub(crate) path: PathBuf,
    pub(crate) source: Rope,
    pub(crate) base: RefactorBase,
    pub(crate) transaction: Transaction,
}

pub(crate) enum RefactorBase {
    Loaded {
        revision: u64,
        disk: Arc<Option<Vec<u8>>>,
    },
    Unopened,
}

impl Client {
    pub async fn refactor(&mut self, request: RefactorRequest) -> RefactorResponse {
        let id = request.id;
        let result = match timeout(Duration::from_secs(30), self.refactor_inner(request)).await {
            Ok(Ok(result)) => Ok(result),
            Ok(Err(error)) => {
                if !matches!(
                    error.kind(),
                    io::ErrorKind::InvalidInput | io::ErrorKind::Interrupted
                ) {
                    self.discard_server();
                }
                Err(error.to_string())
            }
            Err(_) => {
                self.discard_server();
                Err("language server timed out".into())
            }
        };
        RefactorResponse { id, result }
    }

    async fn refactor_inner(&mut self, request: RefactorRequest) -> io::Result<RefactorResult> {
        let source = &request.sources[0].source;
        let server = self.server_for(&source.path).await?;
        let rename = matches!(request.kind, RefactorKind::Rename(_));
        if !(if rename {
            server.rename
        } else {
            server.quick_fixes
        }) {
            return Err(invalid("language server does not support this operation"));
        }
        let root = server.root.clone();
        let request = tokio::task::spawn_blocking(move || request.in_project(&root))
            .await
            .map_err(io::Error::other)??;
        let source = &request.sources[0].source;
        if server.indexing {
            server.connection.ready().await?;
            server.indexing = false;
        }
        // Do not fall back to disk for a loaded buffer excluded by the sync budget.
        server
            .sync(request.sources.iter().map(|item| &item.source))
            .await?;
        let encoding = server.encoding;
        let mut params = json!({"textDocument": {"uri": file_uri(&source.path)}});
        let method = match &request.kind {
            RefactorKind::Rename(name) => {
                params["position"] = encoding.position(&source.text, request.cursor);
                params["newName"] = json!(name);
                "textDocument/rename"
            }
            RefactorKind::QuickFix => {
                let line = source.text.line_of_byte(request.cursor);
                let content =
                    line_text(&source.text, line).ok_or_else(|| invalid("invalid cursor"))?;
                let start = if line == source.text.line_len() {
                    source.text.byte_len()
                } else {
                    source.text.byte_of_line(line)
                };
                let end = encoding.position(&source.text, start + content.byte_len());
                let diagnostics = server
                    .connection
                    .events
                    .borrow()
                    .diagnostics
                    .code_action_context(&source.path, source.revision, line);
                params["range"] = json!({"start": {"line": line, "character": 0}, "end": end});
                params["context"] =
                    json!({"only": ["quickfix"], "triggerKind": 1, "diagnostics": diagnostics});
                "textDocument/codeAction"
            }
        };
        let mut retries = 2;
        let reply = loop {
            match server.connection.request(method, params.clone()).await {
                Err(error) if error.kind() == io::ErrorKind::Interrupted && retries > 0 => {
                    retries -= 1;
                    tokio::time::sleep(Duration::from_millis(50)).await;
                }
                reply => break reply?,
            }
        };
        let root = server.root.clone();
        tokio::task::spawn_blocking(move || {
            if rename {
                decode_plan(&root, encoding, &request, None, reply).map(RefactorResult::Rename)
            } else {
                decode_actions(&root, encoding, &request, reply).map(RefactorResult::QuickFixes)
            }
        })
        .await
        .map_err(io::Error::other)?
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct WorkspaceEdit {
    changes: Option<BTreeMap<String, Vec<TextEdit>>>,
    document_changes: Option<Vec<DocumentEdit>>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct DocumentEdit {
    text_document: VersionedDocument,
    edits: Vec<TextEdit>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct VersionedDocument {
    uri: String,
    version: Option<u64>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct TextEdit {
    range: LspRange,
    new_text: String,
}

#[derive(Deserialize)]
struct LspRange {
    start: Position,
    end: Position,
}

fn decode_plan(
    root: &Path,
    encoding: Encoding,
    request: &RefactorRequest,
    only: Option<&Path>,
    edit: Value,
) -> io::Result<RefactorPlan> {
    if edit.is_null() {
        return Err(invalid("No rename edits returned"));
    }
    let edit: WorkspaceEdit = serde_json::from_value(edit)
        .map_err(|_| invalid("unsupported workspace edit (expected plain text edits only)"))?;
    let edits: Vec<_> = match (edit.changes, edit.document_changes) {
        (Some(changes), None) => changes
            .into_iter()
            .map(|(uri, edits)| DocumentEdit {
                text_document: VersionedDocument { uri, version: None },
                edits,
            })
            .collect(),
        (None, Some(edits)) => edits,
        _ => return Err(invalid("unsupported workspace edit format")),
    };
    if edits.len() > MAX_FILES {
        return Err(invalid("too many buffers in workspace edit"));
    }
    let origin = &request.sources[0].source.path;
    let mut seen = BTreeSet::new();
    let mut files = Vec::new();
    let (mut count, mut source_bytes, mut replacement_bytes) = (0, 0, 0);
    for DocumentEdit {
        text_document,
        edits,
    } in edits
    {
        count += edits.len();
        if count > MAX_EDITS {
            return Err(invalid("too many text edits"));
        }
        let uri = &text_document.uri;
        let path = (uri.len() <= 16 * 1024)
            .then(|| uri_path(uri))
            .flatten()
            .filter(|path| {
                Language::for_refactor(path) == Language::for_refactor(origin)
                    && supported_path(root, path)
            })
            .ok_or_else(|| invalid("edit target is outside this language server project"))?;
        if only.is_some_and(|only| only != path) {
            return Err(invalid("quick fix touches another buffer"));
        }
        if !seen.insert(path.clone()) {
            return Err(invalid("duplicate edit target"));
        }
        let loaded = request.sources.iter().find(|item| item.source.path == path);
        let (source, base) = match loaded {
            Some(item) => {
                if text_document
                    .version
                    .is_some_and(|version| version != item.source.revision + 1)
                {
                    return Err(invalid("edit targets a stale buffer version"));
                }
                (
                    item.source.text.clone(),
                    RefactorBase::Loaded {
                        revision: item.source.revision,
                        disk: item.disk.clone(),
                    },
                )
            }
            None => {
                if text_document.version.is_some() {
                    return Err(invalid("edit versions a buffer not open in Den"));
                }
                let text = read_refactor_disk(root, &path, Some(request.started))?
                    .ok_or_else(|| invalid("rename target no longer exists"))?;
                (Rope::from(text.as_str()), RefactorBase::Unopened)
            }
        };
        source_bytes += source.byte_len();
        if source_bytes > MAX_SYNC_BYTES {
            return Err(invalid("too much source in workspace edit"));
        }
        let crlf = source.line_len() > 0 && {
            let end = source.line(0).byte_len();
            end + 1 < source.byte_len()
                && source.byte(end) == b'\r'
                && source.byte(end + 1) == b'\n'
        };
        let mut transaction = Transaction::default();
        for edit in edits {
            let start = offset(&source, encoding, edit.range.start)?;
            let end = offset(&source, encoding, edit.range.end)?;
            if start > end || edit.new_text.contains('\0') {
                return Err(invalid("invalid text edit"));
            }
            replacement_bytes += edit.new_text.len();
            if replacement_bytes > MAX_REPLACEMENT_BYTES {
                return Err(invalid("workspace edit is too large"));
            }
            let text = if edit.new_text.contains('\n') {
                let lf = edit.new_text.replace("\r\n", "\n");
                if crlf { lf.replace('\n', "\r\n") } else { lf }
            } else {
                edit.new_text
            };
            transaction.edits.push(Edit {
                range: start..end,
                text,
            });
        }
        transaction
            .edits
            .sort_unstable_by_key(|edit| (edit.range.start, edit.range.end));
        if transaction.edits.windows(2).any(|pair| {
            pair[0].range.start == pair[1].range.start || pair[0].range.end > pair[1].range.start
        }) {
            return Err(invalid("overlapping workspace edits"));
        }
        transaction
            .edits
            .retain(|edit| source.byte_slice(edit.range.clone()) != edit.text.as_str());
        transaction.edits.reverse(); // Splice from the end, in original snapshot coordinates.
        if !transaction.edits.is_empty() {
            files.push(RefactorFile {
                path,
                source,
                base,
                transaction,
            });
        }
    }
    if files.is_empty() {
        return Err(invalid("No changes to apply"));
    }
    files.sort_unstable_by(|a, b| a.path.cmp(&b.path));
    Ok(RefactorPlan {
        root: root.to_owned(),
        files,
    })
}

// typescript-language-server 6 wraps even plain spelling fixes in this
// follow-up. Its handler only runs action.commands. Ignore the wrapper only
// when there is nothing to run; edits always come from CodeAction.edit.
fn inert_ts_wrapper(command: &Value, path: &Path) -> bool {
    let Some([argument]) = command["arguments"].as_array().map(Vec::as_slice) else {
        return false;
    };
    let action = &argument["action"];
    let Some([change]) = action["changes"].as_array().map(Vec::as_slice) else {
        return false;
    };
    Language::for_path(path) == Some(Language::JsTs)
        && command["command"] == "_typescript.applyCodeActionCommand"
        && argument["documentUri"]
            .as_str()
            .and_then(uri_path)
            .as_deref()
            == Some(path)
        && change["fileName"].as_str().map(Path::new) == Some(path)
        && change.get("isNewFile").is_none_or(|flag| flag == false)
        && action
            .get("commands")
            .is_none_or(|items| items.as_array().is_some_and(Vec::is_empty))
}

fn decode_actions(
    root: &Path,
    encoding: Encoding,
    request: &RefactorRequest,
    reply: Value,
) -> io::Result<Vec<(String, RefactorPlan)>> {
    if reply.is_null() {
        return Ok(Vec::new());
    }
    let Value::Array(actions) = reply else {
        return Err(invalid("invalid quick fix response"));
    };
    let mut result = Vec::new();
    for mut action in actions.into_iter().take(MAX_ACTIONS) {
        let command = &action["command"];
        if (!command.is_null() && !inert_ts_wrapper(command, &request.sources[0].source.path))
            || !action["disabled"].is_null()
            || !action["kind"]
                .as_str()
                .is_some_and(|kind| kind == "quickfix" || kind.starts_with("quickfix."))
        {
            continue;
        }
        let Some(title) = action["title"]
            .as_str()
            .filter(|title| !title.trim().is_empty())
        else {
            continue;
        };
        let title: String = title
            .chars()
            .take(256)
            .map(|ch| if ch.is_control() { ' ' } else { ch })
            .collect();
        let edit = action["edit"].take();
        if let Ok(plan) = decode_plan(
            root,
            encoding,
            request,
            Some(&request.sources[0].source.path),
            edit,
        ) {
            result.push((title, plan));
        }
    }
    Ok(result)
}

fn offset(source: &Rope, encoding: Encoding, position: Position) -> io::Result<usize> {
    let line = line_text(source, position.line)
        .ok_or_else(|| invalid("edit line is outside the buffer"))?;
    let column = encoding
        .exact_byte_column(line, position.character)
        .ok_or_else(|| invalid("edit column is outside the buffer or splits a character"))?;
    let start = if position.line == source.line_len() {
        source.byte_len()
    } else {
        source.byte_of_line(position.line)
    };
    Ok(start + column)
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

fn supported_path(root: &Path, path: &Path) -> bool {
    if !path.is_absolute()
        || !path.starts_with(root)
        || !path
            .components()
            .all(|part| matches!(part, Component::RootDir | Component::Normal(_)))
    {
        return false;
    }
    let Some(directory) = path.parent() else {
        return false;
    };
    match Language::for_path(path) {
        Some(Language::Rust) => true, // Cargo workspaces include nested crates.
        Some(Language::Python) => python_root(directory) == root,
        Some(Language::JsTs) => js_ts_root(directory).as_deref() == Some(root),
        _ => false,
    }
}

/// Read only regular, canonical project targets, bounded even if the file grows.
/// Unopened files have no server version: check mtime and ctime against the
/// request start before interpreting their positions in the disk snapshot.
pub(crate) fn read_refactor_disk(
    root: &Path,
    path: &Path,
    latest: Option<SystemTime>,
) -> io::Result<Option<String>> {
    use rustix::fs::{Mode, OFlags, open};
    if !supported_path(root, path) {
        return Err(invalid("unsupported edit target"));
    }
    let canonical = match fs::canonicalize(path) {
        Ok(path) => path,
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            // Missing files are supported only when an already-open buffer had
            // no disk contents. Do not confuse a dangling symlink with absence.
            let parent = path.parent().ok_or_else(|| invalid("invalid edit path"))?;
            if fs::canonicalize(parent)?.as_os_str() == parent.as_os_str()
                && fs::symlink_metadata(path)
                    .is_err_and(|error| error.kind() == io::ErrorKind::NotFound)
            {
                return Ok(None);
            }
            return Err(invalid("edit target is not a regular workspace file"));
        }
        Err(error) => return Err(error),
    };
    if canonical.as_os_str() != path.as_os_str() {
        return Err(invalid("edit target is not a canonical workspace file"));
    }
    let file = File::from(open(
        path,
        OFlags::RDONLY | OFlags::NONBLOCK | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
    )?);
    let before = file.metadata()?;
    if !before.is_file() || before.len() > MAX_SOURCE as u64 {
        return Err(invalid("edit target is not a supported regular file"));
    }
    let mut text = String::new();
    (&file)
        .take(MAX_SOURCE as u64 + 1)
        .read_to_string(&mut text)?;
    if text.len() > MAX_SOURCE {
        return Err(invalid("edit target is too large"));
    }
    let after = file.metadata()?;
    let on_path = fs::symlink_metadata(path)?;
    let stamp = |m: &fs::Metadata| {
        (
            m.dev(),
            m.ino(),
            m.len(),
            m.mtime(),
            m.mtime_nsec(),
            m.ctime(),
            m.ctime_nsec(),
        )
    };
    let changed_after = |threshold| {
        let changed = u64::try_from(after.ctime())
            .ok()
            .zip(u32::try_from(after.ctime_nsec()).ok())
            .and_then(|(secs, nanos)| UNIX_EPOCH.checked_add(Duration::new(secs, nanos)));
        changed.is_none_or(|changed| changed > threshold)
            || after.modified().is_ok_and(|mtime| mtime > threshold)
    };
    if stamp(&before) != stamp(&after)
        || stamp(&after) != stamp(&on_path)
        || latest.is_some_and(changed_after)
        || fs::canonicalize(path)?.as_os_str() != path.as_os_str()
    {
        return Err(invalid("edit target changed on disk"));
    }
    Ok(Some(text))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request(root: &Path, text: &str) -> RefactorRequest {
        RefactorRequest {
            id: 1,
            kind: RefactorKind::Rename("new".into()),
            sources: vec![RefactorSource {
                source: Source {
                    path: root.join("main.rs"),
                    text: Rope::from(text),
                    revision: 2,
                    dirty: true,
                },
                disk: Arc::new(Some(b"saved".to_vec())),
            }],
            cursor: 0,
            started: SystemTime::now(),
        }
    }

    fn edit(start: usize, end: usize, text: &str) -> Value {
        json!({"range":{"start":{"line":0,"character":start},"end":{"line":0,"character":end}},"newText":text})
    }

    #[test]
    fn versioned_rename_uses_exact_utf16_unsaved_text_and_crlf() {
        let root = Path::new("/example");
        let request = request(root, "😀old\r\n");
        let uri = file_uri(&request.sources[0].source.path);
        let reply = json!({"documentChanges":[{
            "textDocument":{"uri":uri,"version":3}, "edits":[edit(2,5,"new\nnext")]
        }]});
        let plan = decode_plan(root, Encoding::Utf16, &request, None, reply.clone()).unwrap();
        assert_eq!(plan.files[0].transaction.edits[0].range, 4..7);
        assert_eq!(plan.files[0].transaction.edits[0].text, "new\r\nnext");
        let mut stale = reply;
        stale["documentChanges"][0]["textDocument"]["version"] = json!(2);
        assert!(decode_plan(root, Encoding::Utf16, &request, None, stale).is_err());
        for edits in [
            json!([edit(1, 5, "x")]),
            json!([edit(2, 6, "x")]),
            json!([edit(2, 4, "x"), edit(3, 5, "y")]),
        ] {
            assert!(
                decode_plan(
                    root,
                    Encoding::Utf16,
                    &request,
                    None,
                    json!({"changes":{uri.clone():edits}})
                )
                .is_err()
            );
        }
    }

    #[test]
    fn rejects_unsupported_rename_and_omits_unsafe_quick_fixes() {
        let root = Path::new("/example");
        let request = request(root, "old");
        let uri = file_uri(&request.sources[0].source.path);
        let valid = json!({"changes": {uri.clone(): [edit(0, 3, "new")]}});
        let resources = json!({"documentChanges":[
            {"textDocument":{"uri":uri,"version":3},"edits":[edit(0,3,"new")]},
            {"kind":"rename","oldUri":uri,"newUri":"file:///example/new.rs"}
        ]});
        assert!(decode_plan(root, Encoding::Utf16, &request, None, resources).is_err());
        let actions = json!([
            {"title":"command","kind":"quickfix","edit":valid,"command":{"command":"run"}},
            {"title":"disabled","kind":"quickfix","edit":valid,"disabled":{"reason":"unavailable"}},
            {"title":"cross-file","kind":"quickfix","edit":{"changes":{uri:[edit(0,3,"new")],"file:///example/other.rs":[edit(0,3,"new")]}}},
            {"title":"organize","kind":"source.organizeImports","edit":valid},
            {"title":"valid","kind":"quickfix","edit":valid}
        ]);
        let fixes = decode_actions(root, Encoding::Utf16, &request, actions).unwrap();
        assert_eq!(fixes.len(), 1);
        assert_eq!(fixes[0].0, "valid");
    }

    #[test]
    fn direct_ty_import_and_ts_spelling_fixes_but_no_follow_up_commands() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().canonicalize().unwrap();
        fs::create_dir(root.join(".git")).unwrap();
        let mut request = request(&root, "Path('.')\r\n");
        request.kind = RefactorKind::QuickFix;
        let source = &mut request.sources[0].source;
        source.path = root.join("main.py");
        let uri = file_uri(&source.path);
        let actions = json!([{"kind":"quickfix", "title":"import pathlib.Path",
            "edit":{"changes":{uri:[edit(0,0,"from pathlib import Path\n")]}}}]);
        let fixes = decode_actions(&root, Encoding::Utf16, &request, actions).unwrap();
        assert_eq!(
            fixes[0].1.files[0].transaction.edits[0].text,
            "from pathlib import Path\r\n"
        );

        let source = &mut request.sources[0].source;
        source.path = root.join("main.tsx");
        source.text = Rope::from("abcc");
        let uri = file_uri(&source.path);
        let fix = json!({"kind":"quickfix", "title":"Change spelling to 'abc'",
            "command":{"command":"_typescript.applyCodeActionCommand", "arguments":[{
                "documentUri":uri, "action":{"fixName":"spelling","changes":[{"fileName":source.path}]}
            }]},
            "edit":{"documentChanges":[{"textDocument":{"uri":uri,"version":3},"edits":[edit(0,4,"abc")]}]}});
        let mut with_command = fix.clone();
        with_command["command"]["arguments"][0]["action"]["commands"] =
            json!([{"type":"install package"}]);
        let mut stale = fix.clone();
        stale["edit"]["documentChanges"][0]["textDocument"]["version"] = json!(2);
        let fixes = decode_actions(
            &root,
            Encoding::Utf16,
            &request,
            Value::Array(vec![fix, with_command, stale]),
        )
        .unwrap();
        assert_eq!(fixes.len(), 1);
        assert_eq!(fixes[0].1.files[0].transaction.edits[0].text, "abc");
    }

    #[test]
    fn rename_uses_unsaved_companions_but_never_crosses_language_or_project() {
        for (main, companion, nested_marker) in [
            ("lib.py", "use.pyi", "pyproject.toml"),
            ("lib.ts", "use.jsx", "package-lock.json"),
            ("lib.js", "use.tsx", "deno.json"),
        ] {
            let dir = tempfile::tempdir().unwrap();
            let root = dir.path().canonicalize().unwrap();
            fs::create_dir(root.join(".git")).unwrap();
            let nested = root.join("nested");
            fs::create_dir(&nested).unwrap();
            fs::write(nested.join(nested_marker), "{}").unwrap();
            let mut request = request(&root, "old");
            let origin = root.join(main);
            request.sources[0].source.path = origin.clone();
            let other = root.join(companion);
            for path in [other.clone(), nested.join(companion)] {
                let mut item = request.sources[0].clone();
                item.source.path = path;
                item.source.text = Rope::from("use(old)");
                request.sources.push(item);
            }
            for path in [nested.join(companion), root.join("lib.rs")] {
                fs::write(path, "use(old)").unwrap();
            }
            request.started += Duration::from_secs(1);
            let request = request.in_project(&root).unwrap();
            assert_eq!(request.sources.len(), 2);
            let rename = |path: &Path| {
                decode_plan(
                    &root,
                    Encoding::Utf16,
                    &request,
                    None,
                    json!({"changes":{file_uri(&origin):[edit(0,3,"new")],file_uri(path):[edit(4,7,"new")]}}),
                )
            };
            let plan = rename(&other).unwrap();
            assert_eq!(plan.files.len(), 2);
            assert_eq!(plan.files[1].source.to_string(), "use(old)");
            assert!(rename(&nested.join(companion)).is_err());
            assert!(rename(&root.join("lib.rs")).is_err());
        }
    }

    #[test]
    fn unopened_target_must_precede_the_request() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().canonicalize().unwrap();
        let path = root.join("other.rs");
        fs::write(&path, "old").unwrap();
        let valid = json!({"changes":{file_uri(&path):[edit(0,3,"new")]}});
        let mut request = request(&root, "old");
        request.started += Duration::from_secs(1);
        assert!(decode_plan(&root, Encoding::Utf16, &request, None, valid.clone()).is_ok());
        request.started = UNIX_EPOCH;
        assert!(decode_plan(&root, Encoding::Utf16, &request, None, valid).is_err());
    }
}
