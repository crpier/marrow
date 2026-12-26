# Embedded terminal backend in Blood

`marrow.shell` owns one program's PTY and VT screen/scrollback. It does not own windows, buffers, key routing, workspace commands, or the outer terminal.

## Frontend integration

`terminals.blood` manages jobs. `frontend_terminal.blood` routes input and polls visible and hidden sessions. `frontend_terminal_view.blood` composes their cells with the rest of the editor. [Pane terminals](../src/frontend_project_shell.blood) keep the focused pane’s document and caret parked. `mg` reuses a project shell; `:term` and `Space lg` create fresh jobs. The bottom shell is independent of the tab’s item cycle and Open Buffers. Showing a pane job in another window does not move the first view. All views share one VT; the focused view sets its size, or the first visible view when none has focus. Other views can clip. Hiding a job keeps its tab membership. `:bd` releases that tab’s membership, while `:stop` ends the job for all tabs.

The input worker resolves the root without a Git subprocess. A separate worker starts the configured shell or the LazyGit executable after checking directory identity. LazyGit uses the same bounded absolute PATH lookup as `:health lazygit` and receives no shell command or extra arguments. On Linux, the child changes directory through `/proc/self/fd` using the pinned directory descriptor. The frontend checks the original tab, pane, buffer, input owner and request serial before adopting the session. Cancellation after spawn can retire a child, not undo startup code it already ran. A failed job retains its VT until `:restart` successfully replaces it or the user closes it. Restart checks the original directory identity even when the project pin changes. Cleanly exited LazyGit jobs also retain output; they can be closed but not restarted in place.

[Terminal items](../src/frontend_terminal_items.blood) use job IDs, not document IDs or synthetic paths. Open Buffers lists each pane job once, with tab numbers when there are multiple tabs. A star means the item is displayed in that tab, not just parked under a terminal. The preview never copies the child’s screen. Accepting a job requires a painted selection, the original input owner, a matching live job state and drained input. If a job exits while listed, reopen the picker for updated results. Ctrl-O prefers a visible document view and reveals a parked one only if no tab displays the document.

[Inspection](../src/terminal_inspection.blood) uses the active VT screen and retained styled rows, not a document copy. Normal mode follows output at the tail. Visual mode pins both endpoints by row ID and eviction offset and checks selected mutable rows for repaints. Partial rows may accept unrelated changes outside the selected columns. Losing a row, changing screens, resetting or resizing can cancel the selection. A refused yank leaves registers alone. Copying is local only; `Space y` and `"+y` are refused. Yanks cover at most 512 Ki cells (row count × terminal width) and 2 MiB of text. SGR-concealed cells are excluded from search text and block a yank over them. VT text extraction trims row-end spaces and joins soft wraps outside block selections.

[Search](../src/terminal_inspection_search.blood) runs in cancellable turns of up to 8,192 cells, with an exact query local to the job. The current match is highlighted, not every occurrence. No regex, fuzzy search, cross-row matches or persistent search history. Word motions scan at most 64 physical rows per invocation. Text objects work within a row, not across paragraphs or syntax trees.

The following describes the lower-level contract.

1. Start `Session.spawn(program, args, cwd, size)` with an executable and argument slice, not a command line. `size` is `vt.GridSize.new(rows, cols)`. Use an absolute executable path to keep resolution independent of the child's cwd; an empty cwd inherits. For background startup, capture `std.sys.Env.vars()` on the caller, then use `Session.spawn_with_env(program, args, cwd, size, move env)` on the worker. Marrow supplies `TERM=xterm-256color`, `COLORTERM=truecolor`, discards common outer terminal identity variables, and enables Fish's vi cursor reporting unless overridden. The launcher still owns the Fish → Bash selection, configured shell resolution, and buffer lifecycle policy.
2. Call `session.pump()` on a timer while the session is live (including while hidden). It does a nonblocking wait probe plus at most one read and one write; it returns true if bytes moved or the exit status became available. Use bounded turns, not a loop until idle: a busy child may never go idle. Keep a single owner of the session. Spawn may wait for fork/exec, and stopping a live session may wait for termination/reaping. If the editor stays open, do these operations on a worker; don't synchronously join it on the UI thread.
3. Route unreserved input with `session.send_key(vt.KeyEvent { ... })` or `session.paste(text)` so the embedded program's active keyboard and paste modes apply. `session.send_bytes(bytes)` is for already encoded, trusted input. An enqueue is all or nothing: `WouldBlock` means retry later with the same bytes/event or report busy; oversized input is `Invalid`, not retryable as-is. The frontend owns multiline paste confirmation. `session.accepts_input()` goes false on PTY hangup or observed child exit; send attempts then fail with `BrokenPipe`.
4. On geometry changes call `session.resize(size)`; while live this updates the PTY first, then the emulator. `session.snapshot_into(mut frame)` reuses a `vt.Snapshot` and acknowledges dirty rows. Use its styled runs, background spans, cursor shape/blink/visibility, and scroll metadata. `session.terminal()` lends `vt.Terminal` for grid, palette, cursor, or plain retained text access. `session.scroll(vt.ScrollTarget)` moves the emulator viewport. Do not copy raw child escapes into the outer terminal or treat OSC titles, CWD hints, and hyperlinks as trusted host actions.
5. When `session.exit_status()` yields `Some(pty.ExitStatus)`, the leader was reaped and the bounded final drain is done. Cells and scrollback are still readable. Use the status to implement successful-shell retirement vs. retained failure output in the workspace. On close, quit, or a fatal I/O error, consume the linear session with `Session.shutdown(move session)`. This returns the recorded status for an exited session or force-stops and reaps a live one via `pty`. It does not guarantee cleanup of processes that detached from the PTY session.

The input allowance is 64 KiB, with up to 32 KiB headroom for VT replies in the same FIFO. Reply bursts can lose excess replies rather than block incoming output. The write slice is at most 4 KiB per pump, and the read buffer fits one pty-package read. If descendants keep the slave open after their leader exits, the backend drains only while bytes are immediately ready and for up to another 80 ms. `vt.Scrollback.Bytes` budgets 4 MiB for paged scrollback; it's not a total memory cap for the session. This port makes no host clipboard or file requests from program escapes; ordinary VT replies go only back to that program. Kitty external transfers are refused. The backend does not provide image rendering or independent viewports for multiple windows. Inspection anchors belong to the job manager.

## Package and validation

The [editor manifest](../package.blood) pins Blood 0.0.22. The following standalone manifest was used for the initial backend tests on 0.0.19:

```blood
Package {
    name: "marrow"
    caps: [.Env]
    test_caps: [.Fs]
    ffi: Ffi { symbols: ["fcntl", "usleep"] }
    deps: [
        Dep { name: "pty", source: .Blood, allow_ffi: true },
        Dep { name: "vt", source: .Blood, caps: [.Env] }
    ]
}
```

The root wires `provide { std.sys.Host, pty.PtySys, std.os.Libc }`; `spawn_with_env` itself needs only `pty.PtySys` and `std.os.Libc`. Tests also wire `std.sys.SleepSys` (`usleep`) and use `.Fs` for a disposable cwd. No direct `ui.tokens` dependency is needed. The backend is POSIX-only (Linux/macOS); native tests ran on Linux, not macOS.

Run `blood check` and `blood test -k 'shell:'` in the Blood package. Tests exercise a real `/bin/sh` in an actual PTY, including interactive input, UTF-8 across reads, resize observed by `stty`, styles and cursor, scrollback eviction, reply isolation, backpressure, final output, and forced shutdown.
