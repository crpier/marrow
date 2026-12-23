//! Native-looking Pi dialogs rendered with Den's existing input and buffer painters.
use super::{
    DocumentStyle, Frame, Line, Paragraph, Position, Rect, Span, Style, Theme, Workspace,
    clear_overlay, display_width, history_label, paint_command_prompt, paint_pane, safe_text,
    search_prompt_area, syntax,
};
use crate::workspace::{PaneArea, PiNoticeLevel};
use ratatui::{buffer::Buffer, widgets::Block};

#[cfg(test)]
mod annotation_peek_tests;
#[cfg(test)]
mod progress_tests;
#[cfg(test)]
mod tests;

pub(super) fn status_details(
    workspace: &Workspace,
    width: usize,
    theme: &Theme,
) -> Vec<Span<'static>> {
    let mut budget = width;
    let mut details = Vec::new();
    for (level, entry) in workspace.pi_status_entries() {
        if budget < 5 {
            break;
        }
        let entry = safe_text(entry);
        let cells = display_width(&entry, 0);
        if cells == 0 || (cells + 3 > budget && !details.is_empty()) {
            continue;
        }
        let color = match level {
            PiNoticeLevel::Info => theme.overlay_border,
            PiNoticeLevel::Warning => theme.virtual_text.warn_foreground,
            PiNoticeLevel::Error => theme.virtual_text.error_foreground,
        };
        details.push(Span::raw(" · "));
        details.push(Span::styled(
            history_label(&entry, budget - 3),
            Style::default().fg(color.into()),
        ));
        budget = budget.saturating_sub(cells + 3);
    }
    details
}

fn panel(
    frame: &mut Frame,
    area: Rect,
    width: u16,
    height: u16,
    bordered: bool,
    title: &str,
    theme: &Theme,
) -> (Rect, Rect) {
    let rect = Rect::new(
        area.x + (area.width - width) / 2,
        area.y + (area.height - height) / 4,
        width,
        height,
    );
    clear_overlay(frame, rect, theme);
    if bordered {
        let title = history_label(title, usize::from(width.saturating_sub(4)));
        let block = Block::bordered()
            .border_style(Style::default().fg(theme.overlay_border.into()))
            .title(Line::styled(
                format!(" {title} "),
                Style::default().fg(theme.picker_accent.into()).bold(),
            ));
        let inner = block.inner(rect);
        frame.render_widget(block, rect);
        (rect, inner)
    } else {
        (rect, rect)
    }
}

fn footer(frame: &mut Frame, rect: Rect, text: &str, theme: &Theme) {
    frame.render_widget(
        Paragraph::new(text).style(Style::default().fg(theme.overlay_border.into())),
        rect,
    );
}

pub(super) fn paint_annotation_row(
    buffer: &mut Buffer,
    area: Rect,
    label: &str,
    selected: bool,
    theme: &Theme,
) {
    if area.is_empty() {
        return;
    }
    let style = if selected {
        Style::default().bg(theme.selection.into()).bold()
    } else {
        Style::default()
    };
    let (x, y) = (area.x, area.y);
    buffer.set_stringn(
        x,
        y,
        "▸ ",
        usize::from(area.width),
        style.fg(theme.syntax.operator.into()).bold(),
    );
    if area.width > 2 {
        let width = usize::from(area.width - 2);
        let label = super::buffer_row::identity_suffix(&safe_text(label), width);
        buffer.set_stringn(
            x + 2,
            y,
            label,
            width,
            style.fg(theme.overlay_foreground.into()),
        );
    }
}

pub(super) fn paint_annotation(
    frame: &mut Frame,
    area: Rect,
    workspace: &mut Workspace,
    theme: &Theme,
) -> (Option<Rect>, Option<Position>) {
    if area.is_empty() {
        return (None, None);
    }
    let Some((label, editing, _)) = workspace.pi_annotation_overlay() else {
        return (None, None);
    };
    let title = format!(
        "{} · {}",
        if editing {
            "Edit quote"
        } else {
            "Source quote"
        },
        safe_text(label)
    );
    let width = area.width.min(92);
    let height = area.height.min(16);
    let (rect, mut body) = panel(
        frame,
        area,
        width,
        height,
        width >= 12 && height >= 5,
        &title,
        theme,
    );
    let help = body.height > 1;
    if help {
        body.height -= 1;
    }
    let Some(view) = workspace.prepare_pi_annotation(PaneArea {
        x: body.x,
        y: body.y,
        width: body.width,
        height: body.height,
    }) else {
        return (Some(rect), None);
    };
    let editor = view.buffer;
    let cursor = paint_local_editor(frame, body, editor, theme);
    if help {
        let feedback = editor
            .direct_search_feedback()
            .or_else(|| editor.search_prompt_feedback());
        let hint = if let Some(feedback) = feedback {
            safe_text(feedback)
        } else if !editing && editor.modal.rejecting_insert() && body.width < 25 {
            "Esc Resume".into()
        } else if !view.message.is_empty() {
            safe_text(view.message)
        } else if editing && body.width >= 39 {
            "Esc twice from Insert · Ctrl-c Discard".into()
        } else if editing {
            "Esc Return · Ctrl-c".into()
        } else if editor.document.is_empty() && body.width >= 32 {
            "Empty quote · K Edit · Esc Close".into()
        } else if body.width >= 40 {
            "j/k Move · / Search · K Edit · Esc Close".into()
        } else if body.width >= 18 {
            "K Edit · Esc Close".into()
        } else {
            "K · Esc".into()
        };
        footer(
            frame,
            Rect::new(body.x, body.bottom(), body.width, 1),
            &hint,
            theme,
        );
    }
    if let Some(prompt) = view.prompt {
        let hit = editor.view.search_preview_hit(editor.document.revision());
        let hit_row = cursor
            .filter(|_| hit.is_some())
            .map(|caret| Rect::new(body.x, caret.y, body.width, 1));
        let local = search_prompt_area(body, hit_row, 0);
        let badge = editor
            .search_mode_label()
            .map(|mode| ("Quote search", mode));
        paint_command_prompt(frame, local, prompt, badge, None, false, theme);
    } else if let Some(cursor) = cursor {
        frame.set_cursor_position(cursor);
    }
    (Some(rect), cursor)
}

fn paint_local_editor(
    frame: &mut Frame,
    body: Rect,
    editor: &crate::workspace::modal_target::ModalTarget,
    theme: &Theme,
) -> Option<Position> {
    paint_pane(
        frame,
        body,
        &editor.document,
        &editor.view,
        editor.view.viewport()?,
        None,
        DocumentStyle {
            theme,
            highlights: syntax::Layers::default(),
            focused: true,
            explorer: None,
            guide: None,
            bracket_mode: None,
            marks: None,
            git: None,
            coverage: None,
            spelling: &[],
            occurrences: &[],
            argument: None,
            yank: editor.yank_shape(),
            surround: None,
            substitution: None,
        },
    )
}
