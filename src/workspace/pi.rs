//! One Pi Roam client attachment. The local bridge owns no agent or session data.
mod bridge;
mod commands;
mod controls;
mod delivery;
mod metrics;
mod tools;
pub(super) mod transcript;
use crate::document::{Document, rendered_markdown::render_conversation};
use bridge::run;
pub(super) use bridge::{RoamSession, list_sessions};
pub use commands::{PiCommandKind, PiDiscoveredCommand};
pub use controls::{PiControl, PiThinkingLevels};
pub use delivery::{PiDelivery, PiDeliveryKind, PiMessage};
pub use metrics::PiSessionStats;
use serde_json::Value;
use std::{io, path::PathBuf};
use tokio::sync::mpsc;
pub(super) const MAX_DRAFT_BYTES: usize = 8 * 1024;
const MAX_RECORD: usize = 16 * 1024 * 1024;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PiNoticeLevel {
    Info,
    Warning,
    Error,
}

pub enum PiRequest {
    DiscoverCommands(u64),
    Open {
        generation: u64,
        directory: PathBuf,
        session: Option<String>,
    },
    Control(PiControl),
    Deliver(PiDelivery),
    CompactCheck {
        id: u64,
        since: u64,
    },
    Compact {
        id: u64,
        instructions: String,
        since: u64,
    },
    ListModels,
    SetModel(PiModel),
    Name(String),
    Tools(Option<u64>),
    ToggleThinking,
    Abort,
    Close,
    Switch(PiResume),
    Quit,
}

pub struct PiResume {
    pub directory: PathBuf,
    pub session: String,
}

pub enum PiAction {
    DiscoverCommands(u64),
    Control(PiControl),
    Deliver(PiDelivery),
    CompactCheck {
        id: u64,
        since: u64,
    },
    Compact {
        id: u64,
        instructions: String,
        since: u64,
    },
    ListModels,
    SetModel(PiModel),
    Name(String),
    Tools(Option<u64>),
    ToggleThinking,
    Abort,
    Close,
    Switch(PiResume),
    Quit,
    Shutdown,
}

#[derive(Clone, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub struct PiModel {
    provider: String,
    id: String,
    image_input: bool,
}

impl PiModel {
    pub(crate) fn parse(value: &Value) -> Option<Self> {
        let field = |key| {
            let value = value[key].as_str()?;
            (!value.is_empty() && value.len() <= 256 && !value.chars().any(char::is_control))
                .then(|| value.to_owned())
        };
        Some(Self {
            provider: field("provider")?,
            id: field("id")?,
            image_input: value["input"]
                .as_array()
                .is_some_and(|inputs| inputs.iter().any(|input| input == "image")),
        })
    }

    pub(crate) fn accepts_images(&self) -> bool {
        self.image_input
    }

    pub(crate) fn id(&self) -> &str {
        &self.id
    }

    pub(crate) fn label(&self) -> String {
        format!("{}/{}", self.provider, self.id)
    }
}

/// The session ID is the picker key. Drafts also require a matching Roam, person and conversation.
#[derive(Clone, PartialEq, Eq)]
pub struct PiSavedSession {
    pub path: PathBuf,
    pub id: String,
}

pub struct PiUpdate {
    pub generation: u64,
    pub event: PiEvent,
}

/// One conversation in the attached Roam session. Names may be reused after archival.
#[derive(Clone, Debug, serde::Deserialize, PartialEq, Eq)]
pub struct PiAgent {
    pub key: String,
    pub name: String,
    pub status: String,
    pub main: bool,
    pub local: bool,
}

#[derive(Debug, serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PiReview {
    pub id: String,
    pub root: PathBuf,
    pub path: PathBuf,
    pub side: String,
    pub line: usize,
    pub end_line: usize,
    pub quote: String,
    pub body: String,
    pub resolved: bool,
    pub local: bool,
    pub draft: bool,
}

pub enum PiEvent {
    Reviews {
        session: String,
        repository: Option<PathBuf>,
        threads: Vec<PiReview>,
    },
    ReviewFailed(String),
    AgentTarget {
        key: String,
        name: Option<String>,
    },
    Agents(Vec<PiAgent>),
    Commands {
        request: u64,
        result: Result<Vec<PiDiscoveredCommand>, String>,
    },
    View(Box<Document>),
    Busy,
    Ready,
    Model(Option<PiModel>),
    SessionFile(PathBuf),
    SessionSaved(PiSavedSession),
    SessionWorkingDirectory(PathBuf),
    SessionInfo {
        id: Option<String>,
        name: Option<String>,
        thinking: Option<String>,
    },
    SessionStats(Option<PiSessionStats>),
    Models(Result<(Vec<PiModel>, Option<PiModel>), String>),
    ThinkingLevels(Result<PiThinkingLevels, String>),
    FreshSession,
    Queue {
        steering: Vec<String>,
        follow_up: Vec<String>,
    },
    Delivered {
        id: u64,
        result: Result<(), String>,
    },
    CompactChecked {
        id: u64,
        result: Result<bool, String>,
    },
    CompactDeferred(u64),
    CompactFinished {
        id: u64,
        result: Result<(), String>,
    },
    ContextCompacted {
        estimated: Option<u64>,
        window: Option<u64>,
        automatic: u64,
    },
    DispatchFailed(PiAction),
    Notice(String),
    Feedback {
        level: PiNoticeLevel,
        message: String,
    },
    ExtensionStatus {
        key: String,
        text: Option<String>,
    },
    Retry {
        active: Option<String>,
        level: PiNoticeLevel,
        message: String,
    },
    SwitchRefused {
        reason: String,
        busy: bool,
    },
    SwitchClosed(PiResume),
    CloseRefused {
        reason: String,
        busy: bool,
    },
    Ended(Option<String>),
}

pub async fn run_pi(
    generation: u64,
    directory: PathBuf,
    session: Option<String>,
    actions: mpsc::Receiver<PiAction>,
    updates: mpsc::Sender<PiUpdate>,
) {
    let event = match run(directory, session, actions, &updates, generation).await {
        Ok(Some(target)) => PiEvent::SwitchClosed(target),
        Ok(None) => PiEvent::Ended(None),
        Err(error) => PiEvent::Ended(Some(error.to_string())),
    };
    let _ = updates.send(PiUpdate { generation, event }).await;
}

fn brief(text: &str) -> String {
    text.chars()
        .take(240)
        .map(|ch| if ch.is_control() { ' ' } else { ch })
        .collect()
}

pub(super) fn starting() -> io::Result<Document> {
    render_conversation(["# Pi\n\nConnecting to Pi Roam…"])
}
