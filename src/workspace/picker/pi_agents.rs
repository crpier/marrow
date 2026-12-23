//! Live chooser for conversations in one Roam attachment.
use super::{AtomicBool, Candidate, Picker, Source, Target, Workspace, filter};
use crate::workspace::pi::PiAgent;

pub(super) struct List {
    epoch: u64,
    pub(super) reselect: bool,
}

impl Workspace {
    pub(in crate::workspace) fn start_pi_agents_picker(&mut self) {
        let Some(epoch) = self.pi_command_epoch() else {
            self.message = "Attach a Pi session to choose an agent".into();
            return;
        };
        self.cancel_open();
        self.cancel_clipboard_paste();
        let mut picker = Picker::new(Source::PiAgents);
        picker.pi_agents = Some(List {
            epoch,
            reselect: false,
        });
        picker.error = Some("Listing Pi agents…".into());
        self.picker = Some(picker);
    }

    pub(in crate::workspace) fn update_pi_agents_picker(
        &mut self,
        epoch: u64,
        current: &str,
        agents: &[PiAgent],
    ) {
        let mut active = self.picker.as_mut();
        while let Some(picker) = active {
            let Some(list) = &picker.pi_agents else {
                active = picker.previous_picker_mut();
                continue;
            };
            if list.epoch == epoch {
                picker.update_agents(epoch, current, agents);
            }
            return;
        }
    }
}

fn agent_key(target: &Target) -> Option<&str> {
    match target {
        Target::PiAgent { key, .. } => Some(key),
        _ => None,
    }
}

impl Picker {
    fn update_agents(&mut self, epoch: u64, current: &str, agents: &[PiAgent]) {
        let rows: Vec<_> = agents
            .iter()
            .map(|agent| {
                let main = if agent.main && !agent.name.eq_ignore_ascii_case("main") {
                    " (main)"
                } else {
                    ""
                };
                let remote = if agent.local {
                    ""
                } else {
                    " · remote unsupported"
                };
                Candidate {
                    label: format!("{}{main}  ·  {}{remote}", agent.name, agent.status),
                    target: Target::PiAgent {
                        key: agent.key.clone(),
                        current: agent.key == current,
                        epoch,
                    },
                }
            })
            .collect();
        // A pending filter and queued Enter refer to a different roster.
        self.cancel();
        self.acceptance = None;
        let offset = self.selected.saturating_sub(self.first_visible);
        let selected = self.target(self.selected).and_then(agent_key);
        let (matches, error) = match filter(&rows, self.query(), self.mode, &AtomicBool::new(false))
        {
            Ok(matches) => (matches, None),
            Err(error) => (Vec::new(), Some(error)),
        };
        let position = matches
            .iter()
            .position(|&i| agent_key(&rows[i].target) == Some(selected.unwrap_or(current)));
        // Never let an archived agent's replacement inherit Enter, even if it
        // has the same name or the same position in the filtered list.
        if selected.is_some()
            && position.is_none()
            && let Some(list) = &mut self.pi_agents
        {
            list.reselect = true;
        }
        self.selected = position.unwrap_or(0);
        self.first_visible = self.selected.saturating_sub(offset);
        self.matches = matches;
        self.error = error;
        self.candidates = Some(rows.into());
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        document::Document,
        editing::Input,
        workspace::{Effect, PickerRowKind},
    };

    fn open() -> (Workspace, u64) {
        let mut workspace = Workspace::new(Document::from_text(""));
        workspace.layout_panes(100, 25);
        for c in ":pi".chars() {
            assert!(workspace.handle(Input::Char(c)).is_none());
        }
        assert!(matches!(
            workspace.handle(Input::Enter),
            Some(Effect::Pi(_))
        ));
        let epoch = workspace.pi_command_epoch().unwrap();
        workspace.start_pi_agents_picker();
        (workspace, epoch)
    }

    fn agent(key: &str, status: &str) -> PiAgent {
        PiAgent {
            key: key.into(),
            name: if key == "1" { "Planner" } else { "Review" }.into(),
            status: status.into(),
            main: key == "1",
            local: key != "3",
        }
    }

    #[test]
    fn live_agents_keep_filtered_selection_by_key_not_name_or_position() {
        let (mut w, epoch) = open();
        let mut agents = [
            agent("1", "Idle"),
            agent("2", "Working"),
            agent("3", "Failed"),
        ];
        w.update_pi_agents_picker(epoch, "2", &agents);
        let picker = w.picker().unwrap();
        assert_eq!(picker.selection(), 1);
        assert!(matches!(
            picker.row_kind(1),
            Some(PickerRowKind::CurrentChoice(true))
        ));
        assert_eq!(picker.label(0), Some("Planner (main)  ·  Idle"));
        assert_eq!(
            picker.label(2),
            Some("Review  ·  Failed · remote unsupported")
        );
        let Some(Effect::Picker(filter)) = w.handle(Input::Paste("review".into())) else {
            panic!("expected a filter");
        };
        assert!(w.finish_picker(filter.run()).is_none());
        assert_eq!(w.picker().unwrap().len(), 2);
        w.handle(Input::Down);
        let selected = |w: &Workspace| {
            let p = w.picker().unwrap();
            p.target(p.selection())
                .and_then(agent_key)
                .unwrap()
                .to_owned()
        };
        assert_eq!(selected(&w), "3");
        agents[2].status = "Idle".into();
        agents.swap(1, 2);
        w.update_pi_agents_picker(epoch, "2", &agents);
        w.update_pi_agents_picker(epoch + 1, "1", &[]);
        assert_eq!(selected(&w), "3");
        let picker = w.picker().unwrap();
        assert_eq!(picker.selection(), 0);
        assert_eq!(picker.query(), "review");
        assert!(picker.label(0).unwrap().contains("Idle"));
    }

    #[test]
    fn agent_removed_during_browsing_cannot_redirect_enter_to_a_reused_name() {
        let (mut w, epoch) = open();
        w.update_pi_agents_picker(epoch, "2", &[agent("2", "Working")]);
        w.update_pi_agents_picker(epoch, "2", &[agent("4", "Idle")]);
        assert!(w.handle(Input::Enter).is_none());
        assert!(
            w.picker()
                .unwrap()
                .status()
                .unwrap()
                .contains("no longer listed")
        );
        w.handle(Input::Down);
        assert!(w.picker().unwrap().status().is_none());
        let Some(Effect::Picker(filter)) = w.handle(Input::Paste("Review".into())) else {
            panic!("expected a filter");
        };
        let stale = filter.run();
        assert!(w.handle(Input::Enter).is_none());
        assert!(w.picker().unwrap().acceptance.is_some());
        w.update_pi_agents_picker(epoch, "2", &[agent("5", "Idle")]);
        assert!(w.finish_picker(stale).is_none());
        let picker = w.picker().unwrap();
        assert!(picker.acceptance.is_none());
        assert_eq!(picker.target(0).and_then(agent_key), Some("5"));
    }
}
