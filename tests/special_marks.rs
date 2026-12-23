use den::{document::Document, editing::Input, workspace::Workspace};

fn keys(workspace: &mut Workspace, sequence: &str) {
    for key in sequence.chars() {
        workspace.handle(if key == '\x1b' {
            Input::Escape
        } else {
            Input::Char(key)
        });
    }
}

fn assert_mark(workspace: &mut Workspace, key: char, offset: usize) {
    keys(workspace, &format!("gg0`{key}"));
    assert_eq!(workspace.view.cursor, offset, "jump to `{key}");
}

#[test]
fn grouped_insert_records_change_start_and_insertion_point_before_backing_up() {
    let mut w = Workspace::new(Document::from_text("one two"));
    keys(&mut w, "wiéx\x1b");
    assert_mark(&mut w, '.', 4);
    assert_mark(&mut w, '^', 7);
    assert_mark(&mut w, '[', 4);
    assert_mark(&mut w, ']', 7);
    keys(&mut w, "li\x1b");
    assert_mark(&mut w, '^', 8);
    assert_mark(&mut w, '.', 4);
}

#[test]
fn reverse_visual_yank_records_inclusive_endpoints_without_replacing_last_change() {
    let mut w = Workspace::new(Document::from_text("one a👩‍💻b"));
    keys(&mut w, "lrx$hvhy");
    for key in ['<', '['] {
        assert_mark(&mut w, key, 4);
    }
    for key in ['>', ']'] {
        assert_mark(&mut w, key, 5);
    }
    assert_mark(&mut w, '.', 1);
}

#[test]
fn linewise_visual_and_yank_end_on_the_last_selected_glyph() {
    let mut w = Workspace::new(Document::from_text("a\r\nfoo\r\néx\r\nz"));
    keys(&mut w, "jlVj\x1b");
    assert_mark(&mut w, '<', 3);
    assert_mark(&mut w, '>', 10);
    keys(&mut w, "ggjl2yy");
    assert_mark(&mut w, '[', 3);
    assert_mark(&mut w, ']', 10);
}

#[test]
fn visual_marks_follow_edits_and_undo_while_operation_marks_follow_the_edit() {
    let mut w = Workspace::new(Document::from_text("one two"));
    keys(&mut w, "wvl\x1b02x");
    assert_mark(&mut w, '<', 2);
    assert_mark(&mut w, '>', 3);
    keys(&mut w, "u");
    assert_mark(&mut w, '<', 4);
    assert_mark(&mut w, '>', 5);
    assert_mark(&mut w, ']', 1);
}

#[test]
fn opening_a_line_marks_the_new_row_not_the_preceding_line_break() {
    let mut w = Workspace::new(Document::from_text("one\r\ntwo"));
    keys(&mut w, "ohello\x1b");
    assert_mark(&mut w, '.', 5);
    assert_mark(&mut w, '[', 5);
    assert_mark(&mut w, ']', 9);
    assert_mark(&mut w, '^', 9);
}
