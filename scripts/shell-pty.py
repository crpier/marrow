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
        marrow.see("Unsaved changes in 1 buffer(s)")
        marrow.status("NORMAL", dirty=False, buffer="shell")
        marrow.send(paste(b"i:qa!\n"))  # Neither shell keystrokes nor Ex commands.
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-shell-pty-") as directory:
        for case in (invalid_config, nonexistent_shell, shell_lifecycle, hidden_exit, normal_paste):
            with pty.isolated_case(Path(directory), case.__name__) as root:
                env = {"ENV": "", "BASH_ENV": "", "LC_ALL": "C", "HISTFILE": str(root / "shell-history")}
                with patch.dict(os.environ, env):
                    case(binary, root)
    print("Blood Marrow embedded shell, paste, resize, and shutdown PTY checks passed")


if __name__ == "__main__":
    main()
