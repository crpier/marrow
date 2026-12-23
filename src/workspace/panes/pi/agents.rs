//! The session stays attached. Only the selected conversation owns Den's
//! transcript, delivery state and editable draft at any point in time.
use std::sync::Arc;

use super::{
    Effect, PiRequest, State, Workspace,
    pi::{PiAgent, PiControl},
};

#[derive(Default)]
pub(super) struct Agents {
    current: String,
    name: Option<String>,
    rows: Arc<[PiAgent]>,
    pub(super) switching_from: Option<State>,
}

impl Agents {
    pub(super) fn set_target(&mut self, key: String, name: Option<String>) {
        self.current = key;
        self.name = name;
    }

    pub(super) fn unavailable(&self) -> bool {
        !self.rows.is_empty()
            && !self
                .rows
                .iter()
                .any(|row| row.key == self.current && row.local)
    }
}

impl Workspace {
    pub(super) fn receive_pi_agents(&mut self, agents: Vec<PiAgent>) {
        self.pi.agents.rows = agents.into();
        self.refresh_agent_choices();
    }

    fn refresh_agent_choices(&mut self) {
        let current = self.pi.agents.current.clone();
        let rows = Arc::clone(&self.pi.agents.rows);
        self.update_pi_agents_picker(self.pi.selection_epoch, &current, &rows);
    }

    pub(super) fn open_pi_agents(&mut self) {
        self.start_pi_agents_picker();
        self.refresh_agent_choices();
    }

    pub(super) fn return_to_main_agent(&mut self) -> Option<Effect> {
        let epoch = self.pi_command_epoch().or_else(|| {
            self.message = "Attach a Pi Roam session first".into();
            None
        })?;
        let Some(target) = self.pi.agents.rows.iter().find(|row| row.main) else {
            self.message = "Waiting for the main Pi conversation".into();
            return None;
        };
        let key = target.key.clone();
        self.select_pi_agent(epoch, &key)
    }

    pub(in crate::workspace::panes) fn select_pi_agent(
        &mut self,
        epoch: u64,
        key: &str,
    ) -> Option<Effect> {
        let target = self.pi.agents.rows.iter().find(|row| row.key == key);
        if self.pi_command_epoch() != Some(epoch) || target.is_none() {
            self.message = "Conversation changed; reopen :piagents".into();
        } else if !target.is_some_and(|row| row.local) {
            self.message = "Open remote agents in Pi Roam".into();
        } else if self.pi.agents.current == key {
            self.focus_pi_draft();
        } else if !self.pi_can_close() || self.pi.models_pending || self.pi.thinking_pending {
            self.message = "Wait for the pending Pi request before switching agents".into();
        } else if self.pi_draft_slot_available() && self.focus_pi_draft() {
            self.pi.agents.switching_from = Some(self.pi.state);
            self.pi.state = State::Switching;
            return Some(Effect::Pi(PiRequest::Control(PiControl::SelectAgent(
                key.into(),
            ))));
        }
        None
    }

    pub(crate) fn pi_agent_name(&self) -> Option<&str> {
        self.pi.agents.name.as_deref()
    }

    pub(crate) fn pi_agents_label(&self) -> Option<String> {
        let roster = &self.pi.agents;
        if roster.unavailable() {
            return Some("Unavailable".into());
        }
        let count = roster.rows.iter().filter(|row| !row.main).count();
        if count == 0 {
            return None;
        }
        let working = roster
            .rows
            .iter()
            .filter(|row| row.key != roster.current && row.status == "Working")
            .count();
        let noun = if count == 1 { "subagent" } else { "subagents" };
        Some(if working == 0 {
            format!("{count} {noun}")
        } else {
            format!("{count} {noun} · {working} working elsewhere")
        })
    }
}
