//! Live buffer positions, shared by every view but not serialized with undo history.
use super::{Document, Splice};
use std::ops::Range;

#[derive(Default)]
pub(super) struct SpecialMarks {
    // Half-open byte extent in the current text, including grouped edits.
    change: Option<Range<usize>>,
    // Inclusive endpoints when a yank or Insert exit supersedes the change extent.
    operation: Option<(usize, usize)>,
    insert_exit: Option<usize>,
    visual: Option<(usize, usize)>,
}

impl SpecialMarks {
    pub(super) fn splice(&mut self, edit: Splice, continuing: bool) {
        let Splice {
            start,
            removed,
            inserted,
        } = edit;
        let translate = |at: usize| {
            if at < start {
                at
            } else if at < start + removed {
                start
            } else {
                at - removed + inserted
            }
        };
        self.insert_exit = self.insert_exit.map(translate);
        self.visual = self.visual.map(|(a, b)| (translate(a), translate(b)));
        self.operation = None;
        let mut extent = start..start + inserted;
        if continuing && let Some(previous) = &self.change {
            extent.start = start.min(previous.start);
            extent.end = extent.end.max(translate(previous.end));
        }
        self.change = Some(extent);
    }
}

impl Document {
    pub(crate) fn special_mark(&self, key: char) -> Option<usize> {
        let marks = &self.special_marks;
        let position = match key {
            '.' => marks.change.as_ref()?.start,
            '^' => marks.insert_exit?,
            '<' => marks.visual?.0,
            '>' => marks.visual?.1,
            '[' | ']' => {
                if let Some((start, end)) = marks.operation {
                    if key == '[' { start } else { end }
                } else {
                    let change = marks.change.as_ref()?;
                    if key == '[' || change.is_empty() {
                        change.start
                    } else {
                        self.previous_grapheme(change.end)
                    }
                }
            }
            _ => return None,
        };
        // A splice can join graphemes on either side of an otherwise valid boundary.
        Some(if self.text.is_grapheme_boundary(position) {
            position
        } else {
            self.previous_grapheme(position)
        })
    }

    pub(crate) fn mark_visual(&mut self, start: usize, end: usize) {
        self.special_marks.visual = Some((start, end));
    }

    pub(crate) fn mark_yanked(&mut self, start: usize, end: usize) {
        self.special_marks.operation = Some((start, end));
    }

    pub(crate) fn mark_open_line(&mut self, start: usize) {
        if let Some(range) = &mut self.special_marks.change {
            range.start = start;
        }
    }

    pub(crate) fn mark_insert_exit(&mut self, cursor: usize) {
        self.special_marks.insert_exit = Some(cursor);
        // Insert ends at the insertion point, before Normal mode backs up a glyph.
        let start = self
            .group_node
            .and(self.special_marks.change.as_ref())
            .map_or(cursor, |range| range.start);
        self.special_marks.operation = Some((start, cursor));
    }
}
