use super::PiModel;
#[derive(Debug)]
pub enum PiControl {
    Review,
    ReviewReply {
        comment: String,
        body: String,
    },
    ReviewResolve {
        comment: String,
        resolved: bool,
    },
    SelectAgent(String),
    ListThinking,
    SetThinking {
        level: String,
        model: Option<PiModel>,
    },
    CycleThinking,
    CycleModel,
    New,
}

pub struct PiThinkingLevels {
    pub(crate) levels: Vec<String>,
    pub(crate) current: Option<String>,
}
