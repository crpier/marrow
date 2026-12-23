use ratatui::{Terminal, backend::TestBackend};

use crate::{
    document::Document,
    editing::Input,
    terminal_ui::render,
    workspace::{Effect, PiEvent, PiRequest, PiUpdate, Workspace},
};

fn command(workspace: &mut Workspace, command: &str) -> Option<Effect> {
    workspace.handle(Input::Char(':'));
    workspace.handle(Input::Paste(command.into()));
    workspace.handle(Input::Enter)
}

fn started() -> (Workspace, u64) {
    let mut workspace = Workspace::new(Document::from_text("source"));
    workspace.layout_panes(112, 33);
    let Some(Effect::Pi(PiRequest::Open { generation, .. })) = command(&mut workspace, "pi") else {
        panic!("expected a Pi session");
    };
    update(&mut workspace, generation, PiEvent::Ready);
    (workspace, generation)
}

fn update(workspace: &mut Workspace, generation: u64, event: PiEvent) -> Option<PiRequest> {
    workspace.finish_pi(PiUpdate { generation, event })
}

fn draw(workspace: &mut Workspace, width: u16) -> Vec<String> {
    let mut terminal = Terminal::new(TestBackend::new(width, 33)).unwrap();
    terminal.draw(|frame| render(frame, workspace)).unwrap();
    let buffer = terminal.backend().buffer();
    (0..buffer.area.height)
        .map(|y| (0..width).map(|x| buffer[(x, y)].symbol()).collect())
        .collect()
}

#[test]
fn pi_switch_progress_retires_on_resume_or_refusal_without_a_toast() {
    let (mut workspace, generation) = started();
    let Some(Effect::Pi(PiRequest::Switch(_))) = command(&mut workspace, "pi unavailable") else {
        panic!("expected a switch request");
    };
    let switching = draw(&mut workspace, 112);
    assert!(switching.last().unwrap().contains("Switching"));
    assert!(!switching[..32].iter().any(|row| row.contains("Switching")));
    assert!(workspace.take_feedback().is_empty());
    update(
        &mut workspace,
        generation,
        PiEvent::SwitchRefused {
            reason: "Session unavailable".into(),
            busy: false,
        },
    );
    assert!(
        !draw(&mut workspace, 112)
            .last()
            .unwrap()
            .contains("Switching")
    );
    assert_eq!(workspace.take_feedback(), "Session unavailable");

    let Some(Effect::Pi(PiRequest::Switch(target))) = command(&mut workspace, "pi available")
    else {
        panic!("expected another switch request");
    };
    let Some(PiRequest::Open {
        generation: next, ..
    }) = update(&mut workspace, generation, PiEvent::SwitchClosed(target))
    else {
        panic!("expected to resume the target after close");
    };
    update(
        &mut workspace,
        generation,
        PiEvent::Ended(Some("stale".into())),
    );
    update(&mut workspace, next, PiEvent::Ready);
    assert!(
        !draw(&mut workspace, 112)
            .iter()
            .any(|row| row.contains("Switching"))
    );
    assert!(workspace.take_feedback().is_empty());
    command(&mut workspace, "messages");
    let report = draw(&mut workspace, 112).join("\n");
    assert!(report.contains("Session unavailable"));
    assert!(!report.contains("Switching"));
}

#[test]
fn pi_compaction_distinguishes_queue_from_idle_and_records_one_result_per_attempt() {
    let (mut workspace, generation) = started();
    let cases = [
        (
            false,
            Err("Already compacted"),
            "Compaction: Already compacted",
        ),
        (
            true,
            Err("Provider refused this summary"),
            "Compaction: Provider refused this summary",
        ),
        (false, Err("Canceled"), "Compaction: Canceled"),
        (false, Ok(()), "Pi compacted the conversation"),
    ];
    for (queued, result, text) in cases {
        let check = if queued {
            update(&mut workspace, generation, PiEvent::Busy);
            assert!(command(&mut workspace, "picompact").is_none());
            assert!(
                draw(&mut workspace, 112)
                    .last()
                    .unwrap()
                    .contains("Compact queued")
            );
            update(&mut workspace, generation, PiEvent::Ready)
        } else {
            let Some(Effect::Pi(check)) = command(&mut workspace, "picompact") else {
                panic!("expected idle compaction preflight");
            };
            Some(check)
        };
        let Some(PiRequest::CompactCheck { id, .. }) = check else {
            panic!("expected compaction preflight");
        };
        assert!(
            draw(&mut workspace, 112)
                .last()
                .unwrap()
                .contains("Checking compaction…")
        );
        assert!(workspace.take_feedback().is_empty());
        assert!(workspace.take_pi_compaction_toast().is_none());
        assert!(matches!(
            update(
                &mut workspace,
                generation,
                PiEvent::CompactChecked {
                    id,
                    result: Ok(false)
                }
            ),
            Some(PiRequest::Compact { .. })
        ));
        assert!(
            draw(&mut workspace, 112)
                .last()
                .unwrap()
                .contains("Compacting")
        );
        if result == Err("Canceled") {
            assert!(matches!(
                command(&mut workspace, "piabort"),
                Some(Effect::Pi(PiRequest::Abort))
            ));
        }
        update(
            &mut workspace,
            generation,
            PiEvent::CompactFinished {
                id,
                result: result.map_err(str::to_owned),
            },
        );
        update(&mut workspace, generation, PiEvent::Ready);
        let status = draw(&mut workspace, 112).pop().unwrap();
        assert!(status.contains(text), "{status}");
        assert!(!status.contains("Compact queued") && !status.contains("Compacting"));
        assert!(workspace.take_feedback().is_empty());
        assert_eq!(workspace.take_pi_compaction_toast().as_deref(), Some(text));
        assert!(workspace.take_pi_compaction_toast().is_none());
    }
    command(&mut workspace, "messages");
    let report = draw(&mut workspace, 112).join("\n");
    for (_, _, text) in cases {
        assert_eq!(report.matches(text).count(), 1, "{report}");
    }
    assert!(!report.contains("queued") && !report.contains("Checking"));
}
