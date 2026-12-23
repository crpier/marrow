use crate::workspace::pi::{self, PiControl, PiModel, PiRequest, PiThinkingLevels};

use super::{DraftAttachment, Effect, State, Workspace};

impl Workspace {
    pub(super) fn pi_can_change_settings(&self) -> bool {
        self.pi.state == State::Idle
            && !self.pi_busy_delivery()
            && !self.pi.models_pending
            && !self.pi.thinking_pending
    }

    pub(super) fn pi_control(&mut self, control: PiControl) -> Option<Effect> {
        if !self.pi_can_change_settings() {
            self.message = "Attach an idle Pi session to use this action".into();
            return None;
        }
        match control {
            PiControl::ListThinking => {
                self.start_pi_thinking_picker();
                self.pi.thinking_pending = true;
            }
            PiControl::New => {
                // Reserve room even for an empty draft: edits can arrive while waiting for Roam.
                if !self.pi_draft_slot_available() {
                    return None;
                }
                // Block submission or a second switch until Pi acknowledges this one.
                self.pi.state = State::Switching;
            }
            _ => {}
        }
        Some(Effect::Pi(PiRequest::Control(control)))
    }

    pub(super) fn finish_pi_thinking(&mut self, result: Result<PiThinkingLevels, String>) {
        if std::mem::take(&mut self.pi.thinking_pending) {
            self.finish_pi_thinking_picker(self.pi.selection_epoch, self.pi.model.clone(), result);
        }
    }

    pub(in crate::workspace::panes) fn select_pi_thinking(
        &mut self,
        epoch: u64,
        model: &Option<PiModel>,
        level: &str,
    ) -> Option<Effect> {
        if self.pi.selection_epoch != epoch
            || &self.pi.model != model
            || !self.pi_can_change_settings()
        {
            self.message =
                "Pi session or model changed, or is working; thinking level unchanged".into();
            return None;
        }
        self.pi_control(PiControl::SetThinking {
            level: level.to_owned(),
            model: model.clone(),
        })
    }

    pub(super) fn pi_control_dispatch_failed(&mut self, control: PiControl) {
        match control {
            PiControl::Review => self.review_failed("Could not request Pi reviews".into()),
            PiControl::ReviewReply { .. } | PiControl::ReviewResolve { .. } => {
                self.message = "Review change not sent; check Roam".into()
            }
            PiControl::SelectAgent(_) => {
                if let Some(state) = self.pi.agents.switching_from.take() {
                    self.pi.state = state;
                }
                self.message = "Pi Roam did not receive the conversation switch; draft kept".into();
            }
            PiControl::ListThinking => {
                self.finish_pi_thinking(Err("Could not request the Pi thinking levels".into()))
            }
            PiControl::New => {
                self.pi.state = State::Idle;
                self.message = "Pi did not receive the new-session request; draft kept".into();
            }
            _ => self.message = "Pi could not receive the settings request; draft kept".into(),
        }
    }

    pub(super) fn finish_pi_fresh_session(&mut self) {
        if self.pi.state != State::Switching || self.pi.switch_draft.is_some() {
            return;
        }
        self.retire_pi_session_views();
        self.pi.feedback = Default::default();
        self.pi.review = Default::default();
        self.disconnect_pi_delivery();
        let switching_agent = self.pi.agents.switching_from.take().is_some();
        let retained = self.rotate_pi_draft(if switching_agent {
            DraftAttachment::Resume
        } else {
            DraftAttachment::Fresh
        });
        if !switching_agent {
            self.pi.agents = Default::default();
        }
        // Create the new Roam session in the current agent directory.
        self.pi.session_file = None;
        self.pi.session_id = None;
        self.pi.session_name = None;
        self.pi.thinking = None;
        self.pi.model = None;
        self.pi.stats = None;
        self.pi.selection_epoch = self.pi.selection_epoch.wrapping_add(1);
        self.pi.state = State::Starting;
        self.pi.cached = pi::starting().ok().map(Box::new);
        self.pi.reset_transcript = true;
        self.flush_pi_view();
        self.message = if switching_agent {
            "Switched Pi conversation; nothing sent"
        } else if retained {
            "Fresh Pi session; old draft kept, recover via :piqueue"
        } else {
            "Fresh Pi session; nothing sent"
        }
        .into();
    }
}
