//! Review pins keep their Roam identity and immutable source anchor together.
use super::{
    Destination, Document, FileLocation, MAX_ENTRIES, Picker, Position, Target, Workspace,
};
use crate::workspace::pi::PiReview;
use std::sync::Arc;

pub(super) struct Review {
    generation: u64,
    session: Arc<str>,
    id: String,
    old: bool,
    end_line: usize,
    quote: String,
}

impl Workspace {
    pub(in crate::workspace) fn pin_pi_reviews(
        &mut self,
        generation: u64,
        session: &str,
        threads: &[PiReview],
    ) {
        let Some(first) = threads.first() else {
            self.message = "No matching Pi reviews in this checkout".into();
            return;
        };
        if threads.len() > MAX_ENTRIES {
            self.message = format!("Quickfix is limited to {MAX_ENTRIES} results");
            return;
        }
        let Ok(root) = first.root.canonicalize() else {
            self.message = "Pi review checkout is unavailable".into();
            return;
        };
        let session: Arc<str> = session.into();
        let mut entries = Vec::with_capacity(threads.len());
        for thread in threads {
            if !thread.local
                || thread.root != first.root
                || thread.line == 0
                || thread.path.is_absolute()
            {
                self.message = "Invalid Pi review location".into();
                return;
            }
            let mut text = String::new();
            if thread.resolved {
                text.push_str("[resolved] ");
            }
            if thread.draft {
                text.push_str("[draft] ");
            }
            if thread.side != "new" {
                text.push_str("[old] ");
            }
            text.push_str(&thread.body.replace(['\n', '\r'], " "));
            let location = FileLocation {
                path: root.join(&thread.path),
                at: (thread.line - 1, 0),
                text,
                code: false,
                source: None,
                review: Some(Arc::new(Review {
                    generation,
                    session: session.clone(),
                    id: thread.id.clone(),
                    old: thread.side != "new",
                    end_line: thread.end_line,
                    quote: thread.quote.clone(),
                })),
            };
            let label = format!("{}:{}", thread.path.display(), thread.line);
            entries.push((label, Destination::File(Arc::new(location))));
        }
        self.message = if entries.len() == 1 {
            "Pinned 1 Pi review thread".into()
        } else {
            format!("Pinned {} Pi review threads", entries.len())
        };
        self.pin_locations(entries);
    }

    pub(in crate::workspace) fn pi_review_at(
        &self,
        row: Option<usize>,
    ) -> Option<(u64, String, String)> {
        let list = &self.panes.tabs.layout.quickfix;
        let index = match (row, &list.position) {
            (Some(index), _) => index,
            (None, Position::Visited(index)) => *index,
            _ => return None,
        };
        let (_, Destination::File(location)) = list.entries.get(index)? else {
            return None;
        };
        let review = location.review.as_ref()?;
        Some((
            review.generation,
            review.session.to_string(),
            review.id.clone(),
        ))
    }
}

impl Picker {
    pub(in crate::workspace::picker) fn is_review_list(&self) -> bool {
        // Review pins always replace the whole list, never append to it.
        let first = self.candidates.as_deref().and_then(|rows| rows.first());
        matches!(first.map(|row| &row.target), Some(Target::Pinned(location)) if location.review.is_some())
    }
}

impl Review {
    pub(super) fn check_target(&self, location: &FileLocation) -> Result<(), &'static str> {
        if self.old {
            return Err("Old-side Pi review; inspect the original diff in Roam");
        }
        if self.quote.trim().is_empty() {
            return Err("Pi review has no source quote");
        }
        // The checkout root was canonicalized when pinned. Reject even an
        // internal symlink rather than following a changed review path.
        if location.path.canonicalize().ok().as_ref() != Some(&location.path)
            || !location.path.is_file()
        {
            return Err("Pi review path is missing or crosses a symlink");
        }
        Ok(())
    }

    pub(super) fn validate(
        &self,
        location: &FileLocation,
        doc: &Document,
    ) -> Result<usize, &'static str> {
        self.check_target(location)?;
        if doc.path() != Some(location.path.as_path()) {
            return Err("Pi review file changed while opening");
        }
        // The open worker may resolve to an existing, unsaved buffer. Verify
        // that exact document at landing, not a separate read from disk.
        let start = location.at.0;
        let changed = "Pi review source moved or changed";
        if self.end_line <= start || self.end_line > doc.snapshot().line_len() {
            return Err(changed);
        }
        // Uniqueness needs the entire document. Bound work on the input thread
        // and refuse oversized sources rather than sampling for duplicates.
        if doc.len() > 4 * 1024 * 1024 {
            return Err("Pi review source exceeds 4 MiB; cannot verify uniqueness");
        }
        let range = doc.line_start(start)..doc.line_end(self.end_line - 1);
        if doc.slice(range).replace("\r\n", "\n") != self.quote {
            return Err(changed);
        }
        // Delimit full lines and include overlapping occurrences, e.g. two
        // identical consecutive lines within a run of three.
        let mut text = format!("\n{}", doc.snapshot());
        if text.contains('\r') {
            text = text.replace("\r\n", "\n");
        }
        if !text.ends_with('\n') {
            text.push('\n');
        }
        let quote = format!("\n{}\n", self.quote);
        let first = text.find(&quote).ok_or(changed)?;
        if text.rfind(&quote) != Some(first) {
            return Err("Ambiguous Pi review source; multiple matching quotes");
        }
        Ok(start)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{editing::Input, workspace::Effect};
    use std::{fs, path::Path};

    fn thread(root: &Path, id: &str) -> PiReview {
        PiReview {
            id: id.into(),
            root: root.into(),
            path: "source.txt".into(),
            side: "new".into(),
            line: 2,
            end_line: 3,
            quote: "  first\nlast".into(),
            body: "Reviewer: check this\nYou: noted".into(),
            resolved: false,
            draft: false,
            local: true,
        }
    }

    fn workspace() -> Workspace {
        let mut w = Workspace::new(Document::from_text("original"));
        w.layout_panes(112, 30);
        w
    }

    fn visit(w: &mut Workspace, key: Input) {
        let Some(Effect::Open(open)) = w.handle(key) else {
            panic!("expected a Quickfix open: {}", w.message);
        };
        w.finish_open(open.read(None));
    }

    #[test]
    fn identity_tracks_visited_entry_through_deletion_and_history() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        fs::write(root.join("source.txt"), "intro\r\n  first\r\nlast\r\n").unwrap();
        let mut w = workspace();
        let mut old = thread(root, "a");
        old.side = "old".into();
        old.resolved = true;
        old.draft = true;
        w.pin_pi_reviews(1, "session", &[old, thread(root, "b")]);
        assert!(w.quickfix_focused());
        assert!(
            w.quickfix_buffer()
                .unwrap()
                .document
                .line(0)
                .contains("[resolved] [draft] [old] Reviewer: check this You: noted")
        );
        assert_eq!(w.pi_review_at(None), None);
        let identity = Some((1, "session".into(), "b".into()));
        assert_eq!(w.pi_review_at(Some(1)), identity);
        assert!(w.handle(Input::Enter).is_none());
        assert!(w.message.contains("Old-side"));
        w.handle(Input::Char('j'));
        visit(&mut w, Input::Enter);
        assert_eq!(w.cursor_line(), 1);
        assert_eq!(w.pi_review_at(None), identity);
        w.remove_quickfix_entry(0);
        assert_eq!(w.pi_review_at(Some(0)), identity);
        assert_eq!(w.pi_review_at(None), identity);
        w.pin_pi_reviews(2, "other", &[thread(root, "c")]);
        assert_eq!(w.pi_review_at(None), None);
        w.cycle_quickfix(false);
        assert_eq!(w.pi_review_at(None), identity);
        for _ in 0..2 {
            w.handle(Input::Char('d'));
        }
        assert_eq!(w.pi_review_at(None), None);
        assert_eq!(w.pi_review_at(Some(0)), None);
    }

    #[test]
    fn review_split_checks_unsaved_text_and_never_opens_a_marked_batch() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("source.txt");
        fs::write(&path, "intro\n  first\nlast\n").unwrap();
        let mut w = Workspace::open(&path).unwrap();
        w.layout_panes(112, 30);
        for c in "jjx".chars() {
            w.handle(Input::Char(c));
        }
        assert!(w.document.is_dirty());
        w.pin_pi_reviews(1, "session", &[thread(dir.path(), "a")]);
        w.handle(Input::Char('Q'));
        w.start_quickfix_picker();
        assert!(w.next_picker_preview().is_none());
        assert!(w.handle(Input::Tab).is_none());
        let picker = w.picker.as_mut().unwrap();
        assert!(picker.marked.is_empty());
        assert!(picker.marked.toggle(&picker.matches, 0));
        assert!(w.handle(Input::Enter).is_none());
        w.picker.as_mut().unwrap().marked.clear();
        visit(&mut w, Input::Control('v'));
        assert!(w.message.contains("moved or changed"), "{}", w.message);
        assert_eq!(w.pane_count(), 1);
        assert!(w.picker().is_some());
        assert!(w.pi_review_at(None).is_none());
    }

    #[test]
    fn reviews_reject_missing_moved_ambiguous_and_redirected_anchors() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let path = root.join("source.txt");
        let mut w = workspace();
        let mut empty = thread(root, "empty");
        empty.quote.clear();
        w.pin_pi_reviews(1, "session", &[empty]);
        assert!(w.handle(Input::Enter).is_none());
        assert!(w.message.contains("no source quote"));
        w.pin_pi_reviews(1, "session", &[thread(root, "a")]);
        for (contents, expected) in [
            ("intro\nextra\n  first\nlast", "moved or changed"),
            ("intro\n  first\nlast!", "moved or changed"),
            ("intro\n  first\nlast\n  first\nlast", "Ambiguous"),
        ] {
            fs::write(&path, contents).unwrap();
            visit(&mut w, Input::Enter);
            assert!(w.message.contains(expected), "{}", w.message);
            assert!(w.quickfix_focused());
            assert_eq!(w.pi_review_at(None), None);
        }
        let mut repeated = thread(root, "overlap");
        repeated.quote = "same\nsame".into();
        w.pin_pi_reviews(1, "session", &[repeated]);
        fs::write(&path, "intro\nsame\nsame\nsame").unwrap();
        visit(&mut w, Input::Enter);
        assert!(w.message.contains("Ambiguous"));

        w.pin_pi_reviews(1, "session", &[thread(root, "a")]);
        fs::write(&path, "intro\n  first\nlast").unwrap();
        let Some(Effect::Open(open)) = w.handle(Input::Enter) else {
            panic!("expected open");
        };
        let ready = open.read(None);
        fs::remove_file(&path).unwrap();
        let outside = tempfile::NamedTempFile::new().unwrap();
        std::os::unix::fs::symlink(outside.path(), &path).unwrap();
        w.finish_open(ready);
        assert!(w.message.contains("symlink"));
        assert!(w.handle(Input::Enter).is_none());
        assert!(w.quickfix_focused());
        assert_eq!(w.pi_review_at(None), None);
    }
}
