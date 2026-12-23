//! Project marks remember exact positions, independently of file bookmarks.
use super::{
    Document, DocumentId, Effect, Location, OpenIntent, OpenResult, Workspace, normal_offset,
    offset_at, translate,
};
use crate::workspace::SavedFilePosition;
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    ffi::OsString,
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct SavedMark {
    pub project: OsString,
    pub name: char,
    pub position: SavedFilePosition,
}

struct Named {
    position: SavedFilePosition,
    changed: bool,
}

#[derive(Default)]
pub(super) struct Marks {
    projects: BTreeMap<OsString, BTreeMap<char, Named>>,
    // Track byte offsets only while the file is loaded. Editing costs depend on
    // marks in that file, not the number of projects in the state file.
    live: BTreeMap<DocumentId, BTreeMap<(OsString, char), usize>>,
    exits: Vec<SavedFilePosition>,
    left: BTreeMap<OsString, SavedFilePosition>,
    latest: u64,
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos() as u64
}

fn coordinates(document: &Document, offset: usize) -> (usize, usize) {
    let offset = normal_offset(document, offset);
    let line = document.line_of(offset);
    (line, offset - document.line_start(line))
}

fn position(document: &Document, offset: usize) -> Option<SavedFilePosition> {
    let path = document.path()?.as_os_str().to_owned();
    let (line, column) = coordinates(document, offset);
    Some(SavedFilePosition {
        path,
        line,
        column,
        timestamp: now(),
    })
}

impl Marks {
    pub(super) fn bind(&mut self, id: DocumentId, document: &Document) {
        let Some(path) = document.path() else { return };
        if self.live.contains_key(&id) {
            return;
        }
        let mut offsets = BTreeMap::new();
        for (root, names) in &self.projects {
            if !path.starts_with(root) {
                continue;
            }
            for (&name, mark) in names {
                let p = &mark.position;
                if path == Path::new(&p.path) {
                    offsets.insert((root.clone(), name), offset_at(document, p.line, p.column));
                }
            }
        }
        self.live.insert(id, offsets);
    }

    pub(super) fn reload(&mut self, id: DocumentId, document: &Document) {
        self.live.remove(&id);
        self.bind(id, document);
    }

    pub(super) fn translate(
        &mut self,
        id: DocumentId,
        start: usize,
        removed: usize,
        inserted: usize,
    ) {
        if let Some(offsets) = self.live.get_mut(&id) {
            for at in offsets.values_mut() {
                *at = translate(*at, start, removed, inserted);
            }
        }
    }

    pub(super) fn unload(&mut self, id: DocumentId, document: &Document) {
        let Some(offsets) = self.live.remove(&id) else {
            return;
        };
        if document.is_dirty() {
            return;
        }
        for ((root, name), offset) in offsets {
            if let Some(mark) = self
                .projects
                .get_mut(&root)
                .and_then(|names| names.get_mut(&name))
            {
                mark.update(document, offset);
            }
        }
    }

    pub(super) fn leave(&mut self, id: DocumentId, document: &Document, offset: usize) {
        if let Some(p) = position(document, offset) {
            self.left.insert(p.path.clone(), p);
        }
        // A restored workspace can include buffers that never went through open.
        self.bind(id, document);
    }
}

impl Named {
    fn update(&mut self, document: &Document, offset: usize) {
        let (line, column) = coordinates(document, offset);
        if (line, column) != (self.position.line, self.position.column) {
            self.position.line = line;
            self.position.column = column;
            self.changed = true;
        }
    }
}

impl Workspace {
    pub fn restore_marks(&mut self, named: Vec<SavedMark>, exits: Vec<SavedFilePosition>) {
        let mut marks = Marks {
            exits,
            ..Default::default()
        };
        for SavedMark {
            project,
            name,
            position,
        } in named
        {
            marks.latest = marks.latest.max(position.timestamp);
            marks.projects.entry(project).or_default().insert(
                name,
                Named {
                    position,
                    changed: false,
                },
            );
        }
        for (id, document) in self.open_documents() {
            marks.bind(id, document);
        }
        self.panes.marks = marks;
    }

    pub fn exit_position(&self) -> Option<SavedFilePosition> {
        self.document
            .has_saved_content()
            .then(|| position(&self.document, self.view.cursor))?
    }

    pub fn mark_changes(&self) -> Vec<SavedMark> {
        let marks = &self.panes.marks;
        let mut changes = BTreeMap::new();
        for (root, names) in &marks.projects {
            for (&name, mark) in names {
                if mark.changed {
                    changes.insert((root.clone(), name), mark.position.clone());
                }
            }
        }
        for (&id, offsets) in &marks.live {
            let Some(document) = self.document_by_id(id).filter(|doc| !doc.is_dirty()) else {
                continue;
            };
            for (key @ (root, name), &offset) in offsets {
                let saved = &marks.projects[root][name].position;
                let (line, column) = coordinates(document, offset);
                if (line, column) != (saved.line, saved.column) {
                    changes.insert(
                        key.clone(),
                        SavedFilePosition {
                            line,
                            column,
                            ..saved.clone()
                        },
                    );
                }
            }
        }
        changes
            .into_iter()
            .map(|((project, name), position)| SavedMark {
                project,
                name,
                position,
            })
            .collect()
    }

    fn mark_scope<'a>(&'a self, document: &'a Document) -> Option<&'a Path> {
        self.pinned_project()
            .or_else(|| document.checkout_root())
            .or_else(|| document.path()?.parent())
    }

    pub(in crate::workspace) fn set_mark(&mut self, name: char) {
        let Some(mut position) = position(&self.document, self.view.cursor) else {
            self.message = "Set marks in a named file".into();
            return;
        };
        let Some(root) = self
            .mark_scope(&self.document)
            .filter(|root| Path::new(&position.path).starts_with(root))
        else {
            self.message = "Open a file in this project to set a mark".into();
            return;
        };
        let root = root.as_os_str().to_owned();
        let marks = &mut self.panes.marks;
        position.timestamp = position.timestamp.max(marks.latest.saturating_add(1));
        marks.latest = position.timestamp;
        let key = (root.clone(), name);
        for offsets in marks.live.values_mut() {
            offsets.remove(&key);
        }
        marks
            .live
            .entry(self.panes.document)
            .or_default()
            .insert(key, self.view.cursor);
        marks.projects.entry(root).or_default().insert(
            name,
            Named {
                position,
                changed: true,
            },
        );
        self.message = format!("Mark {name} set");
    }

    pub fn gutter_marks(&self, id: DocumentId) -> BTreeMap<usize, char> {
        let marks = &self.panes.marks;
        let mut lines = BTreeMap::new();
        let Some(offsets) = marks.live.get(&id).filter(|live| !live.is_empty()) else {
            return lines;
        };
        let Some(document) = self.document_by_id(id) else {
            return lines;
        };
        let Some(root) = self.mark_scope(document).map(Path::as_os_str) else {
            return lines;
        };
        let Some(names) = marks.projects.get(root) else {
            return lines;
        };
        for ((project, name), &offset) in offsets {
            if project != root {
                continue;
            }
            let line = document.line_of(offset.min(document.len()));
            let letter = lines.entry(line).or_insert(*name);
            if names[name].position.timestamp > names[letter].position.timestamp {
                *letter = *name;
            }
        }
        lines
    }

    fn mark_target(&self, name: char) -> Option<Location> {
        let marks = &self.panes.marks;
        let saved = match name {
            '`' => return self.panes.jumps.previous(self.active_pane()),
            '0'..='9' => marks.exits.get(name as usize - '0' as usize)?,
            '"' => {
                let path = self.document.path()?.as_os_str();
                marks
                    .left
                    .get(path)
                    .or_else(|| self.file_positions.last(path))?
            }
            'a'..='z' => {
                let project = self
                    .mark_scope(&self.document)
                    .map(Path::to_owned)
                    .or_else(|| self.bookmark_scope())?
                    .into_os_string();
                let p = &marks.projects.get(&project)?.get(&name)?.position;
                let key = (project, name);
                if let Some(location) = marks.live.iter().find_map(|(&document, offsets)| {
                    Some(Location::Loaded {
                        document,
                        offset: *offsets.get(&key)?,
                    })
                }) {
                    return Some(location);
                }
                p
            }
            _ => {
                return Some(Location::Loaded {
                    document: self.active_document_id(),
                    offset: self.document.special_mark(name)?,
                });
            }
        };
        Some(Location::Saved {
            path: saved.path.clone().into(),
            line: saved.line,
            column: saved.column,
        })
    }

    pub(in crate::workspace) fn jump_mark(&mut self, name: char) -> Option<Effect> {
        let Some(target) = self.mark_target(name) else {
            self.message = format!("Mark {name} is not set");
            return None;
        };
        let (id, offset) = match target {
            Location::Loaded { document, offset } => (document, offset),
            Location::Saved { path, line, column } => {
                let loaded = self
                    .open_documents()
                    .find(|(_, doc)| doc.path() == Some(&path))
                    .map(|(id, doc)| (id, offset_at(doc, line, column)));
                let Some(loaded) = loaded else {
                    return self.request_open(
                        path,
                        None,
                        OpenIntent::Mark((line, column), self.lookup_origin()),
                    );
                };
                loaded
            }
        };
        if id == self.active_document_id() {
            let origin = self.current_location();
            self.land_at(normal_offset(&self.document, offset));
            self.record_jump(origin);
            self.message.clear();
        } else {
            self.land_document(OpenResult::Existing(id), None, OpenIntent::AtOffset(offset));
        }
        None
    }
}
