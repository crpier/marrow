//! Transcript rows and editor-facing anchors. Native records stay in the parent module.
use std::{
    collections::{HashMap, HashSet},
    io,
};

use super::super::tools::{Display, Outcome, Tool};
use super::{
    COMPACTION, Call, Compaction, ERROR, Entry, Message, SUMMARY, Section, THINKING, Transcript,
};
use crate::document::{
    Document,
    rendered_markdown::{
        PI_ASSISTANT_HEADING, PI_USER_HEADING, PiBlock, PiEntryKind, PiFragment, PiSection, PiTone,
        render_pi_transcript,
    },
};

impl Transcript {
    pub(in crate::workspace) fn render(&self, busy: bool) -> io::Result<Document> {
        let prefix = [
            Some("# Pi"),
            self.older_omitted
                .then_some("*Older messages omitted. Open older history in Pi Roam.*"),
        ];
        let mut rows: Vec<_> = prefix.into_iter().flatten().map(markdown).collect();
        let history: Vec<_> = self.history.iter().collect();
        for turn in history.chunk_by(|_, next| !next.user()) {
            self.turn_rows(&mut rows, turn);
        }
        let status = busy.then_some("*Pi is working…*");
        rows.extend(status.map(markdown));
        render_pi_transcript(rows, self.tool_layout).or_else(|_| {
            // A malformed/over-wide Markdown block must not stall later messages.
            let notice = "*Some transcript content omitted: Markdown exceeded Den’s rendering limits. Full history stays in Pi Roam.*";
            let prefix = ["# Pi", notice];
            let mut rows: Vec<_> = prefix.into_iter().map(markdown).collect();
            if let Some(section) = self.history.back() {
                self.section_rows(&mut rows, section, None);
            }
            rows.extend(status.map(markdown));
            render_pi_transcript(rows, self.tool_layout).or_else(|_| {
                render_pi_transcript(prefix.into_iter().chain(status).map(markdown), self.tool_layout)
            })
        })
    }

    fn turn_rows<'a>(&'a self, rows: &mut Vec<PiSection<'a>>, turn: &[&'a Section]) {
        let turn_key = turn[0].key + SUMMARY;
        let open = self.display != Display::Summary || self.overrides.contains(&turn_key);
        let hide_empty_headings = !open
            && turn.iter().any(|section| {
                !section.calls().is_empty() || matches!(section.entry, Entry::Result { .. })
            });
        let mut hidden_messages = Vec::new();
        let mut cursor = ToolRows {
            summary_at: None,
            counts: ToolCounts::default(),
            open,
            turn_key,
            transcript: self,
        };
        // Match results only to the preceding assistant round: a later round
        // can reuse a tool ID. A clipped snapshot can start with results alone.
        for round in turn.chunk_by(|_, next| matches!(next.entry, Entry::Result { .. })) {
            let results: HashMap<_, _> = round
                .iter()
                .filter_map(|section| match &section.entry {
                    Entry::Result { tool, outcome } if !tool.id.is_empty() => {
                        Some((tool.id.as_str(), outcome))
                    }
                    _ => None,
                })
                .collect();
            let mut calls = HashSet::new();
            for &section in round {
                self.section_rows(
                    rows,
                    section,
                    hide_empty_headings.then_some(&mut hidden_messages),
                );
                for Call { key, tool } in section.calls() {
                    if !tool.id.is_empty() {
                        calls.insert(tool.id.as_str());
                    }
                    cursor.call(rows, tool, *key, results.get(tool.id.as_str()).copied());
                }
                if let Entry::Result { tool, outcome } = &section.entry
                    && !calls.contains(tool.id.as_str())
                {
                    cursor.call(rows, tool, section.key, Some(outcome));
                }
            }
        }
        if self.display == Display::Summary
            && let Some(at) = cursor.summary_at
        {
            let mut summary = cursor.counts.row(turn_key, open);
            summary.hidden_messages = hidden_messages;
            rows.insert(at, summary);
        }
    }

    fn section_rows<'a>(
        &self,
        rows: &mut Vec<PiSection<'a>>,
        section: &'a Section,
        hidden_messages: Option<&mut Vec<u64>>,
    ) {
        let key = section.key;
        match &section.entry {
            Entry::Message(message) => {
                let empty_reply = || {
                    !message.user
                        && !message.truncated
                        && message.blocks.values().all(|block| {
                            if block.thinking {
                                block.text.is_empty()
                            } else {
                                block.text.trim().is_empty()
                            }
                        })
                };
                if let Some(hidden) = hidden_messages.filter(|_| empty_reply()) {
                    hidden.push(key);
                } else {
                    self.message_rows(rows, section, message);
                }
                if let Some(error) = message.error.as_deref() {
                    rows.push(error_row(key + ERROR, "Pi error", error));
                }
            }
            Entry::Compaction(compaction) => rows.push(compaction.row(
                key + COMPACTION,
                self.compactions_expanded.contains(&(key + COMPACTION)),
            )),
            Entry::Result { .. } => {}
        }
    }

    fn message_rows<'a>(
        &self,
        rows: &mut Vec<PiSection<'a>>,
        section: &'a Section,
        message: &'a Message,
    ) {
        let key = section.key;
        let (heading, kind) = if message.user {
            (PI_USER_HEADING, PiEntryKind::User)
        } else {
            (PI_ASSISTANT_HEADING, PiEntryKind::Assistant)
        };
        let mut row = markdown(heading);
        row.block = Some(PiBlock::Message(key));
        row.entries.push((key, kind));
        if message.truncated {
            row.line("Message truncated in Den.", PiTone::Muted);
        }
        for (&index, block) in &message.blocks {
            if block.text.is_empty() {
                continue;
            }
            if block.thinking {
                let think = key + THINKING + index as u64;
                let open = self.thinking_expanded ^ self.thinking_overrides.contains(&think);
                if !row.fragments.is_empty() {
                    rows.push(row);
                }
                row = PiSection {
                    block: Some(PiBlock::Thinking(think)),
                    ..PiSection::default()
                };
                row.line(
                    if open {
                        "▾ Pi thinking"
                    } else {
                        "▸ Pi thinking"
                    },
                    PiTone::Thinking,
                );
                if open {
                    row.fragments.push(PiFragment::Markdown(&block.text));
                }
                rows.push(row);
                row = PiSection::default();
            } else {
                if row.block.is_none() {
                    row.block = Some(PiBlock::Body(key, index));
                }
                row.message_body(key, &block.text);
            }
        }
        if !row.fragments.is_empty() {
            rows.push(row);
        }
    }
}

struct ToolRows<'a> {
    transcript: &'a Transcript,
    counts: ToolCounts,
    summary_at: Option<usize>,
    open: bool,
    turn_key: u64,
}

impl ToolRows<'_> {
    fn call<'a>(
        &mut self,
        rows: &mut Vec<PiSection<'a>>,
        tool: &'a Tool,
        key: u64,
        outcome: Option<&'a Outcome>,
    ) {
        let running = outcome.is_some_and(|result| result.partial);
        self.summary_at.get_or_insert(rows.len());
        match tool.name.as_str() {
            "bash" => self.counts.commands += 1,
            "read" => self.counts.reads += 1,
            _ => self.counts.other += 1,
        }
        self.counts.failed += usize::from(outcome.is_some_and(|outcome| outcome.error));
        self.counts.running += usize::from(running);
        if self.open {
            let open = (self.transcript.display == Display::Expanded)
                ^ self.transcript.overrides.contains(&key);
            let row = tool.row(key, self.turn_key, outcome, open);
            rows.push(row);
        }
    }
}

#[derive(Default)]
struct ToolCounts {
    commands: usize,
    reads: usize,
    other: usize,
    failed: usize,
    running: usize,
}

impl ToolCounts {
    fn row(self, key: u64, open: bool) -> PiSection<'static> {
        use PiTone::*;
        let mut row = PiSection {
            block: Some(PiBlock::Summary(key)),
            ..PiSection::default()
        };
        if !open {
            row.entries.push((key, PiEntryKind::Tool));
            if self.failed > 0 {
                row.entries.push((key, PiEntryKind::Error));
            }
        }
        let mut title = vec![(if open { "▾ Tools" } else { "▸ Tools" }.into(), Tool)];
        for (count, single, plural, tone) in [
            (self.commands, "command", "commands", Muted),
            (self.reads, "read", "reads", Muted),
            (self.other, "other action", "other actions", Muted),
            (self.failed, "failure", "failures", Trouble),
            (self.running, "running", "running", Live),
        ] {
            if count > 0 {
                title.push((" · ".into(), Muted));
                title.push((
                    format!("{count} {}", if count == 1 { single } else { plural }).into(),
                    tone,
                ));
            }
        }
        row.fragments.push(PiFragment::Line(title));
        row
    }
}

impl Compaction {
    fn row(&self, key: u64, open: bool) -> PiSection<'_> {
        use PiTone::*;
        let mut row = PiSection {
            block: Some(PiBlock::Compaction(key)),
            entries: vec![(key, PiEntryKind::Compaction)],
            ..PiSection::default()
        };
        let mut title = vec![(
            if open {
                "▾ Compaction"
            } else {
                "▸ Compaction"
            }
            .into(),
            Compaction,
        )];
        if let Some(before) = self.before {
            title.push((format!(" · {before} tokens before").into(), Muted));
        }
        if let Some(after) = self.after {
            title.push((format!(" · ≈{after} after").into(), Muted));
        }
        row.fragments.push(PiFragment::Line(title));
        if open {
            if self.summary.is_empty() {
                row.line("No summary text reported.", Muted);
            }
            if self.truncated {
                row.line("Summary clipped by Den.", Muted);
            }
            row.fragments.push(PiFragment::Markdown(&self.summary));
        }
        row
    }
}

fn markdown(text: &str) -> PiSection<'_> {
    PiSection {
        fragments: vec![PiFragment::Markdown(text)],
        ..PiSection::default()
    }
}

fn error_row<'a>(key: u64, label: &'static str, text: &'a str) -> PiSection<'a> {
    let mut row = PiSection {
        block: Some(PiBlock::Error(key)),
        entries: vec![(key, PiEntryKind::Error)],
        ..PiSection::default()
    };
    row.line(label, PiTone::Trouble);
    if !text.is_empty() {
        row.fragments
            .push(PiFragment::Literal(text.into(), None, PiTone::Plain));
    }
    row
}
