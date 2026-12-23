use den::{
    editing::Input,
    workspace::{Effect, Workspace},
};
use std::{
    fs,
    path::{Path, PathBuf},
};

fn file(dir: &Path, name: &str) -> PathBuf {
    let path = dir.join(name);
    fs::write(&path, "one\n  é👋target\nlast").unwrap();
    path.canonicalize().unwrap()
}

fn keys(w: &mut Workspace, sequence: &str) {
    for key in sequence.chars() {
        let input = match key {
            '\n' => Input::Enter,
            '\x1b' => Input::Escape,
            c => Input::Char(c),
        };
        match w.handle(input) {
            Some(Effect::Open(request)) => w.finish_open(request.read(None)),
            Some(Effect::Save {
                request,
                quit_after,
            }) => w.finish_save(request.write(), quit_after),
            None => {}
            _ => panic!("unexpected effect: {}", w.message),
        }
    }
}

fn edit(w: &mut Workspace, path: &Path) {
    keys(w, &format!(":e {}\n", path.display()));
}

#[test]
fn exact_mark_is_not_a_file_bookmark_and_the_last_departure_is_separate() {
    let dir = tempfile::tempdir().unwrap();
    fs::create_dir(dir.path().join(".git")).unwrap();
    let a = file(dir.path(), "a.txt");
    let b = file(dir.path(), "b.txt");
    let mut w = Workspace::open(&a).unwrap();
    keys(&mut w, "mmj^llmtG$");
    let end = w.view.cursor;
    edit(&mut w, &b);
    keys(&mut w, "ma");
    assert_eq!(w.document.path(), Some(a.as_path()));
    assert_eq!(w.view.cursor, end);
    edit(&mut w, &b);
    keys(&mut w, "l`t");
    assert_eq!(w.document.path(), Some(a.as_path()));
    assert_eq!(w.view.cursor, "one\n  é👋".len());
    keys(&mut w, "`\"");
    assert_eq!(w.view.cursor, end);
    keys(&mut w, "``");
    assert_eq!(w.view.cursor, "one\n  é👋".len());
    keys(&mut w, "``");
    assert_eq!(w.view.cursor, end);
}

#[test]
fn newest_letter_wins_but_all_positions_follow_edits_undo_and_save() {
    let dir = tempfile::tempdir().unwrap();
    let a = file(dir.path(), "a.txt");
    let mut w = Workspace::open(&a).unwrap();
    let id = w.active_document_id();
    keys(&mut w, "j^mzllmt");
    assert_eq!(w.gutter_marks(id)[&1], 't');
    keys(&mut w, "ggOnew\x1b`z");
    assert_eq!(w.view.cursor, "new\none\n  ".len());
    assert_eq!(w.gutter_marks(id)[&2], 't');
    keys(&mut w, "u`t");
    assert_eq!(w.view.cursor, "one\n  é👋".len());
    keys(&mut w, "`zmz");
    assert_eq!(w.gutter_marks(id)[&1], 'z');
    keys(&mut w, "ggOnew\x1b:w\n");
    assert!(!w.document.is_dirty());
    let mut restarted = Workspace::open(&a).unwrap();
    restarted.restore_marks(w.mark_changes(), vec![]);
    assert_eq!(
        restarted.gutter_marks(restarted.active_document_id())[&2],
        'z'
    );
    keys(&mut restarted, "`t");
    assert_eq!(restarted.view.cursor, "new\none\n  é👋".len());
}

#[test]
fn names_cross_directories_within_a_project_but_do_not_leak_between_projects() {
    let dir = tempfile::tempdir().unwrap();
    for sub in [".git", "src", "nested/.git"] {
        fs::create_dir_all(dir.path().join(sub)).unwrap();
    }
    let a = file(dir.path(), "src/a.txt");
    let b = file(dir.path(), "b.txt");
    let c = file(dir.path(), "nested/c.txt");
    let mut w = Workspace::open(&a).unwrap();
    keys(&mut w, "lmz");
    edit(&mut w, &c);
    keys(&mut w, "`z");
    assert!(w.message.contains("not set"));
    keys(&mut w, "G$mz");
    edit(&mut w, &b);
    keys(&mut w, "`z");
    assert_eq!(w.document.path(), Some(a.as_path()));
    assert_eq!(w.view.cursor, 1);
    let marked = w.active_document_id();
    edit(&mut w, &b);
    keys(&mut w, "jmz");
    assert!(w.gutter_marks(marked).is_empty());
    let mut restarted = Workspace::open(&c).unwrap();
    restarted.restore_marks(w.mark_changes(), vec![]);
    keys(&mut restarted, "`z");
    assert_eq!(restarted.cursor_line(), 2);
    edit(&mut restarted, &a);
    keys(&mut restarted, "`z");
    assert_eq!(restarted.document.path(), Some(b.as_path()));
    assert_eq!(restarted.cursor_line(), 1);
}

#[test]
fn numbered_marks_jump_across_files_and_cancel_without_moving_or_creating_files() {
    let dir = tempfile::tempdir().unwrap();
    let a = file(dir.path(), "a.txt");
    let b = file(dir.path(), "b.txt");
    let mut w = Workspace::open(&a).unwrap();
    keys(&mut w, "j^l");
    let exit = w.exit_position().unwrap();
    let mut w = Workspace::open(&b).unwrap();
    let prior = w.exit_position().unwrap();
    let mut exits = vec![prior; 10];
    exits[0] = exit;
    w.restore_marks(vec![], exits);
    keys(&mut w, "l`");
    let Some(Effect::Open(request)) = w.handle(Input::Char('0')) else {
        panic!("expected a file open")
    };
    w.handle(Input::Escape);
    w.finish_open(request.read(None));
    assert_eq!(w.document.path(), Some(b.as_path()));
    assert_eq!(w.view.cursor, 1);
    keys(&mut w, "`0");
    assert_eq!(w.document.path(), Some(a.as_path()));
    assert_eq!(w.view.cursor, "one\n  é".len());
    keys(&mut w, "``");
    assert_eq!(w.document.path(), Some(b.as_path()));
    assert_eq!(w.view.cursor, 1);
    keys(&mut w, "`0`9");
    assert_eq!(w.document.path(), Some(b.as_path()));
    assert_eq!(w.view.cursor, 0);
    keys(&mut w, "`0:bd\n");
    fs::remove_file(&a).unwrap();
    keys(&mut w, "`0");
    assert_eq!(w.document.path(), Some(b.as_path()));
    assert!(!a.exists());
}

#[test]
fn exactly_nineteen_names_and_no_apostrophe_jump() {
    let dir = tempfile::tempdir().unwrap();
    let mut w = Workspace::open(&file(dir.path(), "a.txt")).unwrap();
    for letter in 'a'..='z' {
        if !"asdfgmq".contains(letter) {
            keys(&mut w, &format!("m{letter}"));
        }
    }
    assert_eq!(w.mark_changes().len(), 19);
    keys(&mut w, "G'z\x1b");
    assert_eq!(w.cursor_line(), 2);
    keys(&mut w, "`z");
    assert_eq!(w.cursor_line(), 0);
}
