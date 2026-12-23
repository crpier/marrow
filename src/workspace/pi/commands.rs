#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PiCommandKind {
    Action,
    Skill,
    Template,
    Extension,
}

#[derive(Debug, PartialEq, Eq)]
pub struct PiDiscoveredCommand {
    pub(crate) label: String,
    pub(crate) kind: PiCommandKind,
    pub(crate) detail: String,
    pub(crate) origin: Option<String>,
}
