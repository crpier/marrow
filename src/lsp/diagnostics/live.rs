//! Live checks for servers that omit publishDiagnostics.version. A push or a
//! timer is never evidence of freshness. Check the full set of synchronized
//! buffers again at publication, including unsaved dependencies.
use super::{Diagnostics, Events, MAX_DIAGNOSTICS, Publication};
use crate::lsp::{
    Encoding, Language, Server, file_uri,
    transport::{Writer, send},
};
use serde_json::{Value, json};
use std::{io, path::Path, time::Duration};
use tokio::{
    sync::{mpsc, watch},
    task::JoinHandle,
    time::{sleep, timeout},
};

const TS_REQUEST: &str = "typescript.tsserverRequest";

pub(in crate::lsp) struct Live {
    generation: watch::Sender<u64>,
    task: JoinHandle<()>,
}

impl Drop for Live {
    fn drop(&mut self) {
        self.task.abort();
    }
}

impl Live {
    pub(in crate::lsp) fn synced(&self, generation: u64) {
        self.generation.send_replace(generation);
    }

    pub(in crate::lsp) fn start(
        language: Language,
        root: &Path,
        capabilities: &Value,
        encoding: Encoding,
        events: watch::Sender<Events>,
        writer: Writer,
        mut replies: mpsc::Receiver<Value>,
    ) -> Option<Self> {
        let delay = match language {
            Language::JsTs
                if matches!(encoding, Encoding::Utf16)
                    && capabilities["executeCommandProvider"]["commands"]
                        .as_array()?
                        .iter()
                        .any(|name| name == TS_REQUEST) =>
            {
                Duration::from_millis(200)
            }
            Language::Angular => Duration::from_millis(500),
            _ => return None,
        };
        let (generation, mut sync) = watch::channel(0);
        let root = root.to_owned();
        let task = tokio::spawn(async move {
            let mut next = 0;
            let mut needs_push = language == Language::Angular;
            while sync.changed().await.is_ok() {
                // Wait for quiet. Angular requires another process: only check
                // servers that actually attempted an unversioned publication.
                let ready = async {
                    sleep(delay).await;
                    if needs_push {
                        replies.recv().await?;
                        needs_push = false;
                    }
                    Some(())
                };
                tokio::select! {
                    result = ready => if result.is_none() { break; },
                    _ = sync.changed() => {sync.mark_changed();continue;},
                }
                if sync.has_changed().unwrap_or(true) {
                    continue;
                }
                let snapshot = events.borrow().diagnostics.clone();
                if snapshot.generation != *sync.borrow() {
                    continue;
                }
                match language {
                    Language::JsTs => {
                        typescript(&snapshot, &events, &writer, &mut replies, &mut next, &sync)
                            .await;
                    }
                    Language::Angular => {
                        let check = angular(&root, &snapshot, &events);
                        tokio::select! {
                            _ = timeout(Duration::from_secs(12), check) => {},
                            _ = sync.changed() => sync.mark_changed(),
                        }
                    }
                    _ => return,
                }
            }
        });
        Some(Self { generation, task })
    }
}

async fn typescript(
    snapshot: &Diagnostics,
    events: &watch::Sender<Events>,
    writer: &Writer,
    replies: &mut mpsc::Receiver<Value>,
    next: &mut u64,
    sync: &watch::Receiver<u64>,
) {
    for (path, file) in &snapshot.files {
        if sync.has_changed().unwrap_or(true) {
            return;
        }
        if file.unversioned
            || file
                .latest
                .as_ref()
                .is_some_and(|batch| batch.revision == file.revision)
        {
            continue;
        }
        let Some(items) = ts_diagnostics(path, writer, replies, next, sync).await else {
            continue;
        };
        let decoded = Publication {
            path: path.clone(),
            file: file.clone(),
            items: &items,
        }
        .decode();
        events.send_if_modified(|state| {
            state.diagnostics.generation == snapshot.generation
                && state.diagnostics.publish(decoded)
        });
    }
}

// Only these three read-only commands are sent. Neither a completion command
// nor a server-supplied argument can reach executeCommand through this path.
async fn ts_diagnostics(
    path: &Path,
    writer: &Writer,
    replies: &mut mpsc::Receiver<Value>,
    next: &mut u64,
    sync: &watch::Receiver<u64>,
) -> Option<Vec<Value>> {
    let mut items = Vec::new();
    let mut stale = sync.clone();
    for command in [
        "syntacticDiagnosticsSync",
        "semanticDiagnosticsSync",
        "suggestionDiagnosticsSync",
    ] {
        if sync.has_changed().ok()? {
            return None;
        }
        *next += 1;
        let id = format!("den-diagnostics-{next}");
        // Never cancel a partial frame on the shared writer.
        let request = json!({
            "jsonrpc": "2.0", "id": id, "method": "workspace/executeCommand",
            "params": {
                "command": TS_REQUEST,
                "arguments": [command, {"file": file_uri(path), "includeLinePosition": true}]
            }
        });
        send(writer, request).await.ok()?;
        let reply = async {
            while let Some(value) = replies.recv().await {
                if value["id"] == id {
                    return Some(value);
                }
            }
            None
        };
        let response = tokio::select! {
            result = timeout(Duration::from_secs(4), reply) => result.ok()??,
            _ = stale.changed() => return None,
        };
        let result = &response["result"];
        if result["command"] != command || result["success"] != true {
            return None;
        }
        for item in result["body"]
            .as_array()?
            .iter()
            .take(MAX_DIAGNOSTICS - items.len())
        {
            items.push(ts_item(item)?);
        }
    }
    Some(items)
}

fn ts_item(item: &Value) -> Option<Value> {
    let position = |location: &Value| {
        Some(json!({
            "line":location["line"].as_u64()?.checked_sub(1)?,
            "character":location["offset"].as_u64()?.checked_sub(1)?
        }))
    };
    let severity = match item["category"].as_str()? {
        "error" => 1,
        "warning" => 2,
        "message" => 3,
        "suggestion" => 4,
        _ => return None,
    };
    Some(json!({
        "range": {
            "start": position(&item["startLocation"])?,
            "end": position(&item["endLocation"])?
        },
        "message": item["message"].as_str()?, "severity": severity,
        "code": item["code"].as_u64()?,
        "source": item["source"].as_str().unwrap_or("typescript")
    }))
}

// ngserver has no pull API. This private connection sees each file once,
// never receives didChange, and never enters the interactive server pool.
async fn angular(
    root: &Path,
    snapshot: &Diagnostics,
    events: &watch::Sender<Events>,
) -> io::Result<()> {
    let templates = snapshot
        .files
        .iter()
        .filter(|(path, file)| {
            Language::for_path(path) == Some(Language::Angular) && !file.unversioned
        })
        .collect::<Vec<_>>();
    if templates.is_empty() {
        return Ok(());
    }
    let server = Server::start(
        Language::Angular,
        root.to_owned(),
        &watch::Sender::default(),
    )
    .await?;
    let mut stream = server.connection.events.subscribe();
    let mut pending = templates.clone();
    let open = async {
        let companions = snapshot
            .files
            .iter()
            .filter(|(path, _)| Language::for_path(path) == Some(Language::JsTs))
            .collect::<Vec<_>>();
        for (path, file) in companions.into_iter().chain(templates.iter().copied()) {
            let template = Language::for_path(path) == Some(Language::Angular);
            if template {
                let mut target = file.clone();
                target.latest = None;
                target.encoding = server.encoding;
                target.unversioned = true;
                server.connection.events.send_modify(|e| {
                    e.diagnostics.files.insert(path.clone(), target);
                });
            }
            let params = json!({"textDocument": {
                "uri": file_uri(path), "version": file.version,
                "languageId": Language::Angular.id(path), "text": file.text.to_string()
            }});
            server
                .connection
                .notify("textDocument/didOpen", params)
                .await?;
            if template {
                // ngserver coalesces rapid opens into diagnostics for only the
                // last HTML file. Space them out, but don't wait on a silent file.
                let _ = timeout(
                    Duration::from_millis(450),
                    stream.wait_for(|e| e.diagnostics.latest(path).is_some()),
                )
                .await;
            }
        }
        Ok::<_, io::Error>(())
    };
    let mut receiver = server.connection.events.subscribe();
    let collect = async {
        while !pending.is_empty() {
            receiver.changed().await.map_err(io::Error::other)?;
            let checked = receiver.borrow_and_update();
            events.send_if_modified(|state| {
                if state.diagnostics.generation != snapshot.generation {
                    return false;
                }
                let before = pending.len();
                pending.retain(|(path, _)| {
                    let Some(result) = checked
                        .diagnostics
                        .files
                        .get(*path)
                        .filter(|f| f.latest.is_some())
                    else {
                        return true;
                    };
                    if let Some(current) = state.diagnostics.files.get_mut(*path) {
                        current.latest = result.latest.clone();
                        current.action_context = result.action_context.clone();
                    }
                    false
                });
                pending.len() != before
            });
        }
        Ok::<_, io::Error>(())
    };
    tokio::try_join!(open, collect)?;
    server.shutdown().await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{document::Severity, lsp::Source};
    use crop::Rope;

    #[test]
    fn ts_locations_are_one_based_utf16_and_codes_survive_for_quick_fixes() {
        let source = Source {
            path: "/tmp/model.ts".into(),
            text: Rope::from("// 😀\r\n'😀';foo"),
            revision: 3,
            dirty: true,
        };
        let mut files = Diagnostics::default();
        files.track(&source, 4, Encoding::Utf16);
        let mut raw = json!({
            "category":"error", "code":2304, "message":"Cannot find name 'foo'.",
            "startLocation":{"line":2,"offset":6}, "endLocation":{"line":2,"offset":9}
        });
        let items = [ts_item(&raw).unwrap()];
        let decoded = Publication {
            path: source.path.clone(),
            file: files.files[&source.path].clone(),
            items: &items,
        }
        .decode();
        assert_eq!(decoded.issues[0].range, 16..19);
        assert_eq!(decoded.issues[0].severity, Severity::Error);
        assert!(files.publish(decoded));
        assert_eq!(
            files.code_action_context(&source.path, 3, 1)[0]["code"],
            2304
        );
        raw["startLocation"]["offset"] = json!(0);
        assert!(ts_item(&raw).is_none());
    }
}
