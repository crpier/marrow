//! Project-scoped named marks and the ten most recent named-file exits.
use den::{
    state_file::PrivateFile,
    workspace::{SavedFilePosition, SavedMark},
};
use serde::{Deserialize, Serialize};
use std::{cmp::Reverse, collections::BTreeSet, ffi::OsStr, io, path::Path};

const VERSION: u32 = 1;
const MAX_NAMED: usize = 10_000;
const MAX_EXITS: usize = 10;
const MAX_PATH_BYTES: usize = 4096;
const MAX_BYTES: usize = 16 * 1024 * 1024;
const STATE_FILE: PrivateFile = PrivateFile::new(
    "marks.json",
    "marks.lock",
    MAX_BYTES,
    io::ErrorKind::InvalidData,
    "marks exceed their size limit",
);

#[derive(Deserialize, Serialize)]
pub struct State {
    version: u32,
    pub named: Vec<SavedMark>,
    pub exits: Vec<SavedFilePosition>,
}

fn valid_path(path: &OsStr) -> bool {
    Path::new(path).is_absolute()
        && path.len() <= MAX_PATH_BYTES
        && !path.as_encoded_bytes().contains(&0)
}

fn valid_mark(mark: &SavedMark) -> bool {
    mark.name.is_ascii_lowercase()
        && !"asdfmqg".contains(mark.name)
        && valid_path(&mark.project)
        && valid_path(&mark.position.path)
}

pub fn load(dir: &Path) -> io::Result<State> {
    let Some(bytes) = STATE_FILE.read(dir)? else {
        return Ok(State {
            version: VERSION,
            named: Vec::new(),
            exits: Vec::new(),
        });
    };
    let state: State = serde_json::from_slice(&bytes)?;
    let mut keys = BTreeSet::new();
    if state.version != VERSION
        || state.named.len() > MAX_NAMED
        || state.exits.len() > MAX_EXITS
        || !state
            .named
            .iter()
            .all(|mark| valid_mark(mark) && keys.insert((&mark.project, mark.name)))
        || !state.exits.iter().all(|entry| valid_path(&entry.path))
    {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "invalid or unsupported marks",
        ));
    }
    Ok(state)
}

pub fn merge(
    dir: &Path,
    mut changes: Vec<SavedMark>,
    exit: Option<SavedFilePosition>,
) -> io::Result<()> {
    changes.retain(valid_mark);
    let exit = exit.filter(|entry| valid_path(&entry.path));
    if changes.is_empty() && exit.is_none() {
        return Ok(());
    }
    let file = STATE_FILE.lock(dir)?;
    let mut state = load(dir)?;
    // Stable ordering gives the current writer priority on equal timestamps.
    if let Some(exit) = exit {
        state.exits.insert(0, exit);
        state.exits.sort_by_key(|entry| Reverse(entry.timestamp));
        state.exits.truncate(MAX_EXITS);
    }
    changes.extend(state.named);
    changes.sort_by_key(|mark| Reverse(mark.position.timestamp));
    let mut keys = BTreeSet::new();
    // Unix paths are JSON byte arrays. Reserve room for all numbered marks first.
    let mut remaining = MAX_BYTES - 128 - MAX_EXITS * (4 * MAX_PATH_BYTES + 160);
    state.named = changes
        .into_iter()
        .filter(|mark| keys.insert((mark.project.clone(), mark.name)))
        .take(MAX_NAMED)
        .take_while(|mark| {
            let estimate = 4 * (mark.project.len() + mark.position.path.len()) + 256;
            if estimate > remaining {
                return false;
            }
            remaining -= estimate;
            true
        })
        .collect();
    file.replace(|output| {
        serde_json::to_writer(output, &state)?;
        Ok(())
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{ffi::OsString, os::unix::ffi::OsStringExt, sync::Barrier, thread};

    fn position(timestamp: u64) -> SavedFilePosition {
        SavedFilePosition {
            path: OsString::from_vec(b"/project/\xff".to_vec()),
            line: 8,
            column: 3,
            timestamp,
        }
    }

    fn mark(project: &str, name: char, timestamp: u64) -> SavedMark {
        SavedMark {
            project: project.into(),
            name,
            position: position(timestamp),
        }
    }

    #[test]
    fn concurrent_exits_keep_distinct_names_and_projects_and_the_latest_setting() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        let barrier = Barrier::new(2);
        thread::scope(|scope| {
            for (marks, exit) in [
                (
                    vec![mark("/project", 'b', 4), mark("/project", 'c', 2)],
                    position(5),
                ),
                (
                    vec![mark("/project", 'b', 1), mark("/other", 'b', 3)],
                    position(6),
                ),
            ] {
                let barrier = &barrier;
                scope.spawn(move || {
                    barrier.wait();
                    merge(dir, marks, Some(exit)).unwrap();
                });
            }
        });
        let state = load(dir).unwrap();
        assert_eq!(
            state.named,
            [
                mark("/project", 'b', 4),
                mark("/other", 'b', 3),
                mark("/project", 'c', 2)
            ]
        );
        assert_eq!(state.exits, [position(6), position(5)]);
    }

    #[test]
    fn numbered_marks_count_exits_not_distinct_positions() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        for timestamp in (0..11).chain([10]) {
            merge(dir, Vec::new(), Some(position(timestamp))).unwrap();
        }
        merge(dir, vec![mark("/project", 'z', 12)], None).unwrap();
        assert_eq!(
            load(dir).unwrap().exits,
            [10, 10, 9, 8, 7, 6, 5, 4, 3, 2].map(position)
        );
    }

    #[test]
    fn only_unreserved_lowercase_names_and_absolute_paths_are_saved() {
        let temp = tempfile::tempdir().unwrap();
        let mut changes: Vec<_> = "asdfmqgB0éx"
            .chars()
            .map(|name| mark("/project", name, 1))
            .collect();
        changes.push(mark("relative", 'y', 2));
        let invalid = SavedFilePosition {
            path: "/bad\0path".into(),
            ..position(3)
        };
        merge(temp.path(), changes, Some(invalid)).unwrap();
        let state = load(temp.path()).unwrap();
        assert_eq!(state.named, [mark("/project", 'x', 1)]);
        assert!(state.exits.is_empty());
    }

    #[test]
    fn unsupported_state_is_not_overwritten() {
        let temp = tempfile::tempdir().unwrap();
        let path = temp.path().join("marks.json");
        let bytes = br#"{"version":2,"named":[],"exits":[]}"#;
        std::fs::write(&path, bytes).unwrap();
        assert!(merge(temp.path(), Vec::new(), Some(position(1))).is_err());
        assert_eq!(std::fs::read(path).unwrap(), bytes);
    }
}
