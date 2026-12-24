#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run with: uv run --no-project blood/shell-pty.py blood/.blood/den"""

import argparse
import importlib.util
import os
from pathlib import Path
import tempfile
import termios
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)

CTRL_C = b"\x03"
CTRL_V = b"\x16"
CTRL_SLASH = b"\x1b[47;5u"
CTRL_UNDERSCORE = b"\x1f"
INSPECT = b"\x1c\x0e"
QUIT = b"\x1c\x11"
ESC = b"\x1b"
PROMPT = "DEN-SH> "


def paste(payload):
    return b"\x1b[200~" + payload + b"\x1b[201~"


def gone(pid, *, orphan=False):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    if not orphan:
        return False
    # Den can reap the shell, but not an orphaned grandchild. A dead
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
    config = root / "config" / "den" / "config.toml"
    config.parent.mkdir(exist_ok=True)
    config.write_text(content)


def invalid_config(binary, root):
    write_config(root, "shell = 42\n")
    with pty.Pty(binary, root) as den:
        assert den.child.wait(timeout=5) == 1
        den.read()
        assert b"config.toml" in den.output and b"shell must be a string" in den.output
        assert b"\x1b[?1049h" not in den.output
        if os.uname().sysname != "Darwin":
            assert termios.tcgetattr(den.slave) == den.original


def nonexistent_shell(binary, root):
    write_config(root, 'shell = "./nonexistent"\n')
    with pty.Pty(binary, root, columns=100) as den:
        den.status("NORMAL", dirty=False)
        den.send(b":term\r")
        den.see("is not executable or was not found")
        den.status("NORMAL", dirty=False)
        den.send(b":q\r")
        den.finish()


def shell_lifecycle(binary, root):
    shell = root / "test shell"
    shell.write_text(f"#!/bin/sh\nprintf 'CONFIGURED-SHELL\\n'\nPS1='{PROMPT}'\nexport PS1\nexec /bin/sh\n")
    shell.chmod(0o700)
    write_config(root, 'shell = "./test shell"\n')
    (root / "left.txt").write_text("first witness\nsecond witness\nthird witness\n")
    (root / "right.txt").write_text("other document\n")
    with pty.Pty(binary, root, "left.txt", columns=100, rows=12) as den:
        den.status("NORMAL", dirty=False, position="1:1", buffer="left.txt")
        den.send(b"jliX" + CTRL_C)
        den.status("NORMAL", dirty=True, position="2:2")
        den.send(b":e right.txt\r")
        den.status("NORMAL", dirty=False, position="1:1", buffer="right.txt")

        # A real, configured POSIX child with a PTY of its own.
        den.send(CTRL_SLASH)
        den.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        den.see("CONFIGURED-SHELL")
        den.see(PROMPT)
        den.send(b"printf '\\033[5 q'\r")
        den.wait(lambda: b"\x1b[5 q" in den.output, "program's blinking bar cursor")
        assert any("other document" in row for row in den.screen.display[:8])
        assert all(PROMPT not in row for row in den.screen.display[:8])
        den.send(b"printf '%s\\n' \"$$\" > bottom.pid; CHECK=retained; stty size\r")
        den.see("3 100")
        pid = int((root / "bottom.pid").read_text())
        assert not gone(pid)

        # Resize the outer screen and verify the child gets the new pane size.
        den.resize(96, 17)
        den.wait(lambda: any(PROMPT in r for r in den.screen.display[11:-1]), "resized bottom shell")
        den.send(b"stty size\r")
        den.see("5 96")
        den.send(b"(while ! test -f show-output; do sleep .02; done; "
                 b"printf '%s-%s\\n' HIDDEN JOB; touch output-done) &\r")
        den.send(CTRL_UNDERSCORE)
        den.status("NORMAL", dirty=False, buffer="right.txt")
        assert not any(PROMPT in row for row in den.screen.display)
        (root / "show-output").touch()
        den.wait(lambda: (root / "output-done").exists(), "background job completed while hidden")
        den.send(CTRL_UNDERSCORE)
        den.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        den.see("HIDDEN-JOB")
        den.send(b"printf 'VALUE=%s\\n' \"$CHECK\"\r")
        den.see("VALUE=retained")

        # Neither the pasted newline nor queued confirmation/commands can run
        # while the confirmation is being presented.
        blocked = b"printf bad > unconfirmed\n"
        den.send(paste(blocked) + b"y\r")
        den.see("Send multiline paste")
        den.status("PASTE", dirty=False)
        assert not (root / "unconfirmed").exists()
        den.send(CTRL_C)
        den.see("Terminal paste canceled")
        assert not (root / "unconfirmed").exists()
        den.send(paste(b"printf approved > confirmed\n"))
        den.see("Send multiline paste")
        den.send(b"y")
        den.status("TERMINAL INPUT", dirty=False)
        # Readline's bracketed paste inserts text into the prompt; it does not
        # run it until Enter. A minimal /bin/sh may have already run it.
        den.send(b"\r")
        den.wait(lambda: (root / "confirmed").is_file() and (root / "confirmed").stat().st_size != 0,
                 "approved multiline paste")
        assert (root / "confirmed").read_text() == "approved"

        # Clean exit, no key needed to observe automatic closure or reaping.
        den.send(b"\x04")
        den.status("NORMAL", dirty=False, buffer="right.txt")
        den.wait(lambda: gone(pid), "bottom child reaped")
        den.send(b"\x1e")
        den.status("NORMAL", dirty=True, position="2:2", buffer="left.txt")
        den.see("sXecond witness")

        den.send(b":terminal\r")
        den.status("TERMINAL INPUT", dirty=False, buffer="shell")
        den.send(b"printf '%s-%s\\n' FULL LIVE; printf '%s\\n' \"$$\" > full.pid\r")
        den.see("FULL-LIVE")
        full_pid = int((root / "full.pid").read_text())
        den.send(QUIT)  # Unsaved document behind the shell still blocks quitting.
        den.see("Unsaved changes in 1 buffer(s)")
        den.status("NORMAL", dirty=False, buffer="shell")
        den.send(paste(b"i:qa!\n"))  # Neither shell keystrokes nor Ex commands.
        den.send(b":hide\r")
        den.status("NORMAL", dirty=True, position="2:2", buffer="left.txt")
        assert not gone(full_pid)
        den.send(b"\x1e")
        den.status("TERMINAL INPUT", dirty=False, buffer="shell")
        den.send(CTRL_SLASH)
        den.status("NORMAL", dirty=False, buffer="shell")
        den.see("FULL-LIVE")
        den.send(b"i")
        den.status("TERMINAL INPUT", dirty=False, buffer="shell")
        den.send(INSPECT + b":stop\r")
        den.status("NORMAL", dirty=True, buffer="left.txt")
        den.wait(lambda: gone(full_pid), ":stop reaped the full shell")

        den.send(b":term\r")
        den.status("TERMINAL INPUT", dirty=False, buffer="shell")
        den.send(b"printf '\\033[38;2;230;25;46m%s-%s\\033[0m\\n' RETAIN OUTPUT; exit 7\r")
        den.see("Terminal exited with status 7")
        den.status("NORMAL", dirty=False, buffer="exit 7")
        den.see("RETAIN-OUTPUT")
        assert any(
            "RETAIN-OUTPUT" in row and den.screen.buffer[y][row.index("RETAIN-OUTPUT")].fg == "e6192e"
            for y, row in enumerate(den.screen.display)
        )
        den.send(b"i")
        den.status("NORMAL", dirty=False, buffer="exit 7")
        den.send(b":bd\r")
        den.status("NORMAL", dirty=True, buffer="left.txt")
        den.send(b":w\r")
        den.status("NORMAL", dirty=False, buffer="left.txt")

        # Hide one running child and quit with a different child running a
        # foreground job. Both children and the foreground job must stop.
        den.send(CTRL_SLASH)
        den.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        den.send(b"printf '%s\\n' \"$$\" > hidden.pid; printf '%s-%s\\n' HIDE READY\r")
        den.see("HIDE-READY")
        hidden_pid = int((root / "hidden.pid").read_text())
        den.send(CTRL_SLASH)
        den.status("NORMAL", dirty=False, buffer="left.txt")
        den.send(b":term\r")
        den.status("TERMINAL INPUT", dirty=False, buffer="shell")
        den.send(b"printf '%s\\n' \"$$\" > quit.pid; /bin/sh -c 'echo $$ > foreground.pid; exec sleep 30'\r")
        foreground = root / "foreground.pid"
        den.wait(lambda: foreground.exists() and foreground.stat().st_size != 0, "running foreground job")
        pids = (hidden_pid, int((root / "quit.pid").read_text()), int(foreground.read_text()))
        assert all(not gone(child) for child in pids)
        den.send(QUIT)
        den.finish()
        deadline = time.monotonic() + 5
        while True:
            running = [child for child in pids if not gone(child, orphan=child == pids[-1])]
            if not running:
                break
            assert time.monotonic() < deadline, f"still running after Den quit: {running}"
            time.sleep(.02)


def hidden_exit(binary, root):
    write_config(root, 'shell = "/bin/sh"\n')
    (root / "left.txt").write_text("document\n")
    with pty.Pty(binary, root, "left.txt", columns=120) as den:
        den.status("NORMAL", dirty=False)
        den.send(CTRL_SLASH)
        den.status("TERMINAL INPUT", dirty=False)
        den.send(b"printf '%s-%s\\n' EXIT READY; while ! test -f exit-gate; do sleep .02; done; exit 4\r")
        den.see("EXIT-READY")
        den.send(CTRL_SLASH)
        den.status("NORMAL", dirty=False, buffer="left.txt")
        (root / "exit-gate").touch()
        den.see("Terminal exited with status 4")
        den.status("NORMAL", dirty=False, buffer="left.txt")
        den.send(CTRL_SLASH)
        den.status("NORMAL", dirty=False, buffer="exit 4")
        den.send(b"kk")
        den.see("EXIT-READY")
        den.send(b":stop\r")
        den.status("NORMAL", dirty=False, buffer="left.txt")
        den.send(b":qa\r")
        den.finish()


def normal_paste(binary, root):
    path = root / "replace-grapheme.txt"
    path.write_text("abc\n")
    with pty.Pty(binary, root, path.name, columns=100) as den:
        den.status("NORMAL", dirty=False)
        den.send(paste(b"dd:qa!\n"))
        den.send(b"r" + paste(b"dd"))
        den.see("Replace needs one complete grapheme")
        den.status("NORMAL", dirty=False)
        den.send(b"r" + paste(b"\xff"))
        den.see("Paste is not UTF-8")
        den.status("NORMAL", dirty=False)
        den.send(CTRL_V)
        den.status("VISUAL BLOCK", dirty=False)
        den.send(CTRL_C)
        den.status("NORMAL", dirty=False)
        den.send(b"r" + paste("e\u0301".encode()) + b":w\r")
        den.see("Wrote")
        assert path.read_text() == "e\u0301bc\n"
        den.send(b":qa\r")
        den.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-shell-pty-") as directory:
        for case in (invalid_config, nonexistent_shell, shell_lifecycle, hidden_exit, normal_paste):
            with pty.isolated_case(Path(directory), case.__name__) as root:
                env = {"ENV": "", "BASH_ENV": "", "LC_ALL": "C", "HISTFILE": str(root / "shell-history")}
                with patch.dict(os.environ, env):
                    case(binary, root)
    print("Blood Den embedded shell, paste, resize, and shutdown PTY checks passed")


if __name__ == "__main__":
    main()
