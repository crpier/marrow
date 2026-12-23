//! Checkout-scoped browsing of sessions returned by Pi Roam.
use std::{
    collections::HashMap,
    env, io,
    path::{Path, PathBuf},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
};

use super::{Candidate, Target};
use crate::workspace::pi::{self, RoamSession};

const MAX_SESSIONS: usize = 256;

pub(super) const SEPARATOR: &str = "  ·  ";

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Scope {
    Current,
    All,
}

#[derive(Clone)]
struct Attached {
    path: PathBuf,
    name: Option<String>,
}

#[derive(Clone)]
pub(super) struct Listing {
    working: PathBuf,
    attached: Option<Attached>,
    pub(super) scope: Scope,
}

impl Listing {
    pub(super) fn new(working: PathBuf, attached: Option<(&Path, Option<&str>)>) -> Self {
        Self {
            working,
            attached: attached.map(|(path, name)| Attached {
                path: path.to_owned(),
                name: name
                    .filter(|name| !name.trim().is_empty())
                    .map(str::to_owned),
            }),
            scope: Scope::Current,
        }
    }

    pub(super) fn list(&self, cancel: &AtomicBool) -> io::Result<Arc<[Candidate]>> {
        let sessions = pi::list_sessions(cancel)?;
        let home = env::var_os("HOME").map(PathBuf::from);
        self.candidates(&sessions, home.as_deref(), cancel)
    }

    fn candidates(
        &self,
        sessions: &[RoamSession],
        home: Option<&Path>,
        cancel: &AtomicBool,
    ) -> io::Result<Arc<[Candidate]>> {
        let current = checkout_or_directory(&self.working);
        let mut directories = HashMap::new();
        let mut candidates = Vec::new();
        for session in sessions {
            if cancel.load(Ordering::Relaxed) {
                return Err(io::Error::other("Picker canceled"));
            }
            let outside_scope = *directories
                .entry(&session.directory)
                .or_insert_with(|| checkout_or_directory(&session.directory) != current);
            if outside_scope && self.scope == Scope::Current {
                continue;
            }
            let path = PathBuf::from(&session.id);
            let attached = self.attached.as_ref().filter(|item| item.path == path);
            let name = attached
                .and_then(|item| item.name.as_deref())
                .unwrap_or(&session.name);
            let title = compact(name);
            let named = title.is_some();
            let title = title.unwrap_or_else(|| session.id.clone());
            let cwd = crate::project_path::display(&session.directory, None, home);
            let cwd = compact(&cwd).unwrap_or_default();
            candidates.push(Candidate {
                label: format!("{title}{SEPARATOR}{cwd}"),
                target: Target::PiSession {
                    attached: attached.is_some(),
                    path,
                    title_bytes: title.len(),
                    named,
                    outside_scope,
                },
            });
            if candidates.len() == MAX_SESSIONS {
                break;
            }
        }
        Ok(candidates.into())
    }
}

fn checkout_or_directory(directory: &Path) -> PathBuf {
    let directory = directory
        .canonicalize()
        .unwrap_or_else(|_| directory.to_owned());
    crate::project_path::checkout(&directory).unwrap_or(directory)
}

fn compact(text: &str) -> Option<String> {
    let mut chars = text
        .split_whitespace()
        .flat_map(|word| word.chars().chain([' ']))
        .filter(|c| !c.is_control());
    let mut label: String = chars.by_ref().take(120).collect();
    label.truncate(label.trim_end().len());
    if chars.next().is_some() {
        label.push('…');
    }
    (!label.is_empty()).then_some(label)
}

#[cfg(test)]
mod tests {
    use super::super::{Output, PickerRequest, PickerResponse, Work};
    use super::*;
    use crate::{
        editing::Input,
        workspace::{Effect, PiRequest, Workspace},
    };
    use std::fs;

    const LOCAL: &str = "01a29e6b-46b8-71e4-9524-2c3112b7fff1";
    const OTHER: &str = "01a29e6b-46b8-71e4-9524-2c3112b7fff2";

    fn session(id: &str, name: &str, directory: &Path) -> RoamSession {
        RoamSession {
            id: id.into(),
            name: name.into(),
            directory: directory.to_owned(),
        }
    }

    fn picker_request(effect: Option<Effect>) -> PickerRequest {
        let Some(Effect::Picker(request)) = effect else {
            panic!("expected a picker worker");
        };
        request
    }

    fn finish_listing(workspace: &mut Workspace, effect: Option<Effect>, sessions: &[RoamSession]) {
        let request = picker_request(effect);
        let Work::PiSessions(listing) = request.work else {
            panic!("expected Pi session discovery");
        };
        let result = listing
            .candidates(sessions, None, &request.token)
            .map(Output::Candidates)
            .map_err(|error| error.to_string());
        let filter = picker_request(workspace.finish_picker(PickerResponse {
            token: request.token,
            result,
            restored: None,
        }));
        assert!(workspace.finish_picker(filter.run()).is_none());
    }

    fn open_picker(workspace: &mut Workspace) -> Option<Effect> {
        for c in ":pisessions".chars() {
            assert!(workspace.handle(Input::Char(c)).is_none());
        }
        workspace.handle(Input::Enter)
    }

    #[test]
    fn attached_name_and_unnamed_session_id_are_searchable() {
        let directory = Path::new("/home/user/my project");
        let listing = Listing::new(directory.into(), Some((Path::new(LOCAL), Some("Live 名"))));
        let sessions = vec![
            session(LOCAL, "Old name", directory),
            session(OTHER, "  ", directory),
        ];
        let rows = listing
            .candidates(
                &sessions,
                Some(Path::new("/home/user")),
                &AtomicBool::new(false),
            )
            .unwrap();
        assert_eq!(rows[0].label, "Live 名  ·  ~/my project");
        assert!(
            matches!(rows[0].target, Target::PiSession { attached: true, named: true, title_bytes, .. } if title_bytes == "Live 名".len())
        );
        assert_eq!(
            rows[0].target.search_fields(&rows[0].label),
            Some([rows[0].label.as_str(), LOCAL])
        );
        assert_eq!(rows[1].label, format!("{OTHER}  ·  ~/my project"));
        assert!(matches!(
            rows[1].target,
            Target::PiSession {
                attached: false,
                named: false,
                ..
            }
        ));
    }

    #[test]
    fn current_checkout_includes_subdirectories_before_limiting_recent_sessions() {
        let tmp = tempfile::tempdir().unwrap();
        let working = tmp.path().join("project");
        let nested = working.join("src");
        let sibling = tmp.path().join("project-worktree");
        fs::create_dir_all(&nested).unwrap();
        fs::create_dir(working.join(".git")).unwrap();
        fs::create_dir(&sibling).unwrap();
        fs::write(
            sibling.join(".git"),
            "gitdir: ../project/.git/worktrees/other\n",
        )
        .unwrap();
        let alias = tmp.path().join("project-alias");
        std::os::unix::fs::symlink(&working, &alias).unwrap();
        let sessions = {
            let mut rows: Vec<_> = (0..MAX_SESSIONS)
                .map(|i| {
                    session(
                        &format!("01a29e6b-46b8-71e4-9524-{i:012x}"),
                        "New",
                        &sibling,
                    )
                })
                .collect();
            rows.push(session(LOCAL, "Old local conversation", &alias.join("src")));
            rows
        };
        let mut listing = Listing::new(working, None);
        let cancel = AtomicBool::new(false);
        let rows = listing.candidates(&sessions, None, &cancel).unwrap();
        assert_eq!(rows.len(), 1);
        assert!(rows[0].label.starts_with("Old local conversation"));
        listing.scope = Scope::All;
        let rows = listing.candidates(&sessions, None, &cancel).unwrap();
        assert_eq!(rows.len(), MAX_SESSIONS);
        assert!(rows.iter().all(|row| matches!(
            row.target,
            Target::PiSession {
                attached: false,
                outside_scope: true,
                ..
            }
        )));
    }

    #[test]
    fn outside_git_scope_uses_the_working_directory_not_its_descendants() {
        let tmp = tempfile::tempdir().unwrap();
        let working = tmp.path().join("today");
        let nested = working.join("nested");
        fs::create_dir_all(&nested).unwrap();
        let sessions = vec![
            session(LOCAL, "Here", &working),
            session(OTHER, "Nested", &nested),
        ];
        let listing = Listing::new(working, None);
        let rows = listing
            .candidates(&sessions, None, &AtomicBool::new(false))
            .unwrap();
        assert_eq!(rows.len(), 1);
        assert!(rows[0].label.starts_with("Here"));
        assert!(
            listing
                .candidates(&sessions, None, &AtomicBool::new(true))
                .is_err()
        );
    }

    #[test]
    fn changing_pi_session_scope_preserves_the_filter_and_cancels_stale_acceptance() {
        use ratatui::{Terminal, backend::TestBackend};

        let tmp = tempfile::tempdir().unwrap();
        let checkout = tmp.path().join("primary");
        let other_checkout = tmp.path().join("another-worktree");
        fs::create_dir_all(checkout.join(".git")).unwrap();
        fs::create_dir_all(other_checkout.join(".git")).unwrap();
        let origin = checkout.join("origin.txt");
        fs::write(&origin, "original pane\n").unwrap();
        let sessions = vec![
            session(LOCAL, "Local", &checkout),
            session(OTHER, "Named elsewhere", &other_checkout),
        ];

        let mut workspace = Workspace::open(&origin).unwrap();
        workspace.layout_panes(100, 25);
        workspace.set_project_root(Some(checkout));
        let pin = workspace.pinned_project().unwrap().to_owned();
        let initial = open_picker(&mut workspace);
        finish_listing(&mut workspace, initial, &sessions);
        let picker = workspace.picker().unwrap();
        assert_eq!(picker.heading(), "Pi sessions · Current");
        assert_eq!(picker.source_controls(18), "Ctrl-f all");
        assert!(picker.label(0).unwrap().starts_with("Local"));
        assert_eq!(picker.len(), 1);

        let filter = picker_request(workspace.handle(Input::Paste("elsewhere".into())));
        let token = filter.token.clone();
        let stale = filter.run();
        assert!(workspace.handle(Input::Enter).is_none());
        assert!(workspace.picker().unwrap().acceptance.is_some());
        let broaden = workspace.handle(Input::Control('f'));
        assert!(token.load(Ordering::Relaxed));
        assert!(workspace.finish_picker(stale).is_none());
        finish_listing(&mut workspace, broaden, &sessions);

        let picker = workspace.picker().unwrap();
        assert_eq!(picker.heading(), "Pi sessions · All");
        assert_eq!(picker.source_controls(18), "Ctrl-f current");
        assert_eq!(picker.query(), "elsewhere");
        assert_eq!(picker.query_cursor(), "elsewhere".len());
        assert!(picker.acceptance.is_none());
        assert_eq!(picker.len(), 1);
        assert!(picker.label(0).unwrap().starts_with("Named elsewhere"));

        let mut narrow = Terminal::new(TestBackend::new(22, 10)).unwrap();
        narrow
            .draw(|frame| crate::terminal_ui::render(frame, &mut workspace))
            .unwrap();
        assert!(narrow.backend().buffer().content().iter().any(|cell| {
            cell.symbol() == "!" && cell.fg == crate::theme::Theme::MACCHIATO.syntax.literal.into()
        }));

        assert!(workspace.handle(Input::Escape).is_none());
        let local = workspace.handle(Input::Control('f'));
        finish_listing(&mut workspace, local, &sessions);
        let picker = workspace.picker().unwrap();
        assert_eq!(picker.query(), "elsewhere");
        assert_eq!(picker.query_view().mode, super::super::Mode::Normal);
        assert!(picker.is_empty());
        assert!(workspace.handle(Input::Escape).is_none());
        assert!(workspace.picker().is_none());
        assert_eq!(
            workspace.document.path(),
            Some(origin.canonicalize().unwrap().as_path())
        );

        let initial = open_picker(&mut workspace);
        finish_listing(&mut workspace, initial, &sessions);
        let broaden = workspace.handle(Input::Control('f'));
        finish_listing(&mut workspace, broaden, &sessions);
        let query = picker_request(workspace.handle(Input::Paste(OTHER.into())));
        assert!(workspace.finish_picker(query.run()).is_none());
        workspace.layout_panes(100, 25);
        let Some(Effect::Pi(PiRequest::Open {
            session: Some(session),
            ..
        })) = workspace.handle(Input::Enter)
        else {
            panic!("expected to resume a saved session by ID");
        };
        assert_eq!(session, OTHER);
        assert_eq!(workspace.pinned_project(), Some(pin.as_path()));
    }
}
