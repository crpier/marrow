#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run with: uv run --no-project scripts/interactive-pty.py .blood/marrow

The assertions use an emulated screen, not Ghostty. Run on a POSIX host.
"""

import argparse
from contextlib import contextmanager
import errno
import fcntl
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import tempfile
import termios
import time
from unittest.mock import patch

import pyte


@contextmanager
def isolated_case(parent, name):
    """Use private user directories for one scenario, including its restarts."""
    root = parent / name
    root.mkdir(mode=0o700)
    dirs = {"HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_STATE_HOME": "state",
            "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache", "XDG_RUNTIME_DIR": "runtime",
            "TMPDIR": "tmp"}
    for key, directory in dirs.items():
        if key != "XDG_STATE_HOME":  # Let Marrow create its state root on first use.
            (root / directory).mkdir(mode=0o700)
    with patch.dict(os.environ, {key: str(root / directory) for key, directory in dirs.items()}):
        yield root


class Pty:
    def __init__(self, binary, cwd, *args, columns=58, rows=8):
        self.master, self.slave = os.openpty()
        self.original = termios.tcgetattr(self.slave)
        self.screen = pyte.Screen(columns, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.output = bytearray()
        self.resize(columns, rows)
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
        for name in ("NO_COLOR", "TERM_PROGRAM", "TMUX", "STY"):
            env.pop(name, None)

        def controlling_terminal():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        try:
            self.child = subprocess.Popen(
                [binary, *args], cwd=cwd, env=env, preexec_fn=controlling_terminal,
                stdin=self.slave, stdout=self.slave, stderr=self.slave,
            )
        except BaseException:
            os.close(self.master)
            os.close(self.slave)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait(timeout=5)
        os.close(self.master)
        os.close(self.slave)

    def resize(self, columns, rows):
        self.screen.resize(lines=rows, columns=columns)
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))

    def send(self, keys):
        assert os.write(self.master, keys) == len(keys)

    def read(self, timeout=0.05):
        if not select.select([self.master], [], [], timeout)[0]:
            return
        try:
            chunk = os.read(self.master, 65536)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            return
        self.output.extend(chunk)
        self.stream.feed(chunk)

    def wait(self, predicate, description):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if predicate():
                return
            if self.child.poll() is not None:
                break
            self.read()
        raise AssertionError(f"missing {description}: {self.screen.display!r}; {self.output[-512:]!r}")

    def see(self, text):
        self.wait(lambda: any(text in row for row in self.screen.display), repr(text))

    def status(self, mode, *, dirty, position=None, buffer=None):
        def matches():
            status = self.screen.display[-1]
            return (status.startswith(f" {mode} ") and ("[+]" in status) == dirty
                    and (position is None or status.endswith(f" {position}"))
                    and (buffer is None or buffer in status))

        self.wait(matches, f"{mode} status, dirty={dirty}, position={position}, buffer={buffer}")

    def cursor_on(self, glyph):
        def matches():
            cursor = self.screen.cursor
            return not cursor.hidden and self.screen.buffer[cursor.y][cursor.x].data == glyph

        self.wait(matches, f"visible terminal caret on {glyph!r}")

    def finish(self, expected=0):
        deadline = time.monotonic() + 5
        while self.child.poll() is None and time.monotonic() < deadline:
            self.read()
        self.read(0.1)
        assert self.child.poll() == expected, self.output[-1024:]
        if os.uname().sysname != "Darwin":  # A session-leader exit revokes Darwin's slave.
            assert termios.tcgetattr(self.slave) == self.original, "termios not restored"
        for sequence in (b"\x1b[?1049l", b"\x1b[?2004l", b"\x1b[0 q", b"\x1b[?25h"):
            assert sequence in self.output, (sequence, self.output[-1024:])


ORIGINAL = ("one\r\n\t界x\r\nbad\x1b]52;c;DANGEROUS\x07\u009bhidden\r\nend\r\nbottom\r\n"
            "123456789012345TAIL界z").encode()


def frame_and_resize(binary, root):
    (root / "open.txt").write_bytes(ORIGINAL)
    with Pty(binary, root, "open.txt", columns=24, rows=7) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        assert marrow.screen.display[0].startswith("1 one")
        assert marrow.screen.buffer[0][0].fg == "b7bdf8"
        assert marrow.screen.buffer[1][0].fg == "494d64"
        assert marrow.screen.display[1].startswith("1   界x")
        assert b"\x1b]52;c;DANGEROUS" not in marrow.output
        assert b"\xc2\x9bhidden" not in marrow.output
        assert b"\x1b[?2004h" in marrow.output
        assert b"\x1b[2 q" in marrow.output
        assert not termios.tcgetattr(marrow.slave)[3] & termios.ICANON

        # A normal-mode paste containing quit and Enter cannot drive commands.
        marrow.send(b"\x1b[200~:q!\r\x1b[201~jjjjj$")
        marrow.status("NORMAL", dirty=False, position="6:22")
        marrow.resize(14, 4)
        marrow.wait(lambda: marrow.screen.display[2].startswith("6 ")
                 and marrow.screen.display[2].endswith("TAIL界z")
                 and (marrow.screen.cursor.x, marrow.screen.cursor.y) == (13, 2),
                 "scrolled caret after SIGWINCH")
        marrow.resize(58, 8)
        marrow.status("NORMAL", dirty=False, position="6:22")
        assert marrow.screen.display[5].startswith("6 123456789012345TAIL界z")
        marrow.send(b":q\r")
        marrow.finish()


def scratch_and_discard(binary, root):
    target = root / "notes with spaces.txt"
    with Pty(binary, root) as marrow:
        marrow.see("NORMAL [No Name]")
        marrow.send(b"i")
        marrow.status("INSERT", dirty=False, position="1:1")
        assert b"\x1b[6 q" in marrow.output
        marrow.send(b"\x1b[200~draft")
        marrow.read(0.1)
        assert all("draft" not in row for row in marrow.screen.display)
        marrow.send(b"\n:q!\x1b[201~")
        marrow.status("INSERT", dirty=True, position="2:4")
        assert marrow.screen.display[1].startswith("2 :q!")
        marrow.send(b"\x1b[200~\xff\x1b[201~")
        marrow.see("Paste is not UTF-8")

        marrow.send(b"\x13")  # First save offers a path, even in Insert.
        marrow.see(":w ")
        marrow.send(b"\x1b")
        marrow.status("COMMAND · NORMAL", dirty=True, position="2:4")  # Document still Insert.
        marrow.see(":w ")
        marrow.send(b"\x1b")
        marrow.status("INSERT", dirty=True, position="2:4")
        marrow.send(b"\x1b")
        marrow.status("NORMAL", dirty=True, position="2:3")
        marrow.send(b":q\r")
        marrow.see("Unsaved changes")
        marrow.send(b":w\r")
        marrow.see(":w ")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, position="2:3")
        marrow.send(b":w notes with spaces.txt\r")
        marrow.see("Wrote")
        marrow.status("NORMAL", dirty=False, position="2:3")
        assert target.read_bytes() == b"draft\n:q!"
        marrow.send(b"A?")
        marrow.status("INSERT", dirty=True, position="2:5")
        marrow.send(b"\x1b")
        marrow.status("NORMAL", dirty=True, position="2:4")
        marrow.send(b":q!\r")
        marrow.finish()
        assert target.read_bytes() == b"draft\n:q!"


def save_and_quit(binary, root):
    source = root / "open.txt"
    source.write_bytes(ORIGINAL)
    with Pty(binary, root, source) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"i+")
        marrow.status("INSERT", dirty=True, position="1:2")
        marrow.send(b"\x1b[115;5u")  # CSI-u Ctrl-s, without requiring the terminal to answer a probe.
        marrow.see("Wrote")
        marrow.status("INSERT", dirty=False, position="1:2")
        assert source.read_bytes() == b"+" + ORIGINAL
        marrow.send(b"!\x1b")
        marrow.status("NORMAL", dirty=True, position="1:2")
        marrow.send(b":wq missing/out.txt\r")
        marrow.see("Save failed")
        assert source.read_bytes() == b"+" + ORIGINAL
        assert not (root / "missing" / "out.txt").exists()
        marrow.send(b":wq\r")
        marrow.finish()
        assert source.read_bytes() == b"+!" + ORIGINAL


def switch_buffers(binary, root):
    left = root / "left.txt"
    right = root / "right file.txt"
    left.write_bytes(b"first\nsecond")
    right.write_bytes(b"other\nline")
    (root / "alias.txt").symlink_to(left.name)
    with Pty(binary, root, left.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1", buffer=left.name)
        marrow.send(b"jA!\x1b")
        marrow.status("NORMAL", dirty=True, position="2:7", buffer=left.name)
        marrow.send(b":edit right file.txt\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer=right.name)
        marrow.send(b"lli+\x1b")
        marrow.status("NORMAL", dirty=True, position="1:3", buffer=right.name)
        marrow.send(b":e ./alias.txt\r")
        marrow.status("NORMAL", dirty=True, position="2:7", buffer=left.name)
        marrow.see("second!")
        marrow.send(b"\x1e")  # Legacy Ctrl-^.
        marrow.status("NORMAL", dirty=True, position="1:3", buffer=right.name)
        marrow.send(b"\x1b[54;5u")  # CSI-u Ctrl-6.
        marrow.status("NORMAL", dirty=True, position="2:7", buffer=left.name)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="2:1", buffer=left.name)
        marrow.send(b":bn\r")
        marrow.status("NORMAL", dirty=True, position="1:3", buffer=right.name)
        marrow.send(b":bp\r")
        marrow.status("NORMAL", dirty=False, position="2:1", buffer=left.name)
        marrow.send(b":qa!\r")
        marrow.finish()
        assert left.read_bytes() == b"first\nsecond" and right.read_bytes() == b"other\nline"


def reload_and_close_buffer(binary, root):
    source = root / "reload.txt"
    source.write_bytes(b"old\ntext")
    with Pty(binary, root, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b":e reload.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b":bn\rjA!\x1b")  # The initial empty placeholder is not in the cycle.
        marrow.status("NORMAL", dirty=True, position="2:5", buffer=source.name)
        source.write_bytes(b"\xff\xfe")
        marrow.send(b":e\r")
        marrow.see("Unsaved changes; use :e!")
        marrow.send(b":e!\r")
        marrow.see("not valid UTF-8")
        marrow.status("NORMAL", dirty=True, position="2:5", buffer=source.name)
        source.unlink()
        marrow.send(b":e!\r")
        marrow.see("Reload failed")
        marrow.see("text!")
        source.write_bytes(b"replacement")
        marrow.send(b":edit!\r")
        marrow.see("Reloaded from disk")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer=source.name)
        marrow.send(b"ul")  # Old undo must not restore anything; move to get a new frame.
        marrow.status("NORMAL", dirty=False, position="1:2", buffer=source.name)
        marrow.see("replacement")
        marrow.send(b"i+\x1b")
        marrow.status("NORMAL", dirty=True, position="1:2", buffer=source.name)
        marrow.send(b":enew\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer="[No Name]")
        marrow.send(b":bp\r")
        marrow.status("NORMAL", dirty=True, position="1:2", buffer=source.name)
        marrow.send(b":bd\r")
        marrow.see("Unsaved changes; use :w or :bd!")
        marrow.send(b":bd!\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer="[No Name]")
        marrow.send(b":bd\r:e ./reload.txt\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer=source.name)
        marrow.see("replacement")
        marrow.send(b":qa\r")
        marrow.finish()
        assert source.read_bytes() == b"replacement"


def save_all_and_quit(binary, root):
    first = root / "first.txt"
    second = root / "second.txt"
    copy = root / "copy.txt"
    unnamed = root / "named scratch.txt"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    with Pty(binary, root, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b"idraft\x1b")
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.send(b":e first.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=first.name)
        marrow.send(b"i+\x1b")
        marrow.status("NORMAL", dirty=True, buffer=first.name)
        marrow.send(b":e second.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=second.name)
        marrow.send(b"i!\x1b")
        marrow.status("NORMAL", dirty=True, buffer=second.name)
        marrow.send(b":bp\r")
        marrow.status("NORMAL", dirty=True, buffer=first.name)
        marrow.send(b":wq copy.txt\r")
        marrow.see("Copy written; original buffer unchanged")
        assert first.read_bytes() == b"first" and copy.read_bytes() == b"+first"
        marrow.send(b":wq second.txt\r")
        marrow.see("Destination is another open buffer")
        assert second.read_bytes() == b"second"
        marrow.send(b":wq\r")
        marrow.see("Unsaved changes in 2 buffer(s)")
        assert first.read_bytes() == b"+first"
        marrow.send(b":")
        marrow.status("COMMAND · INSERT", dirty=False, buffer=first.name)
        cursor = marrow.screen.cursor
        assert not cursor.hidden and marrow.screen.buffer[cursor.y][cursor.x - 1].data == ":"
        marrow.send(b"qa\r")
        marrow.see("Unsaved changes in 2 buffer(s)")
        # Clean named buffers must not be rewritten; external changes are harmless here.
        first.write_bytes(b"external")
        marrow.send(b":wa\r")
        marrow.see("Wrote 1; 1 unsaved: No file name")
        assert first.read_bytes() == b"external" and second.read_bytes() == b"!second"
        marrow.send(b":q\r")
        marrow.see("Unsaved changes in 1 buffer(s)")
        marrow.send(b":bp\r")
        marrow.status("NORMAL", dirty=True, position="1:5", buffer="[No Name]")
        marrow.send(b":wq named scratch.txt\r")
        marrow.finish()
        assert unnamed.read_bytes() == b"draft"


def resume_caret(binary, root):
    name = "resume.txt"
    original = "start\r\na界!tail\r\nend".encode()
    (root / name).write_bytes(original)
    with Pty(binary, root, name) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"j2l")
        marrow.status("NORMAL", dirty=False, position="2:4")
        marrow.cursor_on("!")
        marrow.send(b":qa\r")  # The file was never written.
        marrow.finish()

    with Pty(binary, root, name) as marrow:
        marrow.status("NORMAL", dirty=False, position="2:4")
        marrow.cursor_on("!")
        marrow.send(b":qa\r")
        marrow.finish()

    with Pty(binary, root) as marrow:
        marrow.see("NORMAL [No Name]")
        marrow.send(b":e resume.txt\r")
        marrow.status("NORMAL", dirty=False, position="2:4", buffer=name)
        marrow.cursor_on("!")
        marrow.send(b":qa\r")
        marrow.finish()
    assert (root / name).read_bytes() == original


def signal_restore(binary, root):
    with Pty(binary, root) as marrow:
        marrow.see("NORMAL [No Name]")
        marrow.child.send_signal(signal.SIGTERM)
        marrow.finish(-signal.SIGTERM)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("binary", type=lambda path: Path(path).resolve())
    binary = args.parse_args().binary
    for command in [["--replay", "iRust <Esc>"], ["iRust <Esc>"]]:
        result = subprocess.run([binary, *command], input=b"hello", capture_output=True, check=True, timeout=5)
        assert result.stdout == b"Rust hello" and not result.stderr, result
    with tempfile.TemporaryDirectory(prefix="marrow-blood-pty-") as temp:
        cases = (frame_and_resize, scratch_and_discard, save_and_quit, switch_buffers,
                 reload_and_close_buffer, save_all_and_quit, resume_caret, signal_restore)
        for case in cases:
            with isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Marrow interactive PTY checks passed")


if __name__ == "__main__":
    main()
