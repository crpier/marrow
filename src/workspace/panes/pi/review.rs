//! Roam owns threads. Quickfix pins a snapshot, so a new reply cannot move a
//! selection or turn a pending Enter into a visit to a different finding.
use std::path::{Component, PathBuf};

use super::{DocumentId, Effect, PaneId, PiRequest, RegisterValue, State, TabId, Workspace};
use crate::{
    editing::{panes::ReviewCommand, registers::RegisterKind},
    workspace::{InputOwner, PiControl, PiReview},
};

#[derive(Default)]
pub(super) struct Inbox {
    pending: Option<Pin>,
    threads: Vec<PiReview>,
    open: Option<usize>,
}

struct Pin {
    all: bool,
    tab: TabId,
    pane: PaneId,
    document: DocumentId,
    list: u64,
    quickfix: bool,
}

impl Pin {
    fn still_here(&self, w: &Workspace) -> bool {
        self.tab == w.active_tab_id()
            && self.pane == w.active_pane()
            && self.document == w.active_document_id()
            && self.list == w.panes.tabs.layout.quickfix.generation
            && match w.input_owner() {
                InputOwner::Editor => !self.quickfix && w.modal.is_idle_normal(),
                InputOwner::Quickfix => {
                    self.quickfix
                        && w.quickfix_buffer()
                            .is_some_and(|b| b.modal.is_idle_normal() && b.prompt.is_none())
                }
                _ => false,
            }
    }
}

fn clean(text: &str) -> String {
    text.chars()
        .map(|c| if c.is_control() && c != '\n' { ' ' } else { c })
        .collect()
}

impl Workspace {
    pub(in crate::workspace) fn cancel_review_pin(&mut self) {
        self.pi.review.pending = None;
    }

    pub(crate) fn pi_open_reviews(&self) -> Option<usize> {
        self.pi.review.open
    }

    pub(super) fn review_failed(&mut self, reason: String) {
        self.pi.review = Inbox::default();
        self.message = reason;
    }

    pub(super) fn receive_reviews(
        &mut self,
        session: String,
        repository: Option<PathBuf>,
        mut threads: Vec<PiReview>,
    ) {
        if self.pi.session_id.as_ref() != Some(&session) {
            return;
        }
        let Some(root) = repository.filter(|r| r.is_absolute()) else {
            self.review_failed("No local Git checkout for this Pi conversation".into());
            return;
        };
        let total = threads.len();
        threads.retain(|t| {
            t.local
                && t.root == root
                && !t.id.is_empty()
                && !t.id.chars().any(char::is_control)
                && !t.path.as_os_str().is_empty()
                && t.path
                    .components()
                    .all(|c| matches!(c, Component::Normal(_)))
                && !t.path.to_string_lossy().chars().any(char::is_control)
                && matches!(t.side.as_str(), "old" | "new")
                && t.line > 0
                && t.end_line >= t.line
        });
        let skipped = total - threads.len();
        for t in &mut threads {
            t.body = clean(&t.body);
        }
        let open = |t: &PiReview| !t.resolved && !t.draft;
        let count = threads.iter().filter(|t| open(t)).count();
        let previous = self.pi.review.open.replace(count);
        // Keep the latest version for :pithread and actions, including resolved
        // threads still present in an older Quickfix list.
        if let Some(pin) = self
            .pi
            .review
            .pending
            .take()
            .filter(|pin| pin.still_here(self))
        {
            // Preserve Roam's chronological order within each group.
            threads.sort_by_key(|t| !open(t));
            let rows = if pin.all {
                &threads[..]
            } else {
                &threads[..count]
            };
            self.pin_pi_reviews(self.pi.generation, &session, rows);
            if skipped > 0 {
                self.message.push_str(&format!(
                    " · {skipped} outside this checkout or unavailable"
                ));
            }
        } else if previous != Some(count) && self.message.is_empty() {
            self.message = format!("Roam review: {count} open · :pireview to refresh Quickfix");
        }
        self.pi.review.threads = threads;
    }

    pub(super) fn pi_review(&mut self, command: ReviewCommand) -> Option<Effect> {
        if !matches!(self.pi.state, State::Idle | State::Running) || self.pi.session_id.is_none() {
            self.message = "Attach a Pi Roam session first".into();
            return None;
        }
        if let ReviewCommand::Open { all } = command {
            self.pi.review.pending = Some(Pin {
                all,
                tab: self.active_tab_id(),
                pane: self.active_pane(),
                document: self.active_document_id(),
                list: self.panes.tabs.layout.quickfix.generation,
                quickfix: self.quickfix_focused(),
            });
            return Some(Effect::Pi(PiRequest::Control(PiControl::Review)));
        }
        let row = self.quickfix_buffer().map(|b| b.cursor_line());
        let Some((generation, session, comment)) = self.pi_review_at(row) else {
            self.message = "Select or visit a Quickfix review entry with :pireview".into();
            return None;
        };
        let Some(thread) = self.pi.review.threads.iter().find(|t| {
            t.id == comment
                && generation == self.pi.generation
                && Some(&session) == self.pi.session_id.as_ref()
        }) else {
            self.message = "Review changed or unavailable; refresh with :pireview".into();
            return None;
        };
        if row.is_none() && self.document.path() != Some(thread.root.join(&thread.path).as_path()) {
            self.message = "Select the review row in Quickfix or visit its file first".into();
            return None;
        }
        let action = match command {
            ReviewCommand::Open { .. } => unreachable!(),
            ReviewCommand::Thread => {
                let state = if thread.draft {
                    "draft"
                } else if thread.resolved {
                    "resolved"
                } else {
                    "open"
                };
                let mut rows = vec![
                    format!(
                        "{}:{}–{} · {} side · {state}",
                        thread.path.display(),
                        thread.line,
                        thread.end_line,
                        thread.side
                    ),
                    String::new(),
                ];
                rows.extend(thread.body.lines().map(String::from));
                rows.push(String::new());
                rows.push("Original quote:".into());
                rows.extend(clean(&thread.quote).lines().map(|s| format!("> {s}")));
                self.show_review_report(rows);
                return None;
            }
            ReviewCommand::Ask => {
                if thread.draft || self.has_pi_draft() || self.pi.delivery.has_in_flight() {
                    self.message =
                        "Use a published thread and an empty agent draft; nothing changed".into();
                    return None;
                }
                // Only reference the thread. Never transfer local edits, review
                // drafts or the contents of another conversation implicitly.
                let question = format!(
                    "Please check Roam review thread {comment} ({}:{}–{}, {} side). ",
                    thread.path.display(),
                    thread.line,
                    thread.end_line,
                    thread.side
                );
                if question.len() > super::pi::MAX_DRAFT_BYTES {
                    self.message = "Thread reference too long for a Pi draft".into();
                } else if self.focus_pi_draft() {
                    self.replace_pi_draft(RegisterValue::new(
                        &question,
                        RegisterKind::Characterwise,
                    ));
                    self.message = format!(
                        "Draft for {} · edit before sending",
                        self.pi_agent_name().unwrap_or("main")
                    );
                }
                return None;
            }
            ReviewCommand::Reply(body) if !body.trim().is_empty() && !thread.draft => {
                PiControl::ReviewReply { comment, body }
            }
            ReviewCommand::Reply(_) => {
                self.message = "Use :pireply TEXT on a published thread".into();
                return None;
            }
            ReviewCommand::Resolve(resolved) if !thread.draft && thread.resolved != resolved => {
                PiControl::ReviewResolve { comment, resolved }
            }
            ReviewCommand::Resolve(_) => {
                self.message = "Draft or already in requested state; check :pithread".into();
                return None;
            }
        };
        Some(Effect::Pi(PiRequest::Control(action)))
    }
}
