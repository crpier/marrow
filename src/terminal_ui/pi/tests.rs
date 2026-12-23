use super::*;

#[test]
fn narrow_fold_keeps_source_identity_and_selection_visible() {
    let area = Rect::new(0, 0, 16, 1);
    let mut buffer = Buffer::empty(area);
    let theme = &Theme::MACCHIATO;
    paint_annotation_row(
        &mut buffer,
        area,
        "/long/source/path/main.rs:11",
        true,
        theme,
    );
    let text: String = buffer.content.iter().map(|cell| cell.symbol()).collect();
    assert!(text.starts_with("▸ "));
    assert!(text.contains("main.rs:11"));
    assert_eq!(buffer[(0, 0)].fg, theme.syntax.operator.into());
    assert_eq!(buffer[(2, 0)].bg, theme.selection.into());
}
