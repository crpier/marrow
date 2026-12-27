#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run with: uv run --no-project scripts/shell-pty.py .blood/marrow"""

import argparse
import importlib.util
import os
from pathlib import Path
import signal
import sys
import tempfile
import termios
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)

CTRL_C = b"\x03"
CTRL_V = b"\x16"
CTRL_SLASH = b"\x1b[47;5u"
CTRL_UNDERSCORE = b"\x1f"
INSPECT = b"\x1c\x0e"
QUIT = b"\x1c\x11"
ESC = b"\x1b"
PROMPT = "MARROW-SH> "


def paste(payload):
    return b"\x1b[200~" + payload + b"\x1b[201~"


def gone(pid, *, orphan=False):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    if not orphan:
        return False
    # Marrow can reap the shell, but not an orphaned grandchild. A dead
    # foreground job may still be a zombie in a Linux test container.
    status = Path(f"/proc/{pid}/stat")
    try:
        return status.read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False


def write_config(root, content):
    config = root / "config" / "marrow" / "config.toml"
    config.parent.mkdir(exist_ok=True)
    config.write_text(content)


def invalid_config(binary, root):
    write_config(root, "shell = 42\n")
    with pty.Pty(binary, root) as marrow:
        assert marrow.child.wait(timeout=5) == 1
        marrow.read()
        assert b"config.toml" in marrow.output and b"shell must be a string" in marrow.output
        assert b"\x1b[?1049h" not in marrow.output
        if os.uname().sysname != "Darwin":
            assert termios.tcgetattr(marrow.slave) == marrow.original


def nonexistent_shell(binary, root):
    write_config(root, 'shell = "./nonexistent"\n')
    with pty.Pty(binary, root, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":term\r")
        marrow.see("is not executable or was not found")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"mg")
        marrow.see("Opening project shell")
        marrow.see("is not executable or was not found")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":q\r")
        marrow.finish()


def shell_lifecycle(binary, root):
    shell = root / "test shell"
    shell.write_text(f"#!/bin/sh\nprintf 'CONFIGURED-SHELL\\n'\nPS1='{PROMPT}'\nexport PS1\nexec /bin/sh\n")
    shell.chmod(0o700)
    write_config(root, 'shell = "./test shell"\n')
    (root / "left.txt").write_text("first witness\nsecond witness\nthird witness\n")
    (root / "right.txt").write_text("other document\n")
    with pty.Pty(binary, root, "left.txt", columns=100, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1", buffer="left.txt")
        marrow.send(b"jliX" + CTRL_C)
        marrow.status("NORMAL", dirty=True, position="2:2")
        marrow.send(b":e right.txt\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer="right.txt")

        # A real, configured POSIX child with a PTY of its own.
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.see("CONFIGURED-SHELL")
        marrow.see(PROMPT)
        marrow.send(b"printf '\\033[5 q'\r")
        marrow.wait(lambda: b"\x1b[5 q" in marrow.output, "program's blinking bar cursor")
        assert any("other document" in row for row in marrow.screen.display[:8])
        assert all(PROMPT not in row for row in marrow.screen.display[:8])
        marrow.send(b"printf '%s\\n' \"$$\" > bottom.pid; CHECK=retained; stty size\r")
        marrow.see("3 100")
        pid = int((root / "bottom.pid").read_text())
        assert not gone(pid)

        # Resize the outer screen and verify the child gets the new pane size.
        marrow.resize(96, 17)
        marrow.wait(lambda: any(PROMPT in r for r in marrow.screen.display[11:-1]), "resized bottom shell")
        marrow.send(b"stty size\r")
        marrow.see("5 96")
        marrow.send(b"(while ! test -f show-output; do sleep .02; done; "
                 b"printf '%s-%s\\n' HIDDEN JOB; touch output-done) &\r")
        marrow.send(CTRL_UNDERSCORE)
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        assert not any(PROMPT in row for row in marrow.screen.display)
        (root / "show-output").touch()
        marrow.wait(lambda: (root / "output-done").exists(), "background job completed while hidden")
        marrow.send(CTRL_UNDERSCORE)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.see("HIDDEN-JOB")
        marrow.send(b"printf 'VALUE=%s\\n' \"$CHECK\"\r")
        marrow.see("VALUE=retained")

        # Neither the pasted newline nor queued confirmation/commands can run
        # while the confirmation is being presented.
        blocked = b"printf bad > unconfirmed\n"
        marrow.send(paste(blocked) + b"y\r")
        marrow.see("Send multiline paste")
        marrow.status("PASTE", dirty=False)
        assert not (root / "unconfirmed").exists()
        marrow.send(CTRL_C)
        marrow.see("Terminal paste canceled")
        assert not (root / "unconfirmed").exists()
        marrow.send(paste(b"printf approved > confirmed\n"))
        marrow.see("Send multiline paste")
        marrow.send(b"y")
        marrow.status("TERMINAL INPUT", dirty=False)
        # Readline's bracketed paste inserts text into the prompt; it does not
        # run it until Enter. A minimal /bin/sh may have already run it.
        marrow.send(b"\r")
        marrow.wait(lambda: (root / "confirmed").is_file() and (root / "confirmed").stat().st_size != 0,
                 "approved multiline paste")
        assert (root / "confirmed").read_text() == "approved"

        # Clean exit, no key needed to observe automatic closure or reaping.
        marrow.send(b"\x04")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.wait(lambda: gone(pid), "bottom child reaped")
        marrow.send(b"\x1e")
        marrow.status("NORMAL", dirty=True, position="2:2", buffer="left.txt")
        marrow.see("sXecond witness")

        marrow.send(b":terminal\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"printf '%s-%s\\n' FULL LIVE; printf '%s\\n' \"$$\" > full.pid\r")
        marrow.see("FULL-LIVE")
        full_pid = int((root / "full.pid").read_text())
        marrow.send(QUIT)  # Unsaved document behind the shell still blocks quitting.
        marrow.see("s Save · d Discard")
        marrow.send(paste(b"i:qa!\n") + b"\x03")  # Neither shell keystrokes nor Ex commands.
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b":hide\r")
        marrow.status("NORMAL", dirty=True, position="2:2", buffer="left.txt")
        assert not gone(full_pid)
        marrow.send(b"\x1e")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.see("FULL-LIVE")
        marrow.send(b"i")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(INSPECT + b":stop\r")
        marrow.status("NORMAL", dirty=True, buffer="left.txt")
        marrow.wait(lambda: gone(full_pid), ":stop reaped the full shell")

        marrow.send(b":term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"printf '\\033[38;2;230;25;46m%s-%s\\033[0m\\n' RETAIN OUTPUT; exit 7\r")
        marrow.see("Terminal exited with status 7")
        marrow.status("NORMAL", dirty=False, buffer="exit 7")
        marrow.see("RETAIN-OUTPUT")
        assert any(
            "RETAIN-OUTPUT" in row and marrow.screen.buffer[y][row.index("RETAIN-OUTPUT")].fg == "e6192e"
            for y, row in enumerate(marrow.screen.display)
        )
        marrow.send(b"i")
        marrow.status("NORMAL", dirty=False, buffer="exit 7")
        marrow.send(b":bd\r")
        marrow.status("NORMAL", dirty=True, buffer="left.txt")
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")

        # Hide one running child and quit with a different child running a
        # foreground job. Both children and the foreground job must stop.
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.send(b"printf '%s\\n' \"$$\" > hidden.pid; printf '%s-%s\\n' HIDE READY\r")
        marrow.see("HIDE-READY")
        hidden_pid = int((root / "hidden.pid").read_text())
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.send(b":term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"printf '%s\\n' \"$$\" > quit.pid; /bin/sh -c 'echo $$ > foreground.pid; exec sleep 30'\r")
        foreground = root / "foreground.pid"
        marrow.wait(lambda: foreground.exists() and foreground.stat().st_size != 0, "running foreground job")
        pids = (hidden_pid, int((root / "quit.pid").read_text()), int(foreground.read_text()))
        assert all(not gone(child) for child in pids)
        marrow.send(QUIT)
        marrow.finish()
        deadline = time.monotonic() + 5
        while True:
            running = [child for child in pids if not gone(child, orphan=child == pids[-1])]
            if not running:
                break
            assert time.monotonic() < deadline, f"still running after Marrow quit: {running}"
            time.sleep(.02)


def live_terminal_inspection(binary, root):
    """The real child PTY never receives inspection commands or search text."""
    shell = root / "inspection-shell"
    shell.write_text(f"#!{sys.executable}\n" + r'''import os
from pathlib import Path
import select
import tty

assert os.isatty(0) and os.isatty(1)
tty.setraw(0)
os.write(1, b"head\r\n\x1b[31;1mneedle\x1b[0m first\r\nAB columns\r\nXY columns\r\n")
os.write(1, b"".join(f"initial-{n}\r\n".encode() for n in range(32)) + b"tail-ready")
while True:
    if Path("append").exists() and not Path("appended").exists():
        os.write(1, b"\r\n" + b"live rows\r\n" * 45 + b"needle latest\r\ntail-live")
        Path("appended").touch()
    if Path("reset").exists() and not Path("reset-done").exists():
        os.write(1, b"\x1bcnew-screen")
        Path("reset-done").touch()
    if select.select([0], [], [], 0.02)[0]:
        data = os.read(0, 4096)
        with open("received", "ab") as received:
            received.write(data)
        if data == b"!":
            os.write(1, b"\r\nchild-input-confirmed")
            raise SystemExit(7)
''')
    shell.chmod(0o700)
    write_config(root, 'shell = "./inspection-shell"\n')
    source = root / "source.txt"
    source.write_bytes(b"anchor\nSECOND\n")
    ctrl_6 = b"\x1e"
    with pty.Pty(binary, root, source.name, columns=112, rows=18) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b":term\r")
        marrow.see("tail-ready")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(INSPECT + b"gg0jviw")
        marrow.status("VISUAL", dirty=False, buffer="shell")
        needle_row = marrow.screen.cursor.y
        assert marrow.screen.display[needle_row].startswith("needle first")
        selected = marrow.screen.buffer[needle_row][0]
        adjacent = marrow.screen.buffer[needle_row][6]
        assert selected.bg != adjacent.bg and selected.bold and selected.fg != adjacent.fg
        (root / "append").touch()
        marrow.wait(lambda: (root / "appended").exists(), "live child output written")
        # Let the bounded read turns consume the burst while the old viewport
        # and both Visual endpoints remain pinned.
        for _ in range(6):
            marrow.read(timeout=0.03)
        assert marrow.screen.display[needle_row].startswith("needle first")
        assert marrow.screen.buffer[needle_row][0] == selected
        marrow.send(b"y")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b"G")
        marrow.see("tail-live")
        marrow.send(ctrl_6)
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b"P:w\r")
        marrow.wait(lambda: source.read_bytes() == b"needleanchor\nSECOND\n", "exact characterwise put")

        marrow.send(ctrl_6)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(INSPECT + b"3GVj")
        marrow.status("VISUAL LINE", dirty=False, buffer="shell")
        marrow.send(b"y" + ctrl_6)
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b"ggP:w\r")
        marrow.wait(lambda: source.read_bytes() == b"AB columns\nXY columns\nneedleanchor\nSECOND\n",
                   "exact linewise put")
        marrow.send(ctrl_6)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(INSPECT + b"3G0" + CTRL_V + b"jl")
        marrow.status("VISUAL BLOCK", dirty=False, buffer="shell")
        marrow.send(b"y" + ctrl_6)
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b"3G0P:w\r")
        final = b"AB columns\nXY columns\nABneedleanchor\nXYSECOND\n"
        marrow.wait(lambda: source.read_bytes() == final, "exact blockwise put")

        marrow.send(ctrl_6)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(INSPECT + b"gg/needle\r")
        marrow.wait(lambda: marrow.screen.display[needle_row].startswith("needle first")
                   and marrow.screen.cursor.y == needle_row and marrow.screen.cursor.x == 0
                   and marrow.screen.buffer[needle_row][0].bg != marrow.screen.buffer[needle_row][6].bg,
                   "exact forward search highlights the retained styled row")
        marrow.send(b"n")
        marrow.see("needle latest")
        marrow.cursor_on("n")
        assert "needle latest" in marrow.screen.display[marrow.screen.cursor.y]
        marrow.send(b"N")
        marrow.see("needle first")
        marrow.send(b"?needle\r")
        marrow.see("needle latest")
        marrow.wait(lambda: "needle latest" in marrow.screen.display[marrow.screen.cursor.y],
                   "backward search wraps to the newest hit")
        marrow.send(b"n" + CTRL_C + b"iSEARCH-TAIL:qa!\r")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.absent_for("SEARCH-TAIL", seconds=0.1)
        assert "needle latest" in marrow.screen.display[marrow.screen.cursor.y]
        marrow.send(b"/not-submitted")
        marrow.see("not-submitted")
        marrow.send(CTRL_C + b"iCOMMAND-TAIL:qa!\r")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.absent_for("COMMAND-TAIL", seconds=0.1)

        # Counts, register names and find operands must not become usage IDs.
        marrow.send(b'gg2j"zyiw2G0yffv\x1b[B' + CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b'gg0j yiw')
        marrow.see("local registers only")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b"viw")
        marrow.status("VISUAL", dirty=False, buffer="shell")
        marrow.send(b" y")
        marrow.see("local registers only")
        marrow.status("VISUAL", dirty=False, buffer="shell")
        marrow.send(CTRL_C + b'gg0j"+yiw')
        marrow.see("local registers only")
        marrow.send(b"ccbody")
        marrow.see("read-only")
        marrow.send(paste(b"NOT CHILD\n") + CTRL_SLASH + b"i:qa!\r")
        marrow.read(timeout=0.12)
        assert not (root / "received").exists()
        marrow.send(CTRL_C + b"iREFUSED-TAIL:qa!\r")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b"gg0jviw")
        marrow.status("VISUAL", dirty=False, buffer="shell")
        marrow.resize(100, 17)
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b"y")
        marrow.see("selection is no longer retained")
        marrow.send(b"gg0jviw")
        marrow.status("VISUAL", dirty=False, buffer="shell")
        (root / "reset").touch()
        marrow.see("new-screen")
        marrow.send(b"y")
        marrow.see("selection is no longer retained")
        assert not (root / "received").exists()
        assert b"\x1b]52;" not in marrow.output and b"\x1b]5522;" not in marrow.output
        marrow.send(b"i")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"!")
        marrow.see("child-input-confirmed")
        marrow.status("NORMAL", dirty=False, buffer="exit 7 · :restart")
        assert (root / "received").read_bytes() == b"!"
        marrow.send(b":qa\r")
        marrow.finish()
    assert source.read_bytes() == final
    assert b"marrow: usage:" not in marrow.output, marrow.output[-256:]
    totals = pty.usage_counts(pty.usage_path())
    for name in ("Normal j", "Normal yiw", "Normal yf{char}", "Visual <Down>", "Visual <C-c>", "Visual iw"):
        assert totals["Terminal " + name] >= 1, totals
    assert all('"z' not in key and 'yff' not in key and '2j' not in key for key in totals)
    # Search drafts and output don't get persisted as prompt history or labels.
    for path in (root / "state").rglob("*"):
        if path.is_file() and "prompt" in str(path.relative_to(root)):
            assert b"not-submitted" not in path.read_bytes() and b"needle" not in path.read_bytes()


def terminal_repaint(binary, root):
    shell = root / "repaint"
    shell.write_text(f"#!{sys.executable}\n" + r'''import os
from pathlib import Path
import time
import tty

tty.setraw(0)
os.write(1, b"start\r\ninitial\r\nlast")
while not Path("repaint-now").exists():
    time.sleep(.01)
os.write(1, b"\x1b[2;1Hchanged")
while True:
    time.sleep(1)
''')
    shell.chmod(0o700)
    write_config(root, 'shell = "./repaint"\n')
    source = root / "document.txt"
    source.write_bytes(b"keep me\n")
    with pty.Pty(binary, root, source.name, columns=112, rows=18) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b"yy:term\r")
        marrow.see("initial")
        marrow.send(INSPECT + b"ggV2j")
        marrow.status("VISUAL LINE", dirty=False, buffer="shell")
        # A TUI can repaint just the middle, leaving both endpoints intact.
        (root / "repaint-now").touch()
        marrow.see("changed")
        marrow.send(b"y")
        marrow.see("selection is no longer retained")
        marrow.send(b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b"p:w\r")
        marrow.wait(lambda: source.read_bytes() == b"keep me\nkeep me\n", "preserved pre-selection register")
        marrow.send(b":qa\r")
        marrow.finish()


def hidden_exit(binary, root):
    write_config(root, 'shell = "/bin/sh"\n')
    (root / "left.txt").write_text("document\n")
    with pty.Pty(binary, root, "left.txt", columns=120) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False)
        marrow.send(b"printf '%s-%s\\n' EXIT READY; while ! test -f exit-gate; do sleep .02; done; exit 4\r")
        marrow.see("EXIT-READY")
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        (root / "exit-gate").touch()
        marrow.see("Terminal exited with status 4")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="exit 4")
        marrow.send(b"kk")
        marrow.see("EXIT-READY")
        marrow.send(b":stop\r")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.send(b":qa\r")
        marrow.finish()


def normal_paste(binary, root):
    path = root / "replace-grapheme.txt"
    path.write_text("abc\n")
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(paste(b"dd:qa!\n"))
        marrow.send(b"r" + paste(b"dd"))
        marrow.see("Replace needs one complete grapheme")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"r" + paste(b"\xff"))
        marrow.see("Paste is not UTF-8")
        marrow.status("NORMAL", dirty=False)
        marrow.send(CTRL_V)
        marrow.status("VISUAL BLOCK", dirty=False)
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"r" + paste("e\u0301".encode()) + b":w\r")
        marrow.see("Wrote")
        assert path.read_text() == "e\u0301bc\n"
        marrow.send(b":qa\r")
        marrow.finish()


def contextual_keymaps_terminal(binary, root):
    # The shell must receive literal sk in Terminal Input, including after help.
    write_config(root, 'shell = "/bin/sh"\n')
    with pty.Pty(binary, root, columns=132, rows=50) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"sk")
        marrow.see("sk")
        assert not any("Keymaps" in row for row in marrow.screen.display)
        marrow.send(INSPECT + b"sk")
        marrow.see("Keymaps: Terminal buffer")
        marrow.send(b"Leave Terminal Input for inspection")
        marrow.see("Leave Terminal Input for inspection")
        assert not any("Delete character" in row for row in marrow.screen.display)
        marrow.send(b"\r")
        marrow.see("Ctrl-c: return to Terminal buffer")
        marrow.send(CTRL_C + b"i")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b"i")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"\x15printf 'KE%s\\n' YS-STAY-LITERAL\r")
        marrow.see("KEYS-STAY-LITERAL")
        marrow.send(QUIT)
        marrow.finish()

def project_fixture(root):
    shell = root / "project shell"
    shell.write_text("#!/bin/sh\n"
                     "printf '%s\\t%s\\n' \"$$\" \"$(pwd -P)\" >> \"$SHELL_STARTS\"\n"
                     "PS1='MG> '; export PS1\nexec /bin/sh\n")
    shell.chmod(0o700)
    write_config(root, 'shell = "./project shell"\n')
    tools = root / "tools"
    tools.mkdir()
    git = tools / "git"
    git.write_text("#!/bin/sh\nprintf 'not a git repository\\n' >&2\nexit 128\n")
    git.chmod(0o700)
    starts = root / "shell.starts"
    return starts, {"SHELL_STARTS": str(starts), "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}


def shell_starts(path):
    if not path.exists():
        return []
    return [(int(pid), Path(cwd)) for pid, cwd in
            (line.split("\t", 1) for line in path.read_text().splitlines())]


def project_shell_windows(binary, root):
    repo = root / "project"
    src = repo / "src"
    src.mkdir(parents=True)
    (repo / ".git").mkdir()
    (src / "left.txt").write_text("LEFT-DOC\nleft-position\n")
    (src / "right.txt").write_text("RIGHT-DOC\n")
    (src / "lower.txt").write_text("LOWER-DOC\n")
    (src / "tab.txt").write_text("TAB-DOC\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "project/src/left.txt", columns=150, rows=40) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.send(b"jlmm")
        marrow.see("Bookmarked in slot 1")
        marrow.send(b":vsplit project/src/right.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.send(b":split project/src/lower.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="lower.txt")
        marrow.send(b"mg:qa!\r")  # The launching chord owns the queued tail.
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("MG> ")
        assert len(shell_starts(starts)) == 1
        pid, cwd = shell_starts(starts)[0]
        assert cwd == repo.resolve(), cwd
        assert marrow.screen.cursor.x >= 75 and marrow.screen.cursor.y >= 17
        marrow.see("LEFT-DOC")
        marrow.see("RIGHT-DOC")
        assert all("LOWER-DOC" not in row for row in marrow.screen.display)
        marrow.send(b"printf 'LITERAL-%s/%s/%s\\n' mg ma sk\r")
        marrow.see("LITERAL-mg/ma/sk")
        marrow.send(b"cd src; CHECK=retained; export CHECK; printf 'SPLIT-%s\\n' READY\r")
        marrow.see("SPLIT-READY")

        marrow.send(b"\x1b[104;5u")  # Ctrl-h from Terminal Input
        marrow.status("NORMAL", dirty=False, position="2:2", buffer="left.txt")
        marrow.send(b"iX" + CTRL_C)
        marrow.see("lXeft-position")
        marrow.status("NORMAL", dirty=True, buffer="left.txt")
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.wait(lambda: sum(row.count("SPLIT-READY") for row in marrow.screen.display) == 2,
                    "one running shell drawn in both panes")
        assert marrow.screen.cursor.x < 75 and len(shell_starts(starts)) == 1
        marrow.see("RIGHT-DOC")
        marrow.send(b"pwd -P > cwd.witness; printf 'ENV=%s\\n' \"$CHECK\"\r")
        marrow.see("ENV=retained")
        assert (src / "cwd.witness").read_text().strip() == str(src.resolve())
        marrow.send(QUIT)
        marrow.see("Unsaved changes")
        marrow.see("left.txt")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="project shell")
        marrow.send(b"sk")
        marrow.see("Keymaps: Terminal buffer")
        marrow.send(b"ma")
        marrow.see("Open project bookmark 1 in this window")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="project shell")
        marrow.send(b"ma")
        marrow.status("NORMAL", dirty=True, buffer="left.txt")
        marrow.see("lXeft-position")
        marrow.see("ENV=retained")  # The other pane still displays the shell.
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        assert (src / "left.txt").read_text() == "LEFT-DOC\nlXeft-position\n"
        marrow.send(b"\x17l")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.send(b"iY" + CTRL_C + b":w\r")
        marrow.see("YRIGHT-DOC")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        assert (src / "right.txt").read_text() == "YRIGHT-DOC\n"
        marrow.send(b"\x17h")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")

        marrow.send(b":tabnew project/src/tab.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="tab.txt")
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        assert len(shell_starts(starts)) == 1
        marrow.send(INSPECT + b"gt")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.see("RIGHT-DOC")
        marrow.send(b"gT")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.send(INSPECT + b":usage\r")
        marrow.see("Never used")
        marrow.send(b"u")
        marrow.see("3  Normal mg")
        marrow.see("1  Terminal Normal ma")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, buffer="project shell")
        marrow.send(b"i")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.send(b"\x04")
        marrow.status("NORMAL", dirty=False, buffer="tab.txt")
        marrow.wait(lambda: gone(pid), "clean project shell reaped")
        marrow.send(b"gt")
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.see("LOWER-DOC")
        marrow.see("RIGHT-DOC")
        marrow.send(b":qa\r")
        marrow.finish()
    totals = (root / "state/marrow/usage-blood-v1/counts").read_text()
    assert "3\tNormal mg\n" in totals and "1\tTerminal Normal ma\n" in totals, totals
    assert "1\tTerminal Input <C-h>\n" in totals, totals
    assert b"marrow: usage:" not in marrow.output


def project_shell_tab_close(binary, root):
    (root / "one.txt").write_text("ONE\n")
    (root / "two.txt").write_text("TWO\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "one.txt", columns=120, rows=18) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b"mg")
        marrow.see("MG> ")
        pid, _ = shell_starts(starts)[0]
        marrow.send(b"CHECK=survived; printf 'TAB-%s\\n' READY\r")
        marrow.see("TAB-READY")
        # A hidden job is still held by its tab, not just its visible panes.
        marrow.send(INSPECT + b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b":tabnew two.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("TAB-READY")
        marrow.send(INSPECT + b":bd\r")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        marrow.send(b"gt")
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("MG> ")
        assert len(shell_starts(starts)) == 1 and not gone(pid), shell_starts(starts)
        marrow.send(b"printf 'TAB-%s\\n' \"$CHECK\"\r")
        marrow.see("TAB-survived")
        # Delete the parked document from a different tab. The job still
        # occupies the original window, now with two.txt behind it.
        marrow.send(INSPECT + b"gt")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        marrow.send(b"[b")
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b":bd\r")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        marrow.send(b"gt")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("TAB-survived")
        marrow.send(INSPECT + b":bdelete\r")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        marrow.wait(lambda: gone(pid), "last owning tab closed the project shell")
        marrow.send(b":qa\r")
        marrow.finish()


def project_shell_picker_return(binary, root):
    (root / "base.txt").write_text("BASE\n")
    (root / "parked.txt").write_text("PARKED\nactive line\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "base.txt", columns=130, rows=22) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="base.txt")
        marrow.send(b":vsplit parked.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="parked.txt")
        marrow.send(b"jliX" + CTRL_C)
        marrow.status("NORMAL", dirty=True, buffer="parked.txt", position="2:2")
        marrow.send(b"mg")
        marrow.see("MG> ")
        pid, _ = shell_starts(starts)[0]
        marrow.send(b"\x1b[104;5u")
        marrow.status("NORMAL", dirty=False, buffer="base.txt")
        marrow.send(b"s parked.txt")
        marrow.see("Open Buffers")
        marrow.see("1/3")
        # Ctrl-O chose the document in that pane, not Terminal Input.
        marrow.send(b"\x0f")
        marrow.status("NORMAL", dirty=True, buffer="parked.txt", position="2:2")
        marrow.see("aXctive line")
        assert marrow.screen.cursor.x >= 65 and not gone(pid)
        marrow.send(b"mg")
        marrow.see("MG> ")
        assert len(shell_starts(starts)) == 1
        marrow.send(INSPECT + b":stop\r")
        marrow.status("NORMAL", dirty=True, buffer="parked.txt", position="2:2")
        marrow.wait(lambda: gone(pid), "stopped hidden job")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert (root / "parked.txt").read_bytes() == b"PARKED\nactive line\n"


def open_terminal_buffers(binary, root):
    source = root / "source.txt"
    source.write_text("SOURCE\nparked text\n")
    (root / "other.txt").write_text("OTHER TAB\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, source, columns=150, rows=26) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        marrow.send(b"jliX" + CTRL_C + b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("MG> ")
        first, _ = shell_starts(starts)[0]
        # These are literal bytes in Input, not editor picker bindings.
        marrow.send(b"printf 'WAIT-%s\\n' FOR-INPUT; read -r VALUE; printf 'INPUT=<%s>\\n' \"$VALUE\"\r")
        marrow.see("WAIT-FOR-INPUT")
        marrow.send(b"s :buffers\r")
        marrow.see("INPUT=<s :buffers>")
        marrow.send(b"CHECK=retained; printf 'MY-%s\\n' PRIVATE_SCREEN_23\r")
        marrow.see("MY-PRIVATE_SCREEN_23")
        marrow.send(INSPECT + b":term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 2, "second terminal job")
        second, _ = shell_starts(starts)[1]
        marrow.send(INSPECT + b":hide\r")
        marrow.status("NORMAL", dirty=True, buffer="source.txt", position="2:2")
        row = marrow.screen.display[0]
        assert "source.txt +" in row and "project shell #1" in row and "shell #2" in row, row
        marrow.send(b"s ")
        marrow.see("Open Buffers")
        marrow.see("project shell #1 · hidden · running")
        # A visible document selection is not approval for a job newly
        # selected by filtering in the very same input burst.
        marrow.send(b"#1\r")
        marrow.see("Wait for visible terminal results")
        marrow.absent_for("PRIVATE_SCREEN_23", "CHECK=retained", seconds=0.1)
        marrow.send(b"\t")
        marrow.see("Terminal jobs cannot be marked")
        marrow.send(b"\x11")
        marrow.see("No eligible local file locations to pin")
        marrow.send(CTRL_V)
        marrow.see("Use Enter to show a terminal")
        marrow.send(b"\x0f")
        marrow.see("Terminal is hidden; Enter opens it here")
        marrow.send(b"\rprintf WRONG > leaked\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("MY-PRIVATE_SCREEN_23")
        row = marrow.screen.display[0]
        cells = marrow.screen.buffer[0]
        assert cells[row.index("project shell #1")].bg != cells[row.index("source.txt")].bg
        assert cells[row.index("project shell #1")].bg != cells[row.index("shell #2")].bg
        marrow.send(b"printf 'ENV=%s\\n' \"$CHECK\"\r")
        marrow.see("ENV=retained")
        assert not (root / "leaked").exists()
        marrow.send(INSPECT + b"s ")
        marrow.see("Enter shows this job in the current pane")  # The focused terminal starts selected.
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="project shell")
        marrow.send(b":buffers\rsource.txt")
        marrow.see("Open Buffers")
        marrow.see("pXarked text")  # Preview reads the dirty document, not the shell.
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer="source.txt", position="2:2")
        marrow.send(b"\x1e")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.send(INSPECT + b":tabnew other.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        row = marrow.screen.display[0]
        assert row.startswith(" source.txt +  other.txt ") and "[1] project shell #1 +" in row, row
        marrow.send(b"s #1")
        marrow.see("[1*] project shell #1 · running")
        marrow.send(b"\x0fprintf BAD > leaked\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("ENV=retained")
        assert "[1*]" in marrow.screen.display[0] and not (root / "leaked").exists()
        marrow.send(INSPECT + b"gt")
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        marrow.send(b"s #1")
        marrow.see("[1*] project shell #1 · running")
        marrow.send(b"\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        assert "[2*]" in marrow.screen.display[0]
        marrow.send(INSPECT + b"s #1")
        marrow.see("[1*,2*] project shell #1 · running")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="project shell")
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.send(INSPECT + b"s other.txt")
        marrow.see("[2] other.txt")  # Its only pane is covered by the project shell.
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        marrow.see("OTHER TAB")
        marrow.send(CTRL_SLASH)  # Dismiss the still-visible independent bottom shell.
        marrow.send(b"\x1e")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.send(INSPECT + b":bd\r")
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        assert not gone(first) and not gone(second) and len(shell_starts(starts)) == 3
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.send(INSPECT + b"s bottom")
        marrow.see("Open Buffers")
        marrow.see("No results")  # The bottom job stays outside the picker and tab row.
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="bottom shell")
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        marrow.send(b"s ")
        marrow.see("[1] shell #2 · hidden · running")
        marrow.send(b"\x0b")  # Wrap to the last row, a terminal job.
        marrow.see("Enter shows this job in the current pane")
        marrow.send(b"\x11")  # The unfiltered file pin excludes both jobs.
        marrow.see("Pinned 2 Quickfix entries")
        marrow.status("NORMAL", dirty=False, buffer="[Quickfix List]")
        marrow.send(b":q\r")
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        marrow.send(b":qa\r")
        marrow.see("Unsaved changes")
        marrow.see("source.txt")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert source.read_bytes() == b"SOURCE\nparked text\n"


def terminal_picker_visible_document(binary, root):
    (root / "shared.txt").write_text("VISIBLE LEFT\nright view\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "shared.txt", columns=130, rows=22) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="shared.txt")
        marrow.send(b":vsplit\rjl")
        marrow.status("NORMAL", dirty=False, buffer="shared.txt", position="2:2")
        marrow.send(b":term\r")
        marrow.see("MG> ")
        marrow.send(INSPECT + b"s shared.txt")
        marrow.see("Open Buffers")
        marrow.see("1/2")
        # Prefer the visible left view over the active pane's parked visit.
        marrow.send(b"\x0f")
        marrow.status("NORMAL", dirty=False, buffer="shared.txt", position="1:1")
        assert marrow.screen.cursor.x < 65
        marrow.see("MG> ")
        assert len(shell_starts(starts)) == 1
        marrow.send(b":qa\r")
        marrow.finish()


def terminal_picker_bottom_split(binary, root):
    (root / "source.txt").write_text("SOURCE\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "source.txt", columns=130, rows=26) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.see("MG> ")
        marrow.send(INSPECT + b"s source.txt")
        marrow.see("Open Buffers")
        marrow.send(CTRL_V)
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        assert marrow.screen.cursor.x >= 65
        marrow.see("MG> ")
        assert len(shell_starts(starts)) == 1
        marrow.send(b":qa\r")
        marrow.finish()


def terminal_picker_stale_job(binary, root):
    (root / "source.txt").write_text("SAFE DOCUMENT\n")
    starts, env = project_fixture(root)
    # The fixture has no command interpreter, history, or startup files. A
    # signal makes it leave cleanly while its hidden row is still selected.
    fake_shell = root / "project shell"
    fake_shell.write_text(f"#!{sys.executable}\n" + '''import os
import signal
import sys
signal.signal(signal.SIGUSR1, lambda *_: sys.exit(0))
with open(os.environ["SHELL_STARTS"], "a") as log:
    log.write(f"{os.getpid()}\\t{os.getcwd()}\\n")
assert os.isatty(0) and os.isatty(1)
os.write(1, b"READY\\r\\n")
while True:
    signal.pause()
''')
    with patch.dict(os.environ, env), pty.Pty(binary, root, "source.txt", columns=125, rows=23) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        marrow.send(b":term\r")
        marrow.see("READY")
        pid, _ = shell_starts(starts)[0]
        marrow.send(INSPECT + b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        marrow.send(b"s #1")
        marrow.see("shell #1 · hidden · running")
        marrow.resize(125, 2)
        marrow.status("Fuzzy · INSERT", dirty=False, buffer="source.txt")
        marrow.absent_for("shell #1 · hidden · running", seconds=0.1)
        marrow.send(b"\r")
        marrow.absent_for("TERMINAL INPUT", seconds=0.1)
        marrow.resize(125, 23)
        marrow.see("shell #1 · hidden · running")
        os.kill(pid, signal.SIGUSR1)
        marrow.wait(lambda: gone(pid), "selected hidden shell exited and was reaped")
        marrow.send(b"\riTAIL")
        marrow.see("Terminal job changed; reopen Open Buffers")
        marrow.see("Open Buffers")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        marrow.send(b"sr")
        marrow.see("Results changed; check selection")
        marrow.send(b"\r")
        marrow.absent_for("TERMINAL INPUT", "iTAIL", seconds=0.12)
        marrow.see("Open Buffers")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="source.txt")
        marrow.send(b":qa\r")
        marrow.finish()


def project_shell_lifecycle(binary, root):
    repo = root / "project"
    pin = root / "pinned project"
    other = root / "replacement"
    for directory in (repo, pin, other):
        directory.mkdir()
    (repo / "file.txt").write_text("LOCAL-DOC\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "project/file.txt", columns=150, rows=20) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="file.txt")
        marrow.send(b"mg" + ESC)
        marrow.see("Project shell canceled")
        assert not starts.exists()
        marrow.send(b":project pinned project\r")
        marrow.see("Project pinned:")
        pin.rename(root / "original pin")
        pin.symlink_to(other, target_is_directory=True)
        marrow.send(b"mg")
        marrow.see("Project directory was redirected")
        assert not starts.exists()
        pin.unlink()
        pin.mkdir()
        marrow.send(b"mg")
        marrow.see("Project directory was replaced")
        assert not starts.exists()
        marrow.send(b":project pinned project\r")
        marrow.see("Project pinned:")
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("MG> ")
        pid, cwd = shell_starts(starts)[0]
        assert cwd == pin.resolve()
        marrow.send(b"(while ! test -f gate; do sleep .02; done; printf 'HIDDEN-%s\\n' OK; touch completed) &\r")
        marrow.send(INSPECT + b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="file.txt")
        (pin / "gate").touch()
        marrow.wait(lambda: (pin / "completed").exists(), "hidden project child produced output")
        assert all("HIDDEN-OK" not in row for row in marrow.screen.display)
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("HIDDEN-OK")
        assert len(shell_starts(starts)) == 1
        marrow.send(b"printf 'FAILED-%s\\n' OUTPUT; exit 9\r")
        marrow.status("NORMAL", dirty=False, buffer="exit 9")
        marrow.see("FAILED-OUTPUT")
        marrow.status("NORMAL", dirty=False, buffer="project shell · exit 9 · :restart")
        marrow.resize(36, 16)
        marrow.status("NORMAL", dirty=False, buffer="exit 9 · :restart")
        marrow.resize(26, 16)
        # pyte truncates the previous row immediately on resize. Require
        # Marrow's repainted coordinates, not just the retained exit text.
        marrow.wait(lambda: marrow.screen.display[-1].split()[:3] == ["NORMAL", "exit", "9"]
                    and marrow.screen.display[-1].endswith(":1"), "compact failure status with coordinates")
        assert len(marrow.screen.display[-1].split()) == 4 and ":re" not in marrow.screen.display[-1]
        marrow.resize(150, 20)
        marrow.status("NORMAL", dirty=False, buffer="project shell · exit 9 · :restart")
        marrow.wait(lambda: gone(pid), "failed project child reaped")
        marrow.send(b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="file.txt")
        marrow.send(b"mg")
        marrow.status("NORMAL", dirty=False, buffer="exit 9")
        marrow.see("FAILED-OUTPUT")
        marrow.send(b":restart\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.see("MG> ")
        assert len(shell_starts(starts)) == 2 and shell_starts(starts)[1][1] == pin.resolve()
        project_pid = shell_starts(starts)[1][0]
        marrow.send(INSPECT + b":term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 3, "independent :term child")
        ordinary = shell_starts(starts)[2]
        assert ordinary[1] == root.resolve()
        marrow.send(INSPECT + b":stop\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.wait(lambda: gone(ordinary[0]), ":term child reaped")
        marrow.send(INSPECT + CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 4, "independent bottom child")
        bottom = shell_starts(starts)[3]
        assert bottom[1] == root.resolve()
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        assert not gone(project_pid) and not gone(bottom[0])
        marrow.send(INSPECT + b":stop\r")
        marrow.status("NORMAL", dirty=False, buffer="file.txt")
        marrow.wait(lambda: gone(project_pid), "project :stop reaped its child")

        # A visible Explorer does not override the focused file after unpinning.
        (pin / "tree-marker.txt").write_text("Explorer fixture\n")
        marrow.send(b":exploreleft\r")
        marrow.see("tree-marker.txt")
        marrow.send(b":project!\r")
        marrow.see("Project scope follows the focused document")
        marrow.send(b"\x17l")
        marrow.status("NORMAL", dirty=False, buffer="file.txt")
        marrow.send(b"mg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 5, "file-scoped shell alongside Explorer")
        assert shell_starts(starts)[4][1] == repo.resolve()
        marrow.see("MG> ")  # EOF must reach the interactive shell after it initializes.
        marrow.send(b"\x04")
        marrow.status("NORMAL", dirty=False, buffer="file.txt")
        marrow.send(b":only\rmg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="project shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 6, "file-scoped shell without a checkout")
        assert shell_starts(starts)[5][1] == repo.resolve()
        marrow.send(QUIT)
        marrow.finish()
        assert gone(bottom[0])
    totals = (root / "state/marrow/usage-blood-v1/counts").read_text()
    assert "1\t:restart\n" in totals and b"marrow: usage:" not in marrow.output


def fresh_shell_windows(binary, root):
    (root / "left.txt").write_text("LEFT-PARKED\nleft position\n")
    (root / "right.txt").write_text("RIGHT-EDITABLE\n")
    project = root / "elsewhere"
    project.mkdir()
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "left.txt", columns=150, rows=24) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="left.txt")
        marrow.send(b"jliX" + CTRL_C + b":vsplit right.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.send(b"\x17h:project elsewhere\r")
        marrow.see("Project pinned:")
        marrow.send(b":term\rprintf WRONG > leaked\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.see("MG> ")
        left_pid, left_dir = shell_starts(starts)[0]
        assert left_dir == root.resolve()
        assert marrow.screen.cursor.x < 75
        assert not (root / "leaked").exists()
        marrow.see("RIGHT-EDITABLE")
        marrow.send(b"CHECK=left; printf 'LEFT-%s\\n' READY\r")
        marrow.see("LEFT-READY")
        marrow.send(b"\x1b[108;5u")  # Ctrl-l reaches the right pane, not the shell.
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.send(b"iY" + CTRL_C + b":w\r")
        marrow.see("YRIGHT-EDITABLE")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.send(b":terminal\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 2, "second fresh terminal")
        right_pid, right_dir = shell_starts(starts)[1]
        assert right_dir == left_dir and right_pid != left_pid
        assert marrow.screen.cursor.x >= 75
        marrow.see("LEFT-READY")
        marrow.send(INSPECT + b":restart\r")
        marrow.see("Terminal is still running")
        assert len(shell_starts(starts)) == 2 and not gone(right_pid)
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(b"i")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"printf 'RIGHT-%s\\n' FAILED; exit 7\r")
        marrow.status("NORMAL", dirty=False, buffer="exit 7 · :restart")
        marrow.see("RIGHT-FAILED")
        marrow.send(b":rest\t")
        marrow.wait(lambda: any(":restart" in row for row in marrow.screen.display[:-1]), "completed restart command")
        marrow.send(b"\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 3, "fresh shell restart")
        restarted, cwd = shell_starts(starts)[2]
        assert cwd == left_dir and gone(right_pid)
        marrow.wait(lambda: any("MG> " in row[76:] for row in marrow.screen.display), "restarted shell prompt in the right pane")
        marrow.send(b"exit\r")
        marrow.status("NORMAL", dirty=False, buffer="right.txt")
        marrow.wait(lambda: gone(restarted), "successful shell restored its document")
        marrow.see("YRIGHT-EDITABLE")
        marrow.send(b"\x17h")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"printf 'CHECK=%s\\n' \"$CHECK\"\r")
        marrow.see("CHECK=left")
        marrow.send(INSPECT + b"\x1e")
        marrow.status("NORMAL", dirty=True, buffer="left.txt", position="2:2")
        marrow.see("lXeft position")
        marrow.send(b"\x1e")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(INSPECT + b":stop\r")
        marrow.status("NORMAL", dirty=True, buffer="left.txt", position="2:2")
        marrow.wait(lambda: gone(left_pid), "left child stopped")
        marrow.send(b":tabnew\r:term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.see("MG> ")
        last, _ = shell_starts(starts)[3]
        marrow.send(INSPECT + b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b":tabclose\r")
        marrow.status("NORMAL", dirty=True, buffer="left.txt", position="2:2")
        marrow.wait(lambda: gone(last), "last owning tab closed the hidden fresh shell")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert (root / "right.txt").read_text() == "YRIGHT-EDITABLE\n"
    assert (root / "left.txt").read_text() == "LEFT-PARKED\nleft position\n"


def pane_alternates(binary, root):
    (root / "one.txt").write_text("FIRST-DOC\n")
    (root / "two.txt").write_text("SECOND-DOC\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "one.txt", columns=90, rows=15) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b":term\r")
        marrow.see("MG> ")
        marrow.send(b"printf 'FIRST-%s\\n' JOB\r")
        marrow.see("FIRST-JOB")
        marrow.send(INSPECT + b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b":edit two.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        # A newer file visit supersedes the shell alternate in this pane.
        marrow.send(b"\x1e")
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(b":bp\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.see("FIRST-JOB")
        # Visiting a file directly from the shell makes the job its alternate.
        marrow.send(INSPECT + b":edit two.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="two.txt")
        marrow.send(b"\x1e")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.see("FIRST-JOB")
        marrow.send(INSPECT + b":term\r")
        marrow.wait(lambda: len(shell_starts(starts)) == 2, "second pane job")
        marrow.wait(lambda: not any("FIRST-JOB" in r for r in marrow.screen.display), "new terminal frame")
        marrow.see("MG> ")
        marrow.send(b"printf 'SECOND-%s\\n' JOB\r")
        marrow.see("SECOND-JOB")
        for marker in ("FIRST-JOB", "SECOND-JOB"):
            marrow.send(INSPECT + b"\x1e")
            marrow.see(marker)
            marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(QUIT)
        marrow.finish()
        assert all(gone(pid) for pid, _ in shell_starts(starts))


def bottom_restart(binary, root):
    (root / "one.txt").write_text("UNDER-BOTTOM\n")
    starts, env = project_fixture(root)
    with patch.dict(os.environ, env), pty.Pty(binary, root, "one.txt", columns=130, rows=30) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.see("MG> ")
        old, cwd = shell_starts(starts)[0]
        marrow.send(b"printf 'BOTTOM-%s\\n' FAILED; exit 8\r")
        marrow.status("NORMAL", dirty=False, buffer="exit 8 · :restart")
        marrow.see("BOTTOM-FAILED")
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.send(CTRL_SLASH)
        marrow.status("NORMAL", dirty=False, buffer="exit 8")
        marrow.see("BOTTOM-FAILED")
        marrow.send(b":restart\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.wait(lambda: len(shell_starts(starts)) == 2, "bottom shell relaunched")
        new, again = shell_starts(starts)[1]
        assert cwd == again == root.resolve() and gone(old)
        marrow.see("UNDER-BOTTOM")
        marrow.send(INSPECT + b":restart\r")
        marrow.see("Terminal is still running")
        assert len(shell_starts(starts)) == 2 and not gone(new)
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="bottom shell")
        marrow.send(b":stop\r")
        marrow.status("NORMAL", dirty=False, buffer="one.txt")
        marrow.wait(lambda: gone(new), "restarted bottom child stopped")
        marrow.send(b":qa\r")
        marrow.finish()


def lazygit_windows(binary, root):
    checkout = root / "project"
    sub = checkout / "sub"
    sub.mkdir(parents=True)
    (checkout / ".git").mkdir()  # Scope marker only; no real repository.
    (root / "other.txt").write_text("OTHER-DOCUMENT\n")
    (sub / "work.txt").write_text("WORK-DOCUMENT\n")
    shell_log, env = project_fixture(root)
    tools = root / "tools"
    lazygit = tools / "lazygit"
    rejected = root / "lazygit"
    rejected.write_text("#!/bin/sh\n: > \"$RAN_RELATIVE\"\n")
    rejected.chmod(0o700)
    nonexec = root / "non-executable"
    nonexec.mkdir()
    (nonexec / "lazygit").write_text("not executable\n")
    log = root / "lazygit.starts"
    env.update(PATH=f":.:{nonexec}:{tools}", LAZYGIT_STARTS=str(log), RAN_RELATIVE=str(root / "relative-ran"))
    with patch.dict(os.environ, env), pty.Pty(binary, root, "other.txt", columns=155, rows=36) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="other.txt")
        marrow.send(b":vsplit project/sub/work.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b"skLazyGit")
        marrow.see("Space lg")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b":health lazygit\r")
        marrow.see("Missing lazygit")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b" lg")
        marrow.see("Cannot launch LazyGit")
        marrow.see(":health lazygit")
        marrow.see("gD for Git changes")
        assert not (root / "relative-ran").exists() and not shell_log.exists()
        # The executable refuses argv (including implicit probes), logs cwd and
        # reads across the real child PTY in raw mode so control keys are exact.
        lazygit.write_text(f"#!{sys.executable}\n" + '''import os
import sys
import tty
with open(os.environ["LAZYGIT_STARTS"], "a") as log:
    log.write(f"{os.getpid()}\\t{os.getcwd()}\\n")
assert len(sys.argv) == 1 and os.isatty(0) and os.isatty(1)
tty.setraw(0)
os.write(1, b"LG-READY\\r\\n")
while True:
    key = os.read(0, 1)
    if key in (b"q", b"f"):
        os.write(1, b"LG-RETAINED\\r\\n")
        sys.exit(0 if key == b"q" else 11)
    if not key:
        sys.exit(92)
    os.write(1, f"KEY={key.hex()}\\r\\n".encode())
''')
        lazygit.chmod(0o700)
        marrow.send(b":health lazygit\r")
        marrow.see("Found lazygit")
        assert not log.exists()
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b" lg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="LazyGit")
        marrow.see("LG-READY")
        assert marrow.screen.cursor.x >= 77
        marrow.see("OTHER-DOCUMENT")
        first, cwd = shell_starts(log)[0]
        assert cwd == checkout.resolve() and not shell_log.exists()
        marrow.send(INSPECT + b"s #1")
        marrow.see("LazyGit #1 · running")
        marrow.send(b"\rf")  # The tail must not fail the selected LazyGit job.
        marrow.status("TERMINAL INPUT", dirty=False, buffer="LazyGit")
        marrow.send(b"\x1b[13;1:2u")  # Held picker Enter is not a child Enter.
        marrow.absent_for("KEY=0d", "exit 11", seconds=0.1)
        marrow.send(b"\x1b[104;5u\x1b[106;5u\x1b[107;5u\x1b[108;5u")
        for key in ("08", "0a", "0b", "0c"):
            marrow.see(f"KEY={key}")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, buffer="LazyGit · exited")
        marrow.see("LG-RETAINED")
        marrow.wait(lambda: gone(first), "clean LazyGit child reaped without losing its screen")
        marrow.send(b"s #1")
        marrow.see("LazyGit #1 · exited")
        marrow.send(b"\x0f")
        marrow.status("NORMAL", dirty=False, buffer="LazyGit · exited")
        marrow.send(b"\x1e")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b"\x1e")
        marrow.status("NORMAL", dirty=False, buffer="LazyGit · exited")
        marrow.see("LG-RETAINED")
        marrow.send(b" lg")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="LazyGit")
        marrow.see("LG-READY")
        second, again = shell_starts(log)[1]
        assert second != first and again == cwd
        marrow.send(INSPECT + b":bp\r")
        marrow.status("NORMAL", dirty=False, buffer="LazyGit · exited")
        marrow.see("LG-RETAINED")
        marrow.send(b":bn\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="LazyGit")
        marrow.send(b"f")
        marrow.status("NORMAL", dirty=False, buffer="exit 11 · :restart")
        marrow.see("LG-RETAINED")
        marrow.send(b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b":buffers\r#2")
        marrow.see("LazyGit #2 · failed")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False, buffer="exit 11 · :restart")
        marrow.see("LG-RETAINED")
        marrow.send(b":hide\r")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b":project .\r")
        marrow.see("Project pinned:")
        marrow.send(b"\x1e:restart\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="LazyGit")
        marrow.see("LG-READY")
        third, restarted = shell_starts(log)[2]
        assert restarted == cwd and gone(second)
        marrow.send(INSPECT + b":tabnew\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b":bp\r")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        assert not any("LG-READY" in row for row in marrow.screen.display) and not gone(third)
        marrow.send(b"gT")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="LazyGit")
        marrow.send(INSPECT + b":bd\r")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.wait(lambda: gone(third), "closing the last membership stopped LazyGit")
        marrow.send(b"2]b")  # Cross the scratch from the other tab to reach the job.
        marrow.status("NORMAL", dirty=False, buffer="LazyGit · exited")
        marrow.see("LG-RETAINED")
        marrow.send(b":stop\r")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b":usage\r")
        marrow.see("Never used")
        marrow.send(b"u")
        marrow.see("2  Normal <Space>lg")
        marrow.see("1  Terminal Normal <Space>lg")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, buffer="work.txt")
        marrow.send(b":qa\r")
        marrow.finish()
    assert not (root / "relative-ran").exists()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    cases = (invalid_config, nonexistent_shell, shell_lifecycle, live_terminal_inspection, terminal_repaint,
             hidden_exit, normal_paste,
             contextual_keymaps_terminal, project_shell_windows, project_shell_lifecycle,
             project_shell_tab_close, project_shell_picker_return, open_terminal_buffers,
             terminal_picker_visible_document, terminal_picker_bottom_split, terminal_picker_stale_job,
             fresh_shell_windows, pane_alternates, bottom_restart, lazygit_windows)
    parser.add_argument("--case", action="append", choices=[case.__name__ for case in cases])
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-shell-pty-") as directory:
        for case in cases:
            if args.case and case.__name__ not in args.case:
                continue
            with pty.isolated_case(Path(directory), case.__name__) as root:
                env = {"ENV": "", "BASH_ENV": "", "LC_ALL": "C", "HISTFILE": str(root / "shell-history")}
                with patch.dict(os.environ, env):
                    case(binary, root)
    print("Blood Marrow embedded shell, paste, resize, and shutdown PTY checks passed")


if __name__ == "__main__":
    main()
