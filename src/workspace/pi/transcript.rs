//! A bounded projection of Pi Roam message snapshots, not a second history store.
use std::{
    collections::{BTreeMap, HashMap, HashSet, VecDeque},
    io,
};

use serde_json::Value;

use super::tools::{Display, Outcome, Tool};
mod projection;

const MAX_HISTORY: usize = 400 * 1024;
const MAX_MESSAGE: usize = 64 * 1024;
const MAX_ERROR: usize = 4096;
pub(in crate::workspace) const MAX_BLOCKS: usize = 256;
const MAX_TOOLS: usize = 16;
// Keys reserve distinct slots for calls, message metadata, and native thinking blocks.
const STRIDE: u64 = 1024;
const COMPACTION: u64 = MAX_BLOCKS as u64 + 1;
const ERROR: u64 = COMPACTION + 1;
const THINKING: u64 = ERROR + 1;
const SUMMARY: u64 = THINKING + MAX_BLOCKS as u64;

#[derive(Default)]
pub(in crate::workspace) struct Transcript {
    history: VecDeque<Section>,
    older_omitted: bool,
    sequence: u64,
    tool_layout: u64,
    display: Display,
    overrides: HashSet<u64>,
    thinking_expanded: bool,
    thinking_overrides: HashSet<u64>,
    compactions_expanded: HashSet<u64>,
}

struct Section {
    key: u64,
    timestamp: Option<u64>,
    entry: Entry,
}

enum Entry {
    Message(Message),
    Result { tool: Tool, outcome: Outcome },
    Compaction(Compaction),
}

#[derive(Default)]
struct Message {
    user: bool,
    blocks: BTreeMap<usize, Block>,
    block_bytes: usize,
    truncated: bool,
    error: Option<String>,
    calls: Vec<Call>,
}

struct Call {
    key: u64,
    tool: Tool,
}

struct Block {
    thinking: bool,
    text: String,
}

struct Compaction {
    summary: String,
    truncated: bool,
    before: Option<u64>,
    after: Option<u64>,
}

impl Section {
    fn len(&self) -> usize {
        64 + match &self.entry {
            Entry::Message(message) => {
                message.block_bytes
                    + message.blocks.len() * 48
                    + message.error.as_ref().map_or(0, String::len)
                    + message
                        .calls
                        .iter()
                        .map(|call| call.tool.len())
                        .sum::<usize>()
            }
            Entry::Result { tool, outcome, .. } => tool.len() + outcome.len(),
            Entry::Compaction(compaction) => compaction.summary.len(),
        }
    }

    fn user(&self) -> bool {
        matches!(&self.entry, Entry::Message(message) if message.user)
    }

    fn calls(&self) -> &[Call] {
        match &self.entry {
            Entry::Message(message) => &message.calls,
            _ => &[],
        }
    }

    fn origin(&self) -> Option<Origin<'_>> {
        match &self.entry {
            Entry::Message(message) => Some(Origin::Message(message.user, self.timestamp?)),
            Entry::Result { tool, .. } if !tool.id.is_empty() => Some(Origin::Tool(&tool.id)),
            Entry::Compaction(compaction) => {
                Some(Origin::Compaction(&compaction.summary, compaction.before))
            }
            _ => None,
        }
    }
}

#[derive(PartialEq, Eq, Hash)]
enum Origin<'a> {
    Message(bool, u64),
    Tool(&'a str),
    Compaction(&'a str, Option<u64>),
}

impl Transcript {
    pub(in crate::workspace) fn load(&mut self, messages: &Value) -> io::Result<()> {
        let messages = messages
            .as_array()
            .ok_or_else(|| io::Error::other("Pi Roam returned no message list"))?;
        let old = std::mem::take(&mut self.history);
        let mut origins = HashMap::new();
        for section in &old {
            if let Some(origin) = section.origin() {
                // A timestamp or tool ID can repeat. Never reuse an ambiguous anchor.
                origins
                    .entry(origin)
                    .and_modify(|previous| *previous = None)
                    .or_insert(Some(section));
            }
        }
        let mut used = HashSet::new();
        let mut remaining = MAX_HISTORY;
        self.older_omitted = false;
        for mut section in messages.iter().rev().filter_map(section) {
            let Some(left) = remaining.checked_sub(section.len()) else {
                self.older_omitted = true;
                break;
            };
            remaining = left;
            let previous = section
                .origin()
                .and_then(|origin| origins.get(&origin).copied().flatten())
                .filter(|previous| used.insert(previous.key));
            section.key = previous.map_or_else(
                || {
                    self.sequence += STRIDE;
                    self.sequence
                },
                |section| section.key,
            );
            if let Entry::Message(message) = &mut section.entry {
                for (index, call) in message.calls.iter_mut().enumerate() {
                    call.key = previous
                        .and_then(|section| {
                            section
                                .calls()
                                .iter()
                                .find(|old| !call.tool.id.is_empty() && old.tool.id == call.tool.id)
                        })
                        .map_or(section.key + index as u64 + 1, |old| old.key);
                }
            }
            self.history.push_front(section);
        }
        // A streamed snapshot is not a user fold. Preserve tail following.
        self.retain_folds();
        Ok(())
    }

    fn retain_folds(&mut self) {
        if self.overrides.is_empty()
            && self.thinking_overrides.is_empty()
            && self.compactions_expanded.is_empty()
        {
            return;
        }
        let mut keys = HashSet::new();
        for section in &self.history {
            keys.insert(section.key);
            keys.extend(section.calls().iter().map(|call| call.key));
        }
        self.overrides.retain(|key| {
            keys.contains(key)
                || keys.contains(&(key / STRIDE * STRIDE))
                || key
                    .checked_sub(SUMMARY)
                    .is_some_and(|base| keys.contains(&base))
        });
        self.thinking_overrides
            .retain(|key| keys.contains(&(key / STRIDE * STRIDE)));
        self.compactions_expanded
            .retain(|key| keys.contains(&(key - COMPACTION)));
    }

    pub(in crate::workspace) fn change_tools(&mut self, key: Option<u64>) {
        if let Some(key) = key {
            let slot = key % STRIDE;
            let base = key - slot;
            if slot == COMPACTION
                && self.history.iter().any(|section| {
                    section.key == base && matches!(section.entry, Entry::Compaction(_))
                })
            {
                toggle(&mut self.compactions_expanded, key);
            } else if (THINKING..THINKING + MAX_BLOCKS as u64).contains(&slot)
                && self.history.iter().any(|section| section.key == base)
            {
                toggle(&mut self.thinking_overrides, key);
            } else if self.history.iter().any(|section| {
                section.key == key
                    || section.key + SUMMARY == key
                    || section.calls().iter().any(|call| call.key == key)
            }) {
                toggle(&mut self.overrides, key);
            }
        } else {
            self.display.cycle();
            self.overrides.clear();
        }
        self.layout_changed();
    }

    pub(in crate::workspace) fn toggle_thinking(&mut self) {
        self.thinking_expanded = !self.thinking_expanded;
        self.thinking_overrides.clear();
        self.layout_changed();
    }

    pub(in crate::workspace) fn tool_display_feedback(&self) -> &'static str {
        match self.display {
            Display::Collapsed => "Tools: collapsed",
            Display::Summary => "Tools: summary",
            Display::Expanded => "Tools: expanded",
        }
    }

    pub(in crate::workspace) fn thinking_display_feedback(&self) -> &'static str {
        if self.thinking_expanded {
            "Thinking text: shown"
        } else {
            "Thinking text: collapsed"
        }
    }

    fn layout_changed(&mut self) {
        self.tool_layout = self.tool_layout.wrapping_add(1);
    }
}

impl Message {
    fn write(&mut self, index: usize, thinking: bool, content: &str) {
        if content.is_empty() {
            return;
        }
        let prefix = clipped(content, MAX_MESSAGE.saturating_sub(self.block_bytes));
        self.blocks.insert(
            index,
            Block {
                thinking,
                text: prefix.to_owned(),
            },
        );
        self.block_bytes += prefix.len();
        self.truncated |= prefix.len() < content.len();
    }
}

impl Compaction {
    fn parse(value: &Value) -> Option<Self> {
        let text = value["summary"].as_str()?;
        let summary = clipped(text, MAX_MESSAGE);
        Some(Self {
            summary: summary.to_owned(),
            truncated: summary.len() < text.len(),
            before: value["tokensBefore"].as_u64(),
            after: value["estimatedTokensAfter"].as_u64(),
        })
    }
}

fn section(value: &Value) -> Option<Section> {
    let timestamp = value["timestamp"].as_u64();
    let entry = match value["role"].as_str()? {
        role @ ("user" | "assistant") => {
            let mut message = Message {
                user: role == "user",
                error: value["errorMessage"].as_str().map(error_text),
                ..Message::default()
            };
            if let Some(text) = value["content"].as_str() {
                message.write(0, false, text);
            }
            if let Some(blocks) = value["content"].as_array() {
                message.truncated |= blocks.len() > MAX_BLOCKS;
                for (index, block) in blocks.iter().take(MAX_BLOCKS).enumerate() {
                    match block["type"].as_str() {
                        Some("text") => {
                            message.write(index, false, block["text"].as_str().unwrap_or_default())
                        }
                        Some("thinking") if !message.user => message.write(
                            index,
                            true,
                            block["thinking"].as_str().unwrap_or_default(),
                        ),
                        Some("image") => message.write(index, false, "[Image omitted]"),
                        Some("toolCall") if !message.user && message.calls.len() < MAX_TOOLS => {
                            let tool =
                                Tool::call(&block["id"], &block["name"], &block["arguments"]);
                            message.calls.push(Call { key: 0, tool });
                        }
                        Some("toolCall") if !message.user => message.truncated = true,
                        _ => {}
                    }
                }
            }
            Entry::Message(message)
        }
        "toolResult" => Entry::Result {
            tool: Tool::call(&value["toolCallId"], &value["toolName"], &Value::Null),
            outcome: Outcome::parse(value, MAX_MESSAGE),
        },
        "compactionSummary" => Entry::Compaction(Compaction::parse(value)?),
        _ => return None,
    };
    Some(Section {
        key: 0,
        timestamp,
        entry,
    })
}

fn error_text(error: &str) -> String {
    let prefix = clipped(error, MAX_ERROR);
    if prefix.len() < error.len() {
        format!("{prefix}…\nError text clipped by Den.")
    } else {
        prefix.to_owned()
    }
}

fn toggle(set: &mut HashSet<u64>, key: u64) {
    if !set.remove(&key) {
        set.insert(key);
    }
}

pub(super) fn clipped(text: &str, limit: usize) -> &str {
    let mut end = limit.min(text.len());
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    &text[..end]
}

#[cfg(test)]
mod tests;
