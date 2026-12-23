//! Bounded JSON lines between Den and its local Roam client. No automatic replay:
//! a connection lost before a send receipt leaves the outcome unknown.
use super::{
    MAX_RECORD, PiAction, PiCommandKind, PiControl, PiDeliveryKind, PiDiscoveredCommand, PiEvent,
    PiModel, PiResume, PiSavedSession, PiSessionStats, PiThinkingLevels, PiUpdate, brief,
    delivery::remote_queue, transcript::Transcript,
};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    io,
    path::PathBuf,
    process::Stdio,
    sync::atomic::{AtomicBool, Ordering},
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    process::{Child, ChildStdout, Command},
    sync::mpsc,
};

#[derive(Deserialize)]
pub(in crate::workspace) struct RoamSession {
    pub id: String,
    pub name: String,
    pub directory: PathBuf,
}

fn spawn(mode: &str) -> io::Result<Child> {
    let path = std::env::var_os("DEN_ROAM_BRIDGE")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("roam/bridge.mjs"));
    if !path.is_absolute() || !path.is_file() {
        return Err(io::Error::other(
            "Set DEN_ROAM_BRIDGE to the absolute path of roam/bridge.mjs",
        ));
    }
    Command::new("node")
        .arg(path)
        .arg(mode)
        .kill_on_drop(true)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|error| {
            io::Error::other(format!(
                "Cannot start Pi Roam bridge (requires Node): {error}"
            ))
        })
}

pub(in crate::workspace) fn list_sessions(cancel: &AtomicBool) -> io::Result<Vec<RoamSession>> {
    // The picker already runs on a blocking worker, sometimes inside a Tokio runtime.
    std::thread::scope(|scope| {
        scope
            .spawn(|| {
                let runtime = tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()?;
                runtime.block_on(async {
                    let mut child = spawn("list")?;
                    let mut records = Records::new(&mut child)?;
                    let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
                    loop {
                        if cancel.load(Ordering::Relaxed) {
                            return Err(io::ErrorKind::Interrupted.into());
                        }
                        if tokio::time::Instant::now() >= deadline {
                            return Err(io::Error::other("Roam session list timed out"));
                        }
                        if let Ok(result) =
                            tokio::time::timeout(Duration::from_millis(50), records.next()).await
                        {
                            let mut record = result?;
                            return serde_json::from_value(record["sessions"].take())
                                .map_err(io::Error::other);
                        }
                    }
                })
            })
            .join()
            .map_err(|_| io::Error::other("Roam session listing failed"))?
    })
}

struct Records {
    reader: BufReader<ChildStdout>,
    bytes: Vec<u8>,
}
impl Records {
    fn new(child: &mut Child) -> io::Result<Self> {
        Ok(Self {
            reader: BufReader::new(
                child
                    .stdout
                    .take()
                    .ok_or_else(|| io::Error::other("Missing Roam output"))?,
            ),
            bytes: Vec::new(),
        })
    }
    // Partial lines survive select! cancellation, including during session discovery.
    async fn next(&mut self) -> io::Result<Value> {
        loop {
            let bytes = self.reader.fill_buf().await?;
            if bytes.is_empty() {
                return Err(io::Error::other(
                    "Pi Roam disconnected; check bridge setup in docs/roam.md",
                ));
            }
            let end = bytes.iter().position(|&b| b == b'\n');
            let len = end.map_or(bytes.len(), |i| i + 1);
            if self.bytes.len() + len > MAX_RECORD {
                return Err(io::Error::other("Roam record too large"));
            }
            self.bytes.extend_from_slice(&bytes[..len]);
            self.reader.consume(len);
            if end.is_some() {
                let value: Value = serde_json::from_slice(&self.bytes)?;
                self.bytes.clear();
                if value["type"] == "error" {
                    return Err(io::Error::other(brief(
                        value["message"]
                            .as_str()
                            .unwrap_or("Roam connection failed"),
                    )));
                }
                return Ok(value);
            }
        }
    }
}

#[derive(Default)]
struct Attachment {
    transcript: Transcript,
    busy: bool,
    id: Option<String>,
    name: Option<String>,
}
impl Attachment {
    fn render(&self) -> io::Result<PiEvent> {
        Ok(PiEvent::View(Box::new(self.transcript.render(self.busy)?)))
    }
    fn activity(&self) -> PiEvent {
        if self.busy {
            PiEvent::Busy
        } else {
            PiEvent::Ready
        }
    }
    fn receive(&mut self, value: &Value) -> io::Result<Vec<PiEvent>> {
        let mut events = Vec::new();
        let action = value["action"].as_str().unwrap_or_default();
        let id = || {
            value["id"]
                .as_u64()
                .ok_or_else(|| io::Error::other("Missing Roam receipt ID"))
        };
        match value["type"].as_str() {
            Some("attached") => {
                let session: RoamSession = serde_json::from_value(value.clone())?;
                let key = value["key"]
                    .as_str()
                    .ok_or_else(|| io::Error::other("Missing Roam identity"))?;
                if !session.directory.is_absolute() || session.id.is_empty() || key.is_empty() {
                    return Err(io::Error::other("Invalid Roam session"));
                }
                *self = Self::default();
                self.id = Some(session.id.clone());
                self.name = Some(session.name);
                if value["fresh"] == true {
                    events.push(PiEvent::FreshSession);
                }
                events.extend([
                    PiEvent::AgentTarget {
                        key: value["conversation"]
                            .as_str()
                            .ok_or_else(|| io::Error::other("Missing Roam conversation"))?
                            .into(),
                        name: value["agentName"].as_str().map(brief),
                    },
                    PiEvent::SessionWorkingDirectory(session.directory),
                    PiEvent::SessionFile(session.id.clone().into()),
                    PiEvent::SessionSaved(PiSavedSession {
                        path: session.id.into(),
                        id: key.into(),
                    }),
                    PiEvent::SessionInfo {
                        id: self.id.clone(),
                        name: self.name.clone(),
                        thinking: None,
                    },
                ]);
            }
            Some("reviews") => {
                if let Some(session) = value["session"]
                    .as_str()
                    .filter(|id| Some(*id) == self.id.as_deref())
                {
                    match serde_json::from_value(value["threads"].clone()) {
                        Ok(threads) => events.push(PiEvent::Reviews {
                            session: session.into(),
                            repository: value["repository"].as_str().map(PathBuf::from),
                            threads,
                        }),
                        Err(_) => events.push(PiEvent::ReviewFailed(
                            "Invalid Pi Roam review snapshot".into(),
                        )),
                    }
                }
            }
            Some("agents") => {
                events.push(PiEvent::Agents(serde_json::from_value(
                    value["agents"].clone(),
                )?));
            }
            Some("view") => {
                self.busy = value["busy"]
                    .as_bool()
                    .ok_or_else(|| io::Error::other("Missing Roam activity"))?;
                self.transcript.load(&value["messages"])?;
                if let Some((steering, follow_up)) = remote_queue(value) {
                    events.push(PiEvent::Queue {
                        steering,
                        follow_up,
                    });
                }
                if value["stats"].is_object() {
                    events.push(PiEvent::SessionStats(Some(PiSessionStats::parse(
                        &value["stats"],
                    ))));
                }
                events.extend([self.render()?, self.activity()]);
            }
            Some("templates") => {
                let rows = value["templates"]
                    .as_array()
                    .ok_or_else(|| io::Error::other("Invalid Roam template list"))?;
                let commands = rows
                    .iter()
                    .take(4096)
                    .filter_map(|row| {
                        let label = row["label"].as_str()?;
                        if !label.starts_with('/')
                            || label.len() > 256
                            || label.chars().any(|c| c.is_control() || c.is_whitespace())
                        {
                            return None;
                        }
                        Some(PiDiscoveredCommand {
                            label: label.into(),
                            kind: PiCommandKind::Template,
                            detail: brief(row["detail"].as_str().unwrap_or_default()),
                            origin: row["origin"].as_str().map(brief),
                        })
                    })
                    .collect();
                events.push(PiEvent::Commands {
                    request: id()?,
                    result: Ok(commands),
                });
            }
            Some("state") => {
                let model = PiModel::parse(&value["model"]);
                let thinking = value["thinking"].as_str().map(str::to_owned);
                if let Some(name) = value["name"].as_str() {
                    self.name = Some(name.into());
                }
                events.push(PiEvent::Model(model.clone()));
                events.push(PiEvent::SessionInfo {
                    id: self.id.clone(),
                    name: self.name.clone(),
                    thinking: thinking.clone(),
                });
                match action {
                    "models" => {
                        let models = value["models"]
                            .as_array()
                            .ok_or_else(|| io::Error::other("Invalid Roam models"))?;
                        events.push(PiEvent::Models(Ok((
                            models
                                .iter()
                                .take(4096)
                                .filter_map(PiModel::parse)
                                .collect(),
                            model,
                        ))));
                    }
                    "thinking" => events.push(PiEvent::ThinkingLevels(Ok(PiThinkingLevels {
                        levels: serde_json::from_value(value["levels"].clone())?,
                        current: thinking,
                    }))),
                    _ => {}
                }
            }
            Some("result") => {
                let result = value["error"]
                    .as_str()
                    .map_or(Ok(()), |reason| Err(brief(reason)));
                match action {
                    "reviewReply" | "reviewResolve" => events.push(PiEvent::Notice(match result {
                        Err(reason) => reason,
                        Ok(()) if action == "reviewReply" => {
                            "Reply saved as a draft in Roam Changes; not sent".into()
                        }
                        Ok(()) => "Updated review in Roam; :pireview refreshes Quickfix".into(),
                    })),
                    "send" => {
                        events.extend([PiEvent::Delivered { id: id()?, result }, self.activity()])
                    }
                    "compact" => events.extend([
                        PiEvent::CompactFinished { id: id()?, result },
                        self.activity(),
                    ]),
                    _ => {
                        if let Err(reason) = result {
                            events.push(match action {
                                "review" => PiEvent::ReviewFailed(reason),
                                "select" | "new" => PiEvent::SwitchRefused {
                                    reason,
                                    busy: self.busy,
                                },
                                "templates" => PiEvent::Commands {
                                    request: id()?,
                                    result: Err(reason),
                                },
                                "models" => PiEvent::Models(Err(reason)),
                                "thinking" => PiEvent::ThinkingLevels(Err(reason)),
                                _ => PiEvent::Notice(reason),
                            });
                        }
                    }
                }
            }
            _ => return Err(io::Error::other("Unknown Roam bridge response")),
        }
        Ok(events)
    }
}

pub(super) async fn run(
    directory: PathBuf,
    session: Option<String>,
    mut actions: mpsc::Receiver<PiAction>,
    updates: &mpsc::Sender<PiUpdate>,
    generation: u64,
) -> io::Result<Option<PiResume>> {
    let mut child = spawn("attach")?;
    let mut writer = child
        .stdin
        .take()
        .ok_or_else(|| io::Error::other("Missing Roam input"))?;
    let mut records = Records::new(&mut child)?;
    let mut state = Attachment::default();
    let open = json!({"type":"open","version":1,"directory":directory,"session":session});
    write(&mut writer, open).await?;
    let mut connecting = true;
    let deadline = tokio::time::sleep(Duration::from_secs(45));
    tokio::pin!(deadline);
    loop {
        let input = tokio::select! {
            _ = &mut deadline, if connecting => return Err(io::Error::other("Pi Roam connection timed out")),
            record = records.next() => Input::Record(record?),
            action = actions.recv() => Input::Action(action.unwrap_or(PiAction::Shutdown)),
        };
        let events = match input {
            Input::Record(record) => {
                if record["type"] == "view" {
                    connecting = false;
                }
                state.receive(&record)?
            }
            Input::Action(action) => match action {
                PiAction::Shutdown | PiAction::Quit | PiAction::Close => return Ok(None),
                PiAction::Switch(target) => return Ok(Some(target)),
                PiAction::Tools(key) => {
                    state.transcript.change_tools(key);
                    let mut events = vec![state.render()?];
                    if key.is_none() {
                        events.push(PiEvent::Notice(
                            state.transcript.tool_display_feedback().into(),
                        ));
                    }
                    events
                }
                PiAction::ToggleThinking => {
                    state.transcript.toggle_thinking();
                    vec![
                        state.render()?,
                        PiEvent::Notice(state.transcript.thinking_display_feedback().into()),
                    ]
                }
                PiAction::CompactCheck { id, .. } => vec![PiEvent::CompactChecked {
                    id,
                    result: Ok(false),
                }],
                PiAction::Deliver(delivery) if delivery.message.has_images() => vec![
                    PiEvent::Delivered {
                        id: delivery.id,
                        result: Err("Attach images in Pi Roam".into()),
                    },
                    state.activity(),
                ],
                action => {
                    write(&mut writer, command(action)?).await?;
                    continue;
                }
            },
        };
        for event in events {
            if updates.send(PiUpdate { generation, event }).await.is_err() {
                return Ok(None);
            }
        }
    }
}

enum Input {
    Record(Value),
    Action(PiAction),
}

async fn write(writer: &mut tokio::process::ChildStdin, value: Value) -> io::Result<()> {
    let mut bytes = serde_json::to_vec(&value)?;
    bytes.push(b'\n');
    tokio::time::timeout(Duration::from_secs(3), writer.write_all(&bytes))
        .await
        .map_err(|_| io::Error::other("Pi Roam bridge input stalled"))?
}

fn command(action: PiAction) -> io::Result<Value> {
    Ok(match action {
        PiAction::DiscoverCommands(id) => json!({"type":"templates","id":id}),
        PiAction::Deliver(delivery) => {
            let when_busy = if delivery.kind == PiDeliveryKind::Steer {
                "steer"
            } else {
                "followUp"
            };
            json!({"type":"send", "id":delivery.id, "text":delivery.message.text(), "whenBusy":when_busy})
        }
        PiAction::Abort => json!({"type":"abort"}),
        PiAction::Compact {
            id, instructions, ..
        } => json!({"type":"compact","id":id,"instructions":instructions}),
        PiAction::ListModels => json!({"type":"models"}),
        PiAction::SetModel(model) => {
            json!({"type":"setModel","provider":model.provider,"model":model.id})
        }
        PiAction::Name(name) => json!({"type":"rename","name":name}),
        PiAction::Control(control) => match control {
            PiControl::Review => json!({"type":"review"}),
            PiControl::ReviewReply { comment, body } => {
                json!({"type":"reviewReply","comment":comment,"body":body})
            }
            PiControl::ReviewResolve { comment, resolved } => {
                json!({"type":"reviewResolve","comment":comment,"resolved":resolved})
            }
            PiControl::SelectAgent(key) => json!({"type":"select","key":key}),
            PiControl::New => json!({"type":"new"}),
            PiControl::ListThinking => json!({"type":"thinking"}),
            PiControl::CycleThinking => json!({"type":"cycleThinking"}),
            PiControl::CycleModel => json!({"type":"cycleModel"}),
            PiControl::SetThinking { level, .. } => json!({"type":"setThinking","level":level}),
        },
        _ => return Err(io::Error::other("Unexpected Roam request")),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::workspace::pi::{PiDelivery, PiMessage};

    #[test]
    fn send_goes_to_roam_even_when_it_is_busy() {
        for (kind, mode) in [
            (PiDeliveryKind::Prompt, "followUp"),
            (PiDeliveryKind::FollowUp, "followUp"),
            (PiDeliveryKind::Steer, "steer"),
        ] {
            let message = PiMessage::new("hello\nthere".into(), &[]).unwrap();
            let action = PiAction::Deliver(PiDelivery {
                id: 31,
                kind,
                message,
            });
            assert_eq!(
                command(action).unwrap(),
                json!({"type":"send","id":31,"whenBusy":mode,"text":"hello\nthere"})
            );
        }
    }

    #[test]
    fn queue_and_receipts_do_not_create_transcript_entries() {
        let mut attached = Attachment::default();
        let events=attached.receive(&json!({"type":"view","busy":true,"messages":[{"role":"user","content":"first"}],"steering":[],"followUp":["second"]})).unwrap();
        assert!(
            matches!(&events[..],[PiEvent::Queue{follow_up,..},PiEvent::View(view),PiEvent::Busy] if follow_up==&["second"] && view.snapshot().to_string().contains("first") && !view.snapshot().to_string().contains("second"))
        );
        let receipt = attached
            .receive(&json!({"type":"result","action":"send","id":34,"error":"refused"}))
            .unwrap();
        assert!(matches!(
            &receipt[..],
            [
                PiEvent::Delivered {
                    id: 34,
                    result: Err(_)
                },
                PiEvent::Busy
            ]
        ));
        assert!(
            attached
                .receive(&json!({"type":"result","action":"send"}))
                .is_err()
        );
    }
}
