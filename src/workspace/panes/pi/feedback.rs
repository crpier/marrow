use crate::workspace::{PiNoticeLevel, Workspace};
use std::collections::BTreeMap;

const MAX_STATUS_ENTRIES: usize = 32;

#[derive(Default)]
pub(super) struct Feedback {
    statuses: BTreeMap<String, String>,
    pub(super) retry: Option<String>,
    notice: Option<(PiNoticeLevel, String)>,
    compaction_toast: Option<String>,
}

impl Feedback {
    pub(super) fn set_status(&mut self, key: String, text: Option<String>) {
        if let Some(text) = text {
            if self.statuses.len() < MAX_STATUS_ENTRIES || self.statuses.contains_key(&key) {
                self.statuses.insert(key, text);
            }
        } else {
            self.statuses.remove(&key);
        }
    }
}

impl Workspace {
    pub(super) fn pi_feedback(&mut self, level: PiNoticeLevel, message: String) {
        self.record_pi_feedback(level, &message);
        self.pi.feedback.notice = Some((level, message));
    }

    pub(super) fn pi_compaction_feedback(&mut self, level: PiNoticeLevel, message: String) {
        if self.is_pi_tab() {
            self.pi.feedback.compaction_toast = Some(message.clone());
        }
        self.pi_feedback(level, message);
    }

    pub(crate) fn take_pi_compaction_toast(&mut self) -> Option<String> {
        let toast = self.pi.feedback.compaction_toast.take();
        toast.filter(|_| self.is_pi_tab())
    }

    pub(super) fn record_pi_feedback(&mut self, level: PiNoticeLevel, message: &str) {
        let prefix = match level {
            PiNoticeLevel::Info => "Pi",
            PiNoticeLevel::Warning => "Pi warning",
            PiNoticeLevel::Error => "Pi error",
        };
        self.usage
            .remember_feedback(&format!("{prefix}: {message}"));
    }

    pub(in crate::workspace) fn dismiss_pi_notice(&mut self) {
        if self.is_pi_tab() {
            self.pi.feedback.notice = None;
        }
    }

    pub(crate) fn pi_status_entries(&self) -> impl Iterator<Item = (PiNoticeLevel, &str)> {
        let feedback = &self.pi.feedback;
        self.is_pi_tab()
            .then_some(())
            .into_iter()
            .flat_map(move |()| {
                feedback
                    .retry
                    .iter()
                    .map(|text| (PiNoticeLevel::Warning, text.as_str()))
                    .chain(
                        feedback
                            .notice
                            .iter()
                            .map(|(level, text)| (*level, text.as_str())),
                    )
                    .chain(
                        feedback
                            .statuses
                            .values()
                            .map(|text| (PiNoticeLevel::Info, text.as_str())),
                    )
            })
    }
}
