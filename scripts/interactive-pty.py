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
import json
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
from unittest.mock import patch

from pty_screen import screen_and_stream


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
    def __init__(self, binary, cwd, *args, columns=58, rows=8, term_program=None):
        self.master, self.slave = os.openpty()
        self.original = termios.tcgetattr(self.slave)
        self.screen, self.stream = screen_and_stream(columns, rows)
        self.output = bytearray()
        self.resize(columns, rows)
        env = {**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"}
        for name in ("NO_COLOR", "TERM_PROGRAM", "TMUX", "STY"):
            env.pop(name, None)
        if term_program:
            env.update(TERM_PROGRAM=term_program, TERM=f"xterm-{term_program}")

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

    def absent_for(self, *texts, seconds=0.65):
        deadline = time.monotonic() + seconds
        while True:
            assert not any(text in row for text in texts for row in self.screen.display), self.screen.display
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self.read(min(0.05, remaining))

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
        marrow.see("s Save · d Discard")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, position="2:3")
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


def shortcut_discovery(binary, root):
    hint = "sk  Find a shortcut"
    with Pty(binary, root) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1", buffer="[No Name]")
        marrow.see(hint)
        mid = (marrow.screen.lines - 1) // 2
        x = (marrow.screen.columns - len(hint)) // 2
        assert marrow.screen.display[mid][x:x + len(hint)] == hint
        assert marrow.screen.buffer[mid][x].fg == "939ab7"
        start = (marrow.screen.cursor.x, marrow.screen.cursor.y)
        marrow.send(b"h")  # First input need not edit or move.
        marrow.wait(lambda: hint not in marrow.screen.display[mid], "first input clears scratch hint")
        marrow.status("NORMAL", dirty=False, position="1:1")
        assert (marrow.screen.cursor.x, marrow.screen.cursor.y) == start
        marrow.send(b":q\r")
        marrow.finish()

    search_tip = "sk  Search contextual keymaps"
    changed_tip = "sgc  Search changed files"
    zoom_tip = "zz  Center caret line"
    origin = root / "plain.py"
    original = ("界" + "x" * 99 + "\n" + "row\n" * 40).encode()
    origin.write_bytes(original)
    with Pty(binary, root, origin, columns=100, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.cursor_on("界")
        assert all(hint not in row for row in marrow.screen.display)
        start = time.monotonic()
        marrow.send(b"s")
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" s 1:1"), "s showcmd")
        if time.monotonic() - start < 0.49:
            assert all(search_tip not in row for row in marrow.screen.display)
        marrow.see(search_tip)  # No further input to wake the event loop.
        marrow.see("sf  Search Git files")
        assert marrow.screen.display[-1].endswith(" s 1:1")
        marrow.cursor_on("界")
        start = time.monotonic()
        marrow.send(b"g")
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" sg 1:1"), "sg showcmd")
        assert all(search_tip not in row for row in marrow.screen.display)
        if time.monotonic() - start < 0.49:
            assert all(changed_tip not in row for row in marrow.screen.display)
        marrow.see(changed_tip)
        marrow.send(b"\x1b")
        marrow.wait(lambda: not marrow.screen.display[-1].endswith(" sg 1:1") and
                    all(changed_tip not in row for row in marrow.screen.display), "Esc clears sg")
        marrow.absent_for(changed_tip)

        for chord, label, tip in ((b"g", "g", "gg  First line"), (b" ", "<20>", "Space y  Copy"),
                                   (b"\x17", "^W", "Ctrl-w s  Split"), (b"]", "]", "]b  Next buffer")):
            marrow.send(chord)
            marrow.wait(lambda: marrow.screen.display[-1].endswith(f" {label} 1:1"), f"{chord!r} showcmd")
            marrow.see(tip)
            assert all("Next Markdown heading" not in row for row in marrow.screen.display)
            marrow.send(b"\x03")
            marrow.wait(lambda: not marrow.screen.display[-1].endswith(f" {label} 1:1") and
                        all(tip not in row for row in marrow.screen.display), f"cancel {chord!r}")

        marrow.send(b"18z")
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" 18z 1:1"), "counted z showcmd")
        marrow.see(zoom_tip)
        marrow.send(b"z")
        marrow.status("NORMAL", dirty=False, position="18:1")
        marrow.absent_for(zoom_tip)

        marrow.send(b"s")
        marrow.see(search_tip)
        marrow.send(b"\x1b[O")  # Focus out cannot leave a ready toast over the pane.
        marrow.wait(lambda: all(search_tip not in row for row in marrow.screen.display), "focus clears prefix help")
        marrow.send(b"\x1b[I")
        marrow.absent_for(search_tip)

        marrow.resize(16, 3)
        marrow.status("NORMAL", dirty=False, position="18:1")
        marrow.send(b"z")
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" z 18:1"), "tiny z showcmd")
        marrow.absent_for("Place", "Center", "zz")
        marrow.resize(100, 12)
        marrow.see(zoom_tip)
        marrow.send(b"\x03g\x13")  # Save/notice takes precedence over prefix help.
        marrow.see("Wrote")
        marrow.absent_for("gg  First line")
        marrow.send(b"\x03gr")  # Python mappings are unavailable with MARROW_LSP=off.
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" gr 18:1"), "gr showcmd")
        marrow.absent_for("Search references", "Rename symbol")
        marrow.send(b"\x03:q\r")
        marrow.finish()
    assert origin.read_bytes() == original


def shortcut_discovery_owners(binary, root):
    shell = root / "offline-shell"
    shell.write_text("#!/bin/sh\nprintf 'ISOLATED SHELL\\n'\nwhile IFS= read -r line; do printf 'got: %s\\n' \"$line\"; done\n")
    shell.chmod(0o700)
    config = root / "config" / "marrow"
    config.mkdir()
    (config / "config.toml").write_text(f'shell = "{shell}"\n')
    (root / "open.txt").write_text("source\n")
    tip = "Search contextual keymaps"
    with Pty(binary, root, "open.txt", columns=100, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"isg z")
        marrow.status("INSERT", dirty=True, position="1:5")
        marrow.absent_for(tip, "Center caret line", "Search changed files")
        marrow.send(b"\x03u:")
        marrow.status("COMMAND · INSERT", dirty=False)
        marrow.send(b"\x1b")
        marrow.status("COMMAND · NORMAL", dirty=False)
        marrow.send(b"s")
        marrow.wait(lambda: "COMMAND · NORMAL" in marrow.screen.display[-1] and
                    marrow.screen.display[-1].endswith(" s 1:1"), "prompt owns s")
        marrow.absent_for(tip)
        marrow.send(b"\x03s ")
        marrow.see("Open Buffers")
        marrow.send(b"\x1b")
        marrow.status("Fuzzy · NORMAL", dirty=False)
        marrow.send(b"s")
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" s 1:1"), "picker owns s")
        marrow.absent_for(tip)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":term\r")
        marrow.see("ISOLATED SHELL")
        marrow.status("TERMINAL INPUT", dirty=False)
        marrow.send(b"sg z\r")
        marrow.see("got: sg z")
        marrow.absent_for(tip, "Center caret line", "Search changed files")
        marrow.send(b"\x1c\x11")  # Guarded Quit from Terminal Input.
        marrow.finish()


def backward_delete_coaching(binary, root):
    tip = "Tip: X deletes the character to your left"
    original = "aé界b"
    edited = "aéb"
    (root / "open.txt").write_text(original + "\nsecond\n")
    with Pty(binary, root, "open.txt", columns=100, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        for keys in (b"$hx", b"$dh", b"$hx"):
            marrow.send(keys)
            marrow.see(tip)
            assert tip in marrow.screen.display[0]
            assert marrow.screen.display[0].startswith("1 " + edited)
            marrow.cursor_on("b")
            marrow.status("NORMAL", dirty=True, position="1:3")
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False)
            marrow.see(original)
            marrow.absent_for("Tip:", seconds=0.1)

        for keys, expected in (
            (b"0hx", "é界b"),             # h blocked at the beginning of the line
            (b"0dh", original),            # dh cannot delete a character to the left
            (b"$h\x03x", edited),           # an intervening cancel without movement
            (b"$h\x1b[O\x1b[Ix", edited),   # focus changes also break the observation
            (b"$h\x1b[200~ignored\x1b[201~x", edited),  # ignored paste still intervenes
            (b"$d\x1b[200~ignored\x1b[201~h", edited),
            (b"$\x1b[Dx", edited),          # Left Arrow is not the h being taught
            (b"$2hx", "a界b"),              # counted move
            (b"$h1x", edited),              # even an explicit 1 is not bare x
            (b"$d2h", "ab"),
            (b"$X", edited),                # direct X is already the taught key
        ):
            marrow.send(keys)
            marrow.see(expected)
            marrow.absent_for("Tip:", seconds=0.12)
            if expected != original:
                marrow.send(b"u")
                marrow.status("NORMAL", dirty=False)

        # Dot and a macro execute the same edits without teaching them. A live
        # recording is not coaching input either.
        marrow.send(b"$dh")
        marrow.see(tip)
        marrow.send(b"u$")
        marrow.status("NORMAL", dirty=False, position="1:5")
        marrow.send(b".")
        marrow.see(edited)
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b"u$qa")
        marrow.see("rec @a")
        marrow.send(b"hx")
        marrow.see(edited)
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b"qu$")
        marrow.status("NORMAL", dirty=False, position="1:5")
        marrow.send(b"@a")
        marrow.see(edited)
        marrow.absent_for("Tip:", seconds=0.15)

        marrow.send(b"u$dh")
        marrow.see(tip)
        start = time.monotonic()
        marrow.absent_for("[rec @a]", seconds=0.25)
        assert tip in marrow.screen.display[0]
        marrow.wait(lambda: all(tip not in row for row in marrow.screen.display), "idle tip expiry")
        assert time.monotonic() - start >= 3.5
        marrow.cursor_on("b")
        marrow.status("NORMAL", dirty=True, position="1:3")
        marrow.send(b":q!\r")
        marrow.finish()


def ex_shortcut_coaching(binary, root):
    origin = root / "open.txt"
    origin.write_text("abc\nsecond\n")
    (root / "guide.md").write_text("# Guide\n\nSome text.\n")
    save_tip = "Tip: Ctrl-s saves the file"
    with Pty(binary, root, "open.txt", columns=180, rows=20) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":write")
        marrow.see(":write")
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"i+\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":write\r")
        marrow.see(save_tip)
        marrow.see("Wrote")
        assert "open.txt · " + save_tip in marrow.screen.display[0], marrow.screen.display
        assert origin.read_text() == "+abc\nsecond\n"
        marrow.send(b"l")
        marrow.status("NORMAL", dirty=False, position="1:2")
        marrow.send(b"\x1b[115;5u")
        marrow.see("Wrote")
        marrow.absent_for("Tip:", seconds=0.15)

        marrow.send(b"0ix\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":w snapshot.txt\r")
        marrow.see("Copy written; original buffer unchanged")
        marrow.status("NORMAL", dirty=True)
        assert (root / "snapshot.txt").read_text() == "x+abc\nsecond\n"
        assert origin.read_text() == "+abc\nsecond\n"
        marrow.absent_for("Tip:", seconds=0.15)
        origin.write_text("external change\n")
        marrow.send(b":w\r")
        marrow.see("Save failed")
        marrow.status("NORMAL", dirty=True)
        assert origin.read_text() == "external change\n"
        marrow.absent_for("Tip:", seconds=0.15)

        marrow.send(b":sp\r")
        marrow.see("Tip: Ctrl-w s splits below")
        marrow.send(b"@:")
        marrow.wait(lambda: sum("second" in row for row in marrow.screen.display) == 3, "@: adds a third split")
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b":only!\r")
        marrow.wait(lambda: sum("second" in row for row in marrow.screen.display) == 1, "forced :only ran")
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b":vs guide.md\r")
        marrow.status("NORMAL", dirty=False, buffer="guide.md")
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b":render\r")
        marrow.see("Tip: gm toggles rendered Markdown")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        marrow.send(b"gm")
        marrow.wait(lambda: "guide.md" in marrow.screen.display[-1] and "[Rendered]" not in marrow.screen.display[-1],
                    "direct gm returns to Markdown source")
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b":nohlsearch\r")
        marrow.see("Tip: Esc clears search highlights")
        marrow.send(b":buffers\r")
        marrow.see("Open Buffers")
        marrow.absent_for("Tip:", seconds=0.15)  # picker retains the entire overlay
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, buffer="guide.md")
        marrow.send(b":gitdiffall --invalid\r")
        marrow.see("Unsupported Git diff option")
        marrow.absent_for("Tip:", seconds=0.15)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, buffer="guide.md")
        marrow.send(b":exploreleft\r")
        marrow.see("Tip: Space e opens Explorer on the left")
        marrow.status("NORMAL", dirty=False, buffer="Explorer")
        marrow.send(b":qa!\r")
        marrow.finish()

    with Pty(binary, root, "open.txt", columns=22, rows=7) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":noh\r")
        marrow.status("NORMAL", dirty=False)
        marrow.absent_for("Tip:", seconds=0.15)  # no clipped tip or status fallback
        marrow.send(b":q\r")
        marrow.finish()


def save_coaching_width(binary, root):
    nested = root / "a-long-parent-for-command-feedback" / "nested" / "deeper"
    nested.mkdir(parents=True)
    origin = nested / "界.txt"
    origin.write_text("abc\n")
    relative = str(origin.relative_to(root))
    with Pty(binary, root, relative, columns=58, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"i+\x03:w\r")
        marrow.see("Wrote …/界.txt · Tip: Ctrl-s saves the file")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.cursor_on("+")
        assert origin.read_text() == "+abc\n"

        # An explicit path can save the backing file, but is not a Ctrl-s alias.
        marrow.send(b"i!\x03:w " + relative.encode() + b"\r")
        marrow.cursor_on("!")
        marrow.see("Wrote")
        marrow.status("NORMAL", dirty=False)
        marrow.absent_for("Tip:", seconds=0.15)
        assert origin.read_text() == "!+abc\n"

        marrow.resize(30, 8)
        marrow.send(b"i?\x03:w\r")
        marrow.cursor_on("?")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.see("Wrote")
        marrow.absent_for("Tip:", seconds=0.15)
        assert origin.read_text() == "?!+abc\n"
        marrow.send(b":q\r")
        marrow.finish()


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


def focus_refresh(binary, root):
    source = root / "focus.txt"
    source.write_bytes(b"old\ntext")
    with Pty(binary, root, source.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b"G$\x1b[O")
        marrow.status("NORMAL", position="2:4", dirty=False)
        replacement = root / "replacement"
        replacement.write_bytes(b"new")
        replacement.replace(source)
        marrow.send(b"\x1b[I")
        marrow.see("Reloaded from disk")
        marrow.status("NORMAL", position="1:3", dirty=False)
        marrow.send(b"A!\x1b[27u\x1b[O")
        marrow.status("NORMAL", dirty=True)
        source.write_bytes(b"external")
        marrow.send(b"\x1b[I")
        marrow.see("File changed on disk")
        marrow.see("new!")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.see("external")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert source.read_bytes() == b"external"
    other = root / "other.txt"
    other.write_text("focused pane\n")
    with Pty(binary, root, source.name, columns=112) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=source.name)
        marrow.send(b":vsplit\r:e other.txt\r3l")
        marrow.status("NORMAL", position="1:4", dirty=False, buffer=other.name)
        source.write_bytes(b"background update\n" + b"x" * (4 * 1024 * 1024))
        marrow.see("background update")
        marrow.status("NORMAL", position="1:4", dirty=False, buffer=other.name)
        marrow.send(b":qa!\r")
        marrow.finish()
    # A large open baseline can be refreshed even with a scratch pane focused.
    with source.open("wb") as stream:
        stream.write(b"large baseline\n")
        for _ in range(64):
            stream.write((b"x" * 1023 + b"\n") * 1024)
    with Pty(binary, root, source.name, columns=112) as marrow:
        marrow.see("large baseline")
        marrow.send(b":vnew\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        replacement.write_text("smaller replacement\n")
        replacement.replace(source)
        marrow.see("smaller replacement")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b":qa!\r")
        marrow.finish()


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
        marrow.see("Close buffer: unsaved changes")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, position="1:2", buffer=source.name)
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
        marrow.see("s Save · d Discard")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, buffer=first.name)
        assert first.read_bytes() == b"+first"
        marrow.send(b":")
        marrow.status("COMMAND · INSERT", dirty=False, buffer=first.name)
        cursor = marrow.screen.cursor
        assert not cursor.hidden and marrow.screen.buffer[cursor.y][cursor.x - 1].data == ":"
        marrow.send(b"qa\r")
        marrow.see("s Save · d Discard")
        assert second.name in "\n".join(marrow.screen.display) and "[Scratch]" in "\n".join(marrow.screen.display)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, buffer=first.name)
        # Clean named buffers must not be rewritten; external changes are harmless here.
        first.write_bytes(b"external")
        marrow.send(b":wa\r")
        marrow.see("Wrote 1; 1 unsaved: No file name")
        assert first.read_bytes() == b"external" and second.read_bytes() == b"!second"
        marrow.send(b":q\r")
        marrow.see("s Save · d Discard")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, buffer=first.name)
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


def python_auto_indent(binary, root):
    source = root / "suite.py"
    original = (b"if ready\r\n  original()\r\n  table = {\r\n    'key':\r\n"
                b"      1,\r\n  }\r\nif done:\r\n  pass")
    source.write_bytes(original)
    with patch.dict(os.environ, {"MARROW_LSP": "off"}), Pty(binary, root, source, rows=16) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"A:\rtyped()\x1b")
        marrow.status("NORMAL", dirty=True, position="2:9")
        assert source.read_bytes() == original
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)

        marrow.send(b"A:\x1b")
        marrow.status("NORMAL", dirty=True, position="1:9")
        marrow.send(b"oprobe()\x1b")
        marrow.status("NORMAL", dirty=True, position="2:9")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True, position="1:9")

        marrow.send(b"gconote\x1b")
        marrow.status("NORMAL", dirty=True, position="2:8")
        marrow.send(b"5Gocheck()\x1b")  # The dictionary colon only inherits its row's indent.
        marrow.status("NORMAL", dirty=True, position="6:11")
        marrow.send(b"9GOabove()\x1b")
        marrow.status("NORMAL", dirty=True, position="9:7")
        marrow.send(b"10GA\x1b[200~\nraw()\x1b[201~")  # A pasted break is not Enter.
        marrow.status("INSERT", dirty=True, position="11:6")
        marrow.send(b"\x1b")
        marrow.status("NORMAL", dirty=True, position="11:5")
        assert source.read_bytes() == original
        marrow.send(b":wq\r")
        marrow.finish()
    assert source.read_bytes() == (b"if ready:\r\n  # note\r\n  original()\r\n  table = {\r\n"
                                   b"    'key':\r\n    check()\r\n      1,\r\n  }\r\nabove()\r\n"
                                   b"if done:\r\nraw()\r\n  pass")


def report_mode(marrow, title):
    marrow.wait(lambda: marrow.screen.display[-1].strip() == title and marrow.screen.cursor.hidden,
                f"{title} report-only status and hidden caret")


def messages_report(binary, root):
    original = b"one\nTWO\nthree\n"
    source = root / "messages.txt"
    source.write_bytes(original)
    helper = root / ("pbpaste" if os.uname().sysname == "Darwin" else "wl-paste")
    helper.write_text("#!/bin/sh\nprintf PRIVATE_CLIPBOARD_7\n")
    helper.chmod(0o700)
    env = {"PATH": f"{root}{os.pathsep}{os.environ['PATH']}", "WAYLAND_DISPLAY": "isolated"}
    with patch.dict(os.environ, env), Pty(binary, root, source, columns=78, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":mess")
        marrow.see("messages")  # The completed name is a real Ex suggestion.
        marrow.send(b"ages\r")
        report_mode(marrow, "MESSAGES")
        marrow.see("No messages yet")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, position="1:1")

        marrow.send(b"sk:hea")
        marrow.see(":health")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":paste\r")
        marrow.see("Pasted clipboard text")
        marrow.see("PRIVATE_CLIPBOARD_7")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":vsplit\rjix\x1b[27u")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b":not-an-ex-command DRAFT_TOKEN_7\x03")
        marrow.send(b"/PRIVATE_SEARCH_7")
        marrow.see("No matches")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b":e /missing/PRIVATE_PATH_7\r")
        marrow.see("Open failed")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b":gitdiff PRIVATE_OPTION_7\r")
        marrow.see("Unsupported Git diff option")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b":e https://user:PRIVATE_CREDENTIAL_7@example.invalid/?q=PRIVATE_QUERY_7\r")
        marrow.see("Credentials in URLs are not supported")
        marrow.send(b":messages\r")
        report_mode(marrow, "MESSAGES")
        assert [row.strip() for row in marrow.screen.display[:4]] == [
            "Cannot open web document", "Unsupported Git diff option", "Open failed", "Pasted clipboard text"]
        marrow.absent_for("DRAFT_TOKEN_7", "PRIVATE_SEARCH_7", "PRIVATE_PATH_7", "PRIVATE_OPTION_7", "PRIVATE_CLIPBOARD_7",
                         "PRIVATE_CREDENTIAL_7", "PRIVATE_QUERY_7",
                         "TWO", "Tip:", "[+]")
        marrow.send(b"x:oops\r\x1b[200~SHOULD NOT EDIT\x1b[201~")
        report_mode(marrow, "MESSAGES")
        # q and a save/edit tail arrive in a single read. No tail belongs to the editor.
        marrow.send(b"q:w\rdd")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b"\x1b[106;1:2u")  # Held report j does not move the document after close.
        marrow.absent_for(" 3:1", seconds=0.15)
        assert source.read_bytes() == original
        marrow.see("xTWO")
        marrow.send(b"\x17h")
        marrow.status("NORMAL", dirty=True, position="1:1")
        marrow.send(b"vj:"
                    b"\x15messages\r")  # Clear the Visual substitution range, keep the selection.
        report_mode(marrow, "MESSAGES")
        marrow.send(b"\x03")
        marrow.wait(lambda: marrow.screen.display[-1].startswith(" VISUAL "), "restored Visual selection")
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=True, position="2:1")

        repeat = b":history extra\r\x03"
        alternate = b":not-an-ex-command\r\x03"
        marrow.send(repeat * 2 + (alternate + repeat * 2) * 34)
        marrow.send(b":messages\r")
        report_mode(marrow, "MESSAGES")
        marrow.resize(78, 70)
        marrow.wait(lambda: marrow.screen.display[-1].strip() == "MESSAGES", "tall report")
        rows = [row.strip() for row in marrow.screen.display[:-1] if row.strip()]
        assert rows == [":history takes no arguments", "Unknown command"] * 32, rows
        marrow.resize(78, 8)
        report_mode(marrow, "MESSAGES")
        marrow.send(b"\x1b[B")
        marrow.wait(lambda: marrow.screen.display[0].strip() == "Unknown command", "Down scrolls by one row")
        marrow.send(b"k")
        marrow.wait(lambda: marrow.screen.display[0].strip() == ":history takes no arguments", "k scrolls back")
        # pyte preserves the old bottom status when shrinking. Wait for
        # Marrow's resized frame before sending a height-dependent motion.
        before_resize = len(marrow.output)
        marrow.resize(78, 6)
        marrow.wait(lambda: b"MESSAGES" in marrow.output[before_resize:], "six-row report repaint")
        report_mode(marrow, "MESSAGES")
        marrow.send(b"\x04")  # Half of five body rows, rounded up.
        marrow.wait(lambda: marrow.screen.display[0].strip() == "Unknown command", "Ctrl-d advances half a page")
        marrow.send(b"\x15")
        marrow.wait(lambda: marrow.screen.display[0].strip() == ":history takes no arguments", "Ctrl-u scrolls back")
        marrow.send(b"G")
        marrow.wait(lambda: marrow.screen.display[0].strip() == "Unknown command", "G reaches the bottom")
        marrow.send(b"\x1b[H")
        marrow.wait(lambda: marrow.screen.display[0].strip() == ":history takes no arguments", "Home returns to the top")
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert source.read_bytes() == original
    with Pty(binary, root, source, columns=78, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":messages\r")
        report_mode(marrow, "MESSAGES")
        marrow.see("No messages yet")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa!\r")
        marrow.finish()


def health_report(binary, root):
    from unicodedata import normalize
    from wcwidth import wcswidth

    relative, first, second, good = (root / name for name in ("relative", "first", "second", "good-e\u0301-界"))
    for directory in (relative, first, second, good):
        directory.mkdir()
    tripwire = root / "executed-tool"
    script = f'#!/bin/sh\nprintf "invoked\\n" >> "{tripwire}"\nexit 88\n'
    for path in (relative / "rg", relative / "blood", good / "ty", good / "node", good / "curl", good / "git"):
        path.write_text(script)
        path.chmod(0o700)
    for name in ("rg", "ty"):
        (first / name).mkdir()
        (second / name).write_text(script)
        (second / name).chmod(0o600)
    installed = Path(os.environ["HOME"]) / ".blood/bin/blood"
    installed.parent.mkdir(parents=True)
    installed.write_text(script)
    installed.chmod(0o700)
    env = {"PATH": f":relative:.:{first}:{second}:{good}", "BLOOD": "relative/blood", "WAYLAND_DISPLAY": "isolated"}
    prefix = "Found ty ·"
    displayed_path = normalize("NFC", str(good / "ty"))  # pyte composes combining marks in a cell.
    label = f"{prefix} {displayed_path}"
    columns = wcswidth(label)
    details = ["Python navigation, diagnostics and completion.",
               "Bundled highlighting, indentation and local word completion still work.",
               "Language tooling is disabled (MARROW_LSP=off)."]

    def see_rows(marrow, rows):
        marrow.wait(lambda: [row.rstrip() for row in marrow.screen.display[:len(rows)]] == rows,
                    f"health report rows {rows!r}")

    with patch.dict(os.environ, env), Pty(binary, root, columns=columns, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":health   ty  \r")
        report_mode(marrow, "HEALTH")
        see_rows(marrow, [label, *details])
        marrow.absent_for("Found node", "first/ty", "second/ty", "No Name")
        marrow.resize(columns - 1, 12)  # The path still fits on its own row.
        see_rows(marrow, [prefix, displayed_path, *details])
        marrow.resize(20, 7)
        report_mode(marrow, "HEALTH")
        marrow.see("Found ty")
        marrow.send(b"\x1b[F")
        marrow.see("not checked.")
        marrow.send(b"g")
        marrow.see("Found ty")
        marrow.resize(150, 12)
        report_mode(marrow, "HEALTH")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False, position="1:1")

        for command, expected in (("rg", "Missing rg"), ("blood", "BLOOD must name an absolute executable file"),
                                  ("hunspell", "also needs a local dictionary"), ("xclip", "Not used here: xclip"),
                                  ("/absolute/SECRET_HEALTH_PATH", "Unknown tool"),
                                  ("ty --version", "Unknown tool")):
            marrow.send(f":health {command}\r".encode())
            report_mode(marrow, "HEALTH")
            marrow.see(expected)
            assert all("SECRET_HEALTH_PATH" not in row for row in marrow.screen.display)
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":health\r")
        report_mode(marrow, "HEALTH")
        marrow.see("Found git")
        marrow.send(b"\x1b[F")
        marrow.see("Missing wl-paste")
        marrow.see("Versions, dictionaries and service readiness were not checked")
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert not tripwire.exists(), "a health lookup ran a tool"


def usage_path():
    return Path(os.environ["XDG_STATE_HOME"]) / "marrow/usage-blood-v1/counts"


def usage_counts(path):
    lines = path.read_text().splitlines()
    assert lines[0] == "MARROW-USAGE-1", lines
    entries = [(label, int(count)) for count, label in (line.split("\t") for line in lines[1:])]
    assert entries == sorted(dict(entries).items()), entries
    return dict(entries)


def show_usage(marrow):
    marrow.send(b":usage\r")
    report_mode(marrow, "USAGE")
    marrow.see("Never used (")


def usage_report(binary, root):
    source = root / "private-filename-usage.txt"
    original = b"alpha bravo\nthird line\nlast row\n"
    source.write_bytes(original)
    path = usage_path()
    # Neither startup nor ordinary keystrokes may create or update usage state.
    with Pty(binary, root, source, columns=82, rows=40) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        assert not path.parent.exists()
        marrow.send(b"2jj\x1b[B")
        marrow.status("NORMAL", dirty=False, position="4:1")
        assert not path.parent.exists()
        # Put a current private baseline at the path after startup, so the
        # first :usage must load it lazily (not an empty startup snapshot).
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text("MARROW-USAGE-1\n5\tNormal j\n")
        path.chmod(0o600)
        marrow.send(b":e\r:edit\r@:")
        marrow.see("Reloaded from disk")
        marrow.send(b"ggqbjq@b@@vjj\x1b[27u")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"ggrZiSECRET_INSERT_502\x1b[200~PASTE_PAYLOAD_503\x1b[201~\x1b[27u")
        marrow.see("SECRET_INSERT_502")
        marrow.status("NORMAL", dirty=True)
        marrow.send("fé\u001b[27ugjgks\u001b[27u".encode())
        marrow.send(b"mt`t")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":not-a-command SECRET_EX_504\r")
        marrow.see("Unknown command")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"/SECRET_SEARCH_505")
        marrow.see("No matches")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"s ")
        marrow.see("Buffers")
        marrow.send(b"SECRET_PICKER_506\x1b[B\x1b[106;5u\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"so")
        marrow.see("Recent")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"sk:usage")
        marrow.see("Show lifetime binding usage")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True)
        assert usage_counts(path) == {"Normal j": 5}
        show_usage(marrow)
        zeros = [row.rstrip() for row in marrow.screen.display[1:-1] if row.strip()]
        assert zeros and all(row.startswith("     0  ") for row in zeros), zeros
        assert zeros == sorted(zeros), zeros
        marrow.send(b"u")
        marrow.wait(lambda: marrow.screen.display[0].startswith("Used ("), "Used section heading")
        used = [row.strip().split("  ", 1) for row in marrow.screen.display[1:-1] if row.strip()]
        shown = [(int(count), label) for count, label in used]
        assert shown == sorted(shown, key=lambda entry: (-entry[0], entry[1])), shown
        assert (8, "Normal j") in shown, shown  # baseline + two invocations + recording, not its playback
        assert (1, "Normal <Down>") in shown and (2, "Visual j") in shown, shown
        for label in (":e", ":edit", ":usage", "Normal @:", "Normal @@", "Normal @{slot}", "Normal r{char}"):
            assert (1, label) in shown, shown
        marrow.resize(12, 2)
        report_mode(marrow, "USAGE")
        marrow.send(b"g")
        marrow.see("Never used")
        marrow.send(b"u")
        marrow.see("Used (")
        marrow.send(b"q:w\rdd")  # The report's closing burst belongs to neither editor nor prompt.
        marrow.resize(82, 12)
        marrow.status("NORMAL", dirty=True)
        assert source.read_bytes() == original
        marrow.send(b":usage secret\r")
        marrow.see(":usage takes no arguments")
        marrow.send(b"\x03:qa!\r")
        marrow.finish()
        assert b"marrow: usage:" not in marrow.output, marrow.output[-1024:]
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.with_name("counts.lock").stat().st_mode & 0o777 == 0o600
    counts = usage_counts(path)
    assert counts["Normal j"] == 8 and counts[":usage"] == 1, counts
    assert counts["Picker <Down>"] == counts["Keymaps <C-c>"] == counts["Usage q"] == 1, counts
    assert counts["Normal so"] == 1 and counts["Picker <C-c>"] == 2, counts
    for label in ("Normal gj", "Normal gk", "Normal s", "Normal mt", "Normal `t"):
        assert label not in counts, counts
    for secret in ("SECRET", "PASTE_PAYLOAD", "private-filename", "é"):
        assert not any(secret in label for label in counts), counts
    assert counts["Picker <C-j>"] == counts["Normal m{mark}"] == counts["Normal `{mark}"] == 1, counts
    saved = path.read_bytes()
    replay = subprocess.run([binary, "--replay", "jj"], input=b"example", capture_output=True, check=True, timeout=5)
    assert replay.stdout == b"example" and path.read_bytes() == saved
    with Pty(binary, root, source, columns=70, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        show_usage(marrow)
        marrow.send(b"u")
        marrow.see("8  Normal j")
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=False)
        show_usage(marrow)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa!\r")
        marrow.finish()
    assert usage_counts(path)[":usage"] == 3


def usage_modal_aliases(binary, root):
    source = root / "example.txt"
    source.write_text("first\nsecond\n")
    with Pty(binary, root, source, columns=82, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"jv\x13")  # Visual Ctrl-S must not invalidate all saved counts.
        marrow.see("Wrote")
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=False, position="2:1")
        # A modal movement in a prompt has the same ID as in a document.
        marrow.send(b":test\x1b[27u0\x1b[27u")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b" yH")
        marrow.wait(lambda: b"\x1b]5522;" in marrow.output, "clipboard screen motion")
        marrow.send(b":qa!\r")
        marrow.finish()
        assert b"marrow: usage:" not in marrow.output
    counts = usage_counts(usage_path())
    for name in ("Normal j", "Visual <C-s>", "Normal 0", "Prompt <Esc>", "Normal <Space>yH"):
        assert counts[name] == 1, counts
    assert source.read_text() == "first\nsecond\n"


def usage_concurrent(binary, root):
    path = usage_path()
    with Pty(binary, root, columns=60) as first, Pty(binary, root, columns=60) as second:
        for marrow, keys in ((first, b"2jj"), (second, b"4j\x1b[B")):
            marrow.status("NORMAL", dirty=False)
            marrow.send(keys)
            show_usage(marrow)  # Both sessions cache an empty baseline.
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False)
        assert not path.parent.exists()
        for marrow in (first, second):
            marrow.send(b":qa!\r")
        for marrow in (first, second):
            marrow.finish()
            assert b"marrow: usage:" not in marrow.output, marrow.output[-1024:]
    totals = usage_counts(path)
    assert totals["Normal j"] == 3 and totals["Normal <Down>"] == 1, totals
    assert totals[":usage"] == totals[":qa!"] == totals["Usage q"] == 2, totals
    assert sorted(p.name for p in path.parent.iterdir()) == ["counts", "counts.lock"]


def usage_bad_state(binary, root):
    path = usage_path()
    path.parent.mkdir(mode=0o700, parents=True)
    target = root / "not-marrow-state"
    target.write_bytes(b"not Marrow's file")
    target.chmod(0o600)
    for kind in ("malformed", "unknown", "public", "symlink", "hardlink", "fifo"):
        data = (b"MARROW-USAGE-1\n1\tNormal j\n" if kind == "public" else
                b"MARROW-USAGE-1\n5\tNormal gj\n" if kind == "unknown" else b"MARROW-USAGE-1\nno tab\n")
        if kind == "symlink":
            path.symlink_to(target)
        elif kind == "hardlink":
            os.link(target, path)
        elif kind == "fifo":
            os.mkfifo(path, 0o600)
        else:
            path.write_bytes(data)
            path.chmod(0o644 if kind == "public" else 0o600)
        before = path.lstat()
        with Pty(binary, root, columns=82, rows=10) as marrow:
            marrow.status("NORMAL", dirty=False)
            marrow.send(b"j")
            show_usage(marrow)
            marrow.send(b"G")
            marrow.see("Saved counts unavailable; showing this session only.")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False)
            marrow.send(b":qa!\r")
            marrow.finish()
            assert b"marrow: usage:" in marrow.output, (kind, marrow.output[-1024:])
        after = path.lstat()
        assert before.st_ino == after.st_ino and before.st_mode == after.st_mode, kind
        if kind not in {"symlink", "hardlink", "fifo"}:
            assert path.read_bytes() == data, kind
        assert target.read_bytes() == b"not Marrow's file"
        path.unlink()


FORMAT_ESCAPE = b"\x1b[27u"
FORMAT_SOURCE = b"// header\r\nfn main(){let x=1;}\r\n// tail end"
FORMAT_EDITED = FORMAT_SOURCE.replace(b"1;", b"7;")
FORMATTED = FORMAT_EDITED.replace(b"){", b") {").replace(b"x=", b"x = ")


@contextmanager
def format_tools(root):
    tools = root / "bin"
    tools.mkdir(mode=0o700)
    script = f"#!{sys.executable}\nROOT = {str(root)!r}\n" + r'''
import json, os, sys, time
from pathlib import Path
root = Path(ROOT)
tool = Path(sys.argv[0]).name
mode = (root / "format-mode").read_text()
args = sys.argv[1:]
with (root / "format-log").open("a") as log:
    print(json.dumps([tool, mode, os.getcwd(), args]), file=log)
assert os.environ["RUSTUP_AUTO_INSTALL"] == "0"
assert os.environ["CARGO_NET_OFFLINE"] == "true"
assert os.environ["HOME"] == str(root / "home")
if tool == "cargo":
    assert args[:7] == ["metadata", "--offline", "--locked", "--no-deps", "--format-version", "1", "--manifest-path"]
    manifest = root / "workspace/member/Cargo.toml"
    assert args[7:] == [str(manifest)] and Path.cwd() == manifest.parent / "src"
    assert not list(root.rglob("Cargo.lock"))
    assert not sys.stdin.buffer.read()
    if mode == "slow-cargo":
        time.sleep(2)
    if mode == "metadata-limit":
        sys.stdout.buffer.write(b"x" * (1024 * 1024 + 1))
        sys.exit()
    if mode == "metadata-refused":
        print("PRIVATE_CHILD /private/cargo", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"version": 1, "packages": [
        {"manifest_path": str(root / "workspace/other/Cargo.toml"), "edition": "2018"},
        {"manifest_path": str(manifest), "edition": "2025" if mode == "metadata-bad" else "2024"}]}))
    sys.exit()
assert tool == "rustfmt"
assert args == ["--emit", "stdout", "--edition", "2024" if (root / "workspace").exists() else "2021"]
if mode == "duplex":
    sys.stdout.buffer.write(b"// " + b"b" * (96 * 1024) + b"\n")
    sys.stdout.buffer.flush()
source = sys.stdin.buffer.read()
(root / "format-stdin").write_bytes(source)
if mode == "error":
    print("\x1b[31mPRIVATE_CHILD /private/rustfmt", file=sys.stderr)
    print("PRIVATE_STDOUT")
    sys.exit(1)
if mode == "invalid":
    sys.stdout.buffer.write(b"\xff\xfe")
    sys.exit()
if mode == "empty":
    print("  ")
    sys.exit()
if mode == "limit":
    sys.stdout.buffer.write(b"x" * (1024 * 1024 + 1))
    sys.exit()
if mode in ("hold", "slow-cargo"):
    # Let the direct child exit in the timeout case, while a descendant
    # holds stdout. A wait on the leader alone must not end the deadline.
    if mode == "slow-cargo" and os.fork() != 0:
        os._exit(0)
    (root / "format-pid").write_text(str(os.getpid()))
    for _ in range(400):
        if (root / "format-release").exists():
            break
        time.sleep(.02)
text = source.replace(b"\r\n", b"\n").replace(b"){", b") {").replace(b"x=", b"x = ")
sys.stdout.buffer.write(text.rstrip(b"\n") + b"\n")
'''
    for name in ("cargo", "rustfmt"):
        program = tools / name
        program.write_text(script)
        program.chmod(0o700)
    (root / "format-mode").write_text("good")
    with patch.dict(os.environ, {"PATH": f".:relative:{tools}", "MARROW_LSP": "off", "MARROW_SPELL": "off"}):
        yield tools


def format_log(root):
    log = root / "format-log"
    return [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []


def rust_format_edit(binary, root):
    source = root / "sample.rs"
    source.write_bytes(FORMAT_SOURCE)
    with format_tools(root), Pty(binary, root, source.name, columns=100, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        for tool in ("rustfmt", "cargo"):
            marrow.send(f":health {tool}\r".encode())
            marrow.see(f"Found {tool}")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False)
        assert format_log(root) == [], ":health ran a formatter or Cargo"
        marrow.send(b"skgq")
        marrow.see("Format the Rust buffer with rustfmt")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"g")
        marrow.see("gq  Format the Rust buffer with rustfmt")
        marrow.send(b"\x032gq")
        marrow.see("gq takes no count")
        marrow.send(b"vgq")
        marrow.status("VISUAL", dirty=False)
        marrow.send(FORMAT_ESCAPE)
        marrow.status("NORMAL", dirty=False)
        assert format_log(root) == []

        marrow.send(b"2Gf1r7\x17v3G$\x17w")
        marrow.status("NORMAL", dirty=True, position="2:17")
        marrow.send(b"gq")
        marrow.see("Formatted Rust buffer")
        assert source.read_bytes() == FORMAT_SOURCE
        assert (root / "format-stdin").read_bytes() == FORMAT_EDITED
        assert format_log(root) == [["rustfmt", "good", str(root), ["--emit", "stdout", "--edition", "2021"]]]
        marrow.cursor_on("7")  # The caret follows the unchanged suffix.
        marrow.send(b"\x17w")
        marrow.status("NORMAL", dirty=True, position="3:11")  # The other pane still sees the tail.
        marrow.cursor_on("d")
        marrow.send(b"gq")
        marrow.see("Already formatted")
        marrow.send(b"u:w\r")
        marrow.see("Wrote")
        assert source.read_bytes() == FORMAT_EDITED, "no-op made an undo step or formatting lost the earlier edit"
        marrow.send(b"gq")
        marrow.see("Formatted Rust buffer")
        assert source.read_bytes() == FORMAT_EDITED
        marrow.send(b":w\r")
        marrow.see("Wrote")
        assert source.read_bytes() == FORMATTED
        show_usage(marrow)
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa!\r")
        marrow.finish()
        before = format_log(root)
        replay = subprocess.run([binary, "--replay", "gqu"], input=FORMATTED, capture_output=True, timeout=5)
        assert replay.returncode == 1 and b"unsupported replay key" in replay.stderr
        assert format_log(root) == before
    assert usage_counts(usage_path())["Normal gq"] == 3


def rust_format_tools(binary, root):
    workspace = root / "workspace"
    member = workspace / "member"
    source = member / "src/main.rs"
    source.parent.mkdir(parents=True)
    (workspace / "Cargo.toml").write_text('[workspace]\nmembers = ["member"]\n[workspace.package]\nedition = "2024"\n')
    (member / "Cargo.toml").write_text('[package]\nname = "member"\nversion = "0.1.0"\nedition.workspace = true\n')
    initial = b"fn main(){let x=1;}\n"
    source.write_bytes(initial)
    with format_tools(root) as tools, Pty(binary, root, str(source), columns=110, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"gq")
        marrow.see("Formatted Rust buffer")
        assert source.read_bytes() == initial
        assert format_log(root)[-1] == ["rustfmt", "good", str(source.parent), ["--emit", "stdout", "--edition", "2024"]]
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        for mode, reason in (("metadata-bad", "Cannot determine Rust package edition"),
                             ("metadata-refused", "cargo metadata failed"), ("metadata-limit", "cargo metadata output exceeds 1 MiB"),
                             ("error", "rustfmt failed"), ("empty", "rustfmt returned no valid source text"),
                             ("invalid", "rustfmt returned invalid UTF-8"), ("limit", "rustfmt output exceeds 1 MiB")):
            (root / "format-mode").write_text(mode)
            before = len(format_log(root))
            marrow.send(b"gq")
            marrow.see(f"Formatting failed: {reason}")
            marrow.status("NORMAL", dirty=False)
            expected = ["cargo"] if mode.startswith("metadata-") else ["cargo", "rustfmt"]
            assert [row[0] for row in format_log(root)[before:]] == expected
            assert source.read_bytes() == initial
        cargo = tools / "cargo"
        cargo.rename(root / "cargo")  # Refuse the runnable relative candidate on PATH.
        marrow.send(b"gq")
        marrow.see("cargo not found")
        rustfmt = tools / "rustfmt"
        rustfmt.rename(root / "rustfmt")
        marrow.send(b"gq")
        marrow.see("rustfmt not found")
        marrow.send(b":messages\r")
        marrow.see("rustfmt output exceeds 1 MiB")
        assert b"PRIVATE_CHILD" not in marrow.output and b"PRIVATE_STDOUT" not in marrow.output
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa!\r")
        marrow.finish()
    assert not list(root.rglob("Cargo.lock"))


def process_stopped(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    if sys.platform == "linux":
        stat = Path(f"/proc/{pid}/stat")
        try:
            return stat.read_text().rsplit(")", 1)[-1].lstrip().startswith("Z")
        except FileNotFoundError:
            return True
    return False


def rust_format_cancel(binary, root):
    source = root / "sample.rs"
    source.write_bytes(FORMAT_SOURCE)
    pid_path = root / "format-pid"
    release = root / "format-release"
    with format_tools(root), Pty(binary, root, source.name, columns=105, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        (root / "format-mode").write_text("hold")
        marrow.send(b"\x17vgq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "formatter waiting for release")
        pid = int(pid_path.read_text())
        marrow.send(b"gq")
        marrow.see("Formatting is already in progress")
        assert len(format_log(root)) == 1
        # Switch away and back in the same read, to the same pane and revision.
        marrow.send(b"\x17w\x17w")
        marrow.see("Formatting canceled")
        assert process_stopped(pid)
        assert source.read_bytes() == FORMAT_SOURCE

        pid_path.unlink()
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "second formatter waiting")
        marrow.send(b"g")
        marrow.see("gq  Format the Rust buffer with rustfmt")
        release.touch()  # A valid reply cannot apply over the pending g chord.
        marrow.see("Formatting canceled")
        marrow.send(b"g")  # The formatter didn't consume or reset the g prefix.
        marrow.status("NORMAL", dirty=False, position="1:1")
        release.unlink()

        pid_path.unlink()
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "third formatter waiting")
        pid = int(pid_path.read_text())
        marrow.send(b"2Gf1r7")
        marrow.status("NORMAL", dirty=True)
        marrow.see("Formatting canceled")
        assert process_stopped(pid)
        marrow.absent_for("Formatted Rust buffer", seconds=.15)

        # Buffered input following gq must be drained before a worker can run.
        before = len(format_log(root))
        marrow.send(b"gqj")
        marrow.status("NORMAL", dirty=True, position="3:11")
        marrow.see("Formatting canceled")
        assert len(format_log(root)) == before

        pid_path.unlink()
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "formatter waiting before opening a report")
        pid = int(pid_path.read_text())
        marrow.send(b":messages\r")
        report_mode(marrow, "MESSAGES")
        marrow.wait(lambda: process_stopped(pid), "formatter canceled behind report")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=True)
        marrow.absent_for("Formatted Rust buffer", seconds=.15)

        pid_path.unlink()
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "last formatter waiting")
        pid = int(pid_path.read_text())
        marrow.send(b":qa!\r")
        marrow.finish()
        assert process_stopped(pid)
    assert source.read_bytes() == FORMAT_SOURCE


def rust_format_directory(binary, root):
    folder = root / "src"
    folder.mkdir()
    source = folder / "draft.rs"
    source.write_bytes(FORMAT_SOURCE)
    moved = root / "moved"
    with format_tools(root), Pty(binary, root, str(source), columns=110, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"2Gf1r7")
        marrow.status("NORMAL", dirty=True)
        # Replacing the directory must not send a draft to a formatter using
        # a different project's configuration, even with identical file bytes.
        folder.rename(moved)
        folder.mkdir()
        source.write_bytes(FORMAT_SOURCE)
        marrow.send(b"gq")
        marrow.see("Formatting failed: Rust file directory changed")
        assert format_log(root) == []
        assert not (root / "format-stdin").exists()
        folder.rename(root / "replacement")
        moved.rename(folder)
        (root / "format-mode").write_text("hold")
        marrow.send(b"gq")
        marrow.see("Formatting Rust buffer")
        marrow.wait(lambda: (root / "format-pid").exists(), "formatter in original directory")
        assert (root / "format-stdin").read_bytes() == FORMAT_EDITED
        folder.rename(moved)
        (root / "replacement").rename(folder)
        (root / "format-release").touch()
        marrow.see("Formatting failed: Rust file directory changed")
        assert len(format_log(root)) == 1
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":q\r")
        marrow.finish()
    assert source.read_bytes() == (moved / source.name).read_bytes() == FORMAT_SOURCE


def rust_format_budget(binary, root):
    workspace = root / "workspace"
    source = workspace / "member/src/main.rs"
    source.parent.mkdir(parents=True)
    (source.parent.parent / "Cargo.toml").touch()
    source.write_bytes(FORMAT_SOURCE)
    with format_tools(root), Pty(binary, root, str(source), columns=108, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False)
        (root / "format-mode").write_text("slow-cargo")
        started = time.monotonic()
        marrow.send(b"gq")
        pid_path = root / "format-pid"
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "descendant holding the pipe open")
        pid = int(pid_path.read_text())
        marrow.see("Formatting failed: Timed out")
        assert 4.7 <= time.monotonic() - started < 6.5, "subprocesses did not share one deadline"
        marrow.wait(lambda: process_stopped(pid), "formatter descendant reaped or dead")
        marrow.status("NORMAL", dirty=False)
        assert source.read_bytes() == FORMAT_SOURCE

        (root / "format-mode").write_text("duplex")
        big = b"// " + b"a" * (96 * 1024) + b"\n" + b"fn main(){}\n"
        source.write_bytes(big)
        marrow.send(b":e!\r")
        marrow.see("Reloaded")
        marrow.send(b"gq")  # The child's first stdout exceeds pipe capacity before its first read.
        marrow.see("Formatted Rust buffer")
        assert (root / "format-stdin").read_bytes() == big and source.read_bytes() == big
        marrow.send(b":w\r")
        marrow.see("Wrote")
        assert source.read_bytes() == b"// " + b"b" * (96 * 1024) + b"\n" + big.replace(b"){", b") {")

        source.write_bytes(b"// " + b"x" * (1024 * 1024))
        marrow.send(b":e!\r")
        marrow.see("Reloaded")
        before = len(format_log(root))
        marrow.send(b"gq")
        marrow.see("Buffer is too large to format")
        assert len(format_log(root)) == before
        marrow.send(b":qa!\r")
        marrow.finish()


@contextmanager
def web_format_tools(root):
    tools = root / "trusted tools"
    tools.mkdir()
    script = f"#!{sys.executable}\n" + r'''
import json
import os
from pathlib import Path
import sys
import time

program = Path(__file__).absolute()
root = Path(os.environ["HOME"]).parent
args = sys.argv[1:]
assert os.environ["PATH"] == str(root / "trusted tools")
assert os.environ["XDG_CONFIG_HOME"] == str(root / "config")
mode = (root / "web-format-mode").read_text()
source = sys.stdin.buffer.read()
if program.name == "ruff":
    filename = args[-2]
    assert args[-4:] == ["--no-cache", "--stdin-filename", filename, "-"]
    fixes = ["check", "--fix", "--no-unsafe-fixes", "--exit-zero"]
    stage = {tuple(fixes): "fix", tuple(fixes + ["--select=I001"]): "imports", ("format",): "format"}[tuple(args[:-4])]
else:
    assert program.name == "prettier"
    assert len(args) == 2 and args[0] == "--stdin-filepath"
    stage, filename = "prettier", args[1]
path = Path(filename)
assert path.is_absolute() and path == path.resolve() and path.parent == Path.cwd()
assert path.parent == root / "project with spaces"
with (root / "web-format-log").open("a") as log:
    print(json.dumps([stage, filename, source.hex()]), file=log)
print("\x1b[31mPRIVATE_TOOL_ERROR /private/trace", file=sys.stderr)
if mode == f"fail-{stage}":
    print("PRIVATE_FAILED_OUTPUT")
    sys.exit(2)
if mode == f"empty-{stage}":
    sys.exit()
if mode == "nul-imports" and stage == "imports":
    sys.stdout.buffer.write(b"broken\0source")
    sys.exit()
if mode == "invalid-fix" and stage == "fix":
    sys.stdout.buffer.write(b"\xff\xfe")
    sys.exit()
if mode == "cr-prettier" and stage == "prettier":
    sys.stdout.buffer.write(b"a\rb")
    sys.exit()
if mode == "limit-imports" and stage == "imports":
    sys.stdout.buffer.write(b"x" * (1024 * 1024 + 1))
    sys.exit()
if mode == "slow" and stage in ("fix", "imports"):
    time.sleep(2)
if mode == f"hold-{stage}" or mode == "slow" and stage == "format":
    (root / "web-format-pid").write_text(str(os.getpid()))
    for _ in range(350):
        if (root / "web-format-release").exists():
            break
        time.sleep(.02)
text = source.replace(b"\r\n", b"\n")
if stage == "fix":
    text = text.replace(b"import unused\n", b"").replace(b"import unused", b"")
elif stage == "imports":
    text = text.replace(b"import z\nimport a", b"import a\nimport z")
else:
    text = text.replace(b"value=", b"value = ").replace(b"{{value}}", b"{{ value }}")
sys.stdout.buffer.write(text.rstrip(b"\n") + b"\n" if text else b"")
'''
    for name in ("ruff", "prettier"):
        program = tools / name
        program.write_text(script)
        program.chmod(0o700)
    # Assert neither shell fallback nor another package's runner is tried.
    for name in ("rustfmt", "cargo", "npm", "npx", "yarn", "biome", "black", "prettierd", "ty", "typescript-language-server"):
        program = tools / name
        program.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(root / 'wrong-tool')!r}).touch()\n")
        program.chmod(0o700)
    web_format_mode(root, "good")
    with patch.dict(os.environ, {"PATH": f".:relative:{tools}", "MARROW_LSP": "off", "MARROW_SPELL": "off"}):
        yield tools
    assert not (root / "wrong-tool").exists()


def web_format_mode(root, mode):
    (root / "web-format-mode").write_text(mode)


def web_format_log(root):
    path = root / "web-format-log"
    if not path.exists():
        return []
    return [(stage, filename, bytes.fromhex(source)) for stage, filename, source in
            (json.loads(row) for row in path.read_text().splitlines())]


def web_format_project(root):
    project = root / "project with spaces"
    project.mkdir()
    return project


def check_private_format_output(marrow):
    assert not any(secret in marrow.output for secret in
                   (b"PRIVATE_TOOL_ERROR", b"/private/trace", b"PRIVATE_FAILED_OUTPUT"))


def ruff_format_edit(binary, root):
    project = web_format_project(root)
    path = project / "draft file.py"
    # Import sorting and formatting should see output from earlier stages, not disk.
    original = "import unused\r\nimport z\r\nimport a\r\nvalue=1 # café".encode()
    draft = original.replace(b"value=1", b"value=7")
    formatted = "import a\r\nimport z\r\nvalue = 7 # café".encode()
    path.write_bytes(original)
    config = project / "pyproject.toml"
    config.write_text("[tool.ruff]\nunsafe-fixes = true\n")
    before = path.stat()
    alias = root / "alias.py"
    alias.symlink_to(path)
    with web_format_tools(root), Pty(binary, root, alias.name, columns=112, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":health ruff\r")
        marrow.see("Found ruff")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"skgq")
        marrow.see("Clean up and format Python with Ruff")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"g")
        marrow.see("gq  Clean up and format Python with Ruff")
        assert web_format_log(root) == [], "discovery must not run a formatter"
        marrow.send(b"\x03Gf1r70f#mk$\x17v0f7\x17w")
        marrow.status("NORMAL", dirty=True)
        marrow.cursor_on("é")
        marrow.send(b"gq")
        marrow.see("Formatted with Ruff")
        assert web_format_log(root) == [
            ("fix", str(path), draft),
            ("imports", str(path), "import z\nimport a\nvalue=7 # café\n".encode()),
            ("format", str(path), "import a\nimport z\nvalue=7 # café\n".encode()),
        ]
        marrow.cursor_on("é")
        assert path.read_bytes() == original
        assert (path.stat().st_ino, path.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
        assert set(project.iterdir()) == {path, config}
        marrow.send(b"\x17w")
        marrow.cursor_on("7")
        marrow.send(b"`k")
        marrow.cursor_on("#")
        marrow.send(b"gq")
        marrow.see("Already formatted")
        marrow.send(b"u:w\r")
        marrow.see("Wrote")
        assert path.read_bytes() == draft, "one Undo must restore the pre-format draft, not an intermediate"
        marrow.send(b"\x12:w\r")
        marrow.wait(lambda: path.read_bytes() == formatted, "CRLF, Unicode and no final newline after redo")
        show_usage(marrow)
        check_private_format_output(marrow)
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa!\r")
        marrow.finish()
    assert usage_counts(usage_path())["Normal gq"] == 2


def ruff_format_empty(binary, root):
    project = web_format_project(root)
    with web_format_tools(root):
        for name, ending in (("empty.py", b""), ("empty stub.pyi", b"\r\n")):
            path = project / name
            original = b"import unused" + ending
            path.write_bytes(original)
            before = len(web_format_log(root))
            with Pty(binary, root, str(path), columns=110, rows=10) as marrow:
                marrow.status("NORMAL", dirty=False)
                marrow.send(b"gq")
                marrow.see("Formatted with Ruff")
                assert web_format_log(root)[before:] == [
                    ("fix", str(path), original), ("imports", str(path), b""), ("format", str(path), b"")]
                assert path.read_bytes() == original
                marrow.send(b":w\r")
                marrow.see("Wrote")
                assert path.read_bytes() == ending
                marrow.send(b"u:w\r")
                marrow.wait(lambda: path.read_bytes() == original, "undo of empty safe fix")
                marrow.send(b":qa!\r")
                marrow.finish()


def ruff_format_failures(binary, root):
    project = web_format_project(root)
    path = project / "untouched draft.py"
    original = b"import unused\nvalue=1\n"
    path.write_bytes(original)
    with web_format_tools(root) as tools, Pty(binary, root, str(path), columns=115, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"2Gf1r7")
        marrow.status("NORMAL", dirty=True)
        for mode, reason, stages in (
            ("fail-fix", "Ruff safe fixes failed", 1),
            ("fail-imports", "Ruff import sort failed", 2),
            ("fail-format", "Ruff format failed", 3),
            ("empty-fix", "Ruff safe fixes returned no valid source text", 1),
            ("empty-format", "Ruff format returned no valid source text", 3),
            ("empty-imports", "Ruff import sort returned no valid source text", 2),
            ("invalid-fix", "Ruff safe fixes returned invalid UTF-8", 1),
            ("nul-imports", "Ruff import sort returned no valid source text", 2),
            ("limit-imports", "Ruff import sort output exceeds 1 MiB", 2),
        ):
            web_format_mode(root, mode)
            before = len(web_format_log(root))
            marrow.send(b"gq")
            marrow.see(f"Formatting failed: {reason}")
            assert [stage for stage, _, _ in web_format_log(root)[before:]] == ["fix", "imports", "format"][:stages]
            marrow.see("import unused")
            marrow.see("value=7")
            assert path.read_bytes() == original
        (tools / "ruff").rename(root / "ruff")  # Refuse the runnable relative candidate on PATH.
        before = web_format_log(root)
        marrow.send(b"gq")
        marrow.see("ruff not found · :health ruff")
        assert web_format_log(root) == before
        marrow.send(b":health ruff\r")
        marrow.see("Missing ruff")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":messages\r")
        report_mode(marrow, "MESSAGES")
        check_private_format_output(marrow)
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":q\r")
        marrow.finish()


def ruff_format_cancel(binary, root):
    project = web_format_project(root)
    path = project / "draft.py"
    original = b"import unused\nvalue=1\n"
    path.write_bytes(original)
    pid_path = root / "web-format-pid"
    release = root / "web-format-release"
    with web_format_tools(root), Pty(binary, root, str(path), columns=110, rows=11) as marrow:
        marrow.status("NORMAL", dirty=False)
        web_format_mode(root, "hold-imports")
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "Ruff import sort after safe fixes")
        pid = int(pid_path.read_text())
        marrow.send(b"2Gf1r7")
        marrow.see("Formatting canceled")
        marrow.status("NORMAL", dirty=True)
        assert process_stopped(pid)
        assert [stage for stage, _, _ in web_format_log(root)] == ["fix", "imports"]
        marrow.see("import unused")
        marrow.see("value=7")
        assert path.read_bytes() == original

        pid_path.unlink()
        web_format_mode(root, "hold-fix")
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "Ruff first stage before replacing directory")
        moved = root / "moved"
        project.rename(moved)
        project.mkdir()
        path.write_bytes(original)
        release.touch()
        marrow.see("Formatting failed: File directory changed")
        assert [stage for stage, _, _ in web_format_log(root)] == ["fix", "imports", "fix"]
        marrow.see("import unused")
        project.rename(root / "replacement")
        moved.rename(project)

        release.unlink()
        pid_path.unlink()
        web_format_mode(root, "slow")
        started = time.monotonic()
        marrow.send(b"gq")
        marrow.wait(lambda: pid_path.exists() and pid_path.stat().st_size, "Ruff format after delayed fixes and imports")
        marrow.see("Formatting failed: Timed out")
        assert 4.7 <= time.monotonic() - started < 6.5, "Ruff stages must share a deadline"
        assert process_stopped(int(pid_path.read_text()))
        assert [stage for stage, _, _ in web_format_log(root)[-3:]] == ["fix", "imports", "format"]
        marrow.see("import unused")
        assert path.read_bytes() == original

        web_format_mode(root, "good")
        marrow.send(b"gq")
        marrow.see("Formatted with Ruff")
        marrow.see("value = 7")
        assert web_format_log(root)[-3] == ("fix", str(path), original.replace(b"1", b"7"))
        assert path.read_bytes() == original
        marrow.send(b"u")
        marrow.see("import unused")
        marrow.send(b":qa!\r")
        marrow.finish()


def prettier_format(binary, root):
    project = web_format_project(root)
    (project / "angular.json").write_text("{}\n")  # Still don't format arbitrary HTML.
    with web_format_tools(root) as tools:
        for name in ("page.js", "view.jsx", "types.ts", "widget view.tsx", "app.component.html", "app.html"):
            path = project / name
            html = name.endswith(".html")
            initial = b"<p>{{value}}</p>\n" if html else b"const value=1;\r\n"
            path.write_bytes(initial)
            before = len(web_format_log(root))
            with Pty(binary, root, str(path), columns=115, rows=12) as marrow:
                marrow.status("NORMAL", dirty=False)
                if name == "app.html":
                    marrow.send(b"gq")
                    marrow.see("No formatter for this buffer's file type")
                    assert len(web_format_log(root)) == before
                else:
                    if name == "widget view.tsx":
                        marrow.send(b":health prettier\r")
                        marrow.see("Found prettier")
                        assert len(web_format_log(root)) == before
                        marrow.send(b"q")
                        marrow.status("NORMAL", dirty=False)
                        marrow.send(b"skgq")
                        marrow.see("Format the buffer with Prettier")
                        marrow.send(b"\x03")
                        marrow.status("NORMAL", dirty=False)
                        marrow.send(b"f1r7")
                        marrow.status("NORMAL", dirty=True)
                    input_text = initial.replace(b"1", b"7") if name == "widget view.tsx" else initial
                    marrow.send(b"gq")
                    marrow.see("Formatted with Prettier")
                    assert web_format_log(root)[before:] == [("prettier", str(path), input_text)]
                    assert path.read_bytes() == initial
                    marrow.send(b":w\r")
                    marrow.see("Wrote")
                    expected = b"<p>{{ value }}</p>\n" if html else input_text.replace(b"value=", b"value = ")
                    assert path.read_bytes() == expected
                    marrow.send(b"u:w\r")
                    marrow.wait(lambda: path.read_bytes() == input_text, "Prettier one Undo with final newline")
                marrow.send(b":qa!\r")
                marrow.finish()

        path = project / "page.js"
        with Pty(binary, root, str(path), columns=110, rows=10) as marrow:
            marrow.status("NORMAL", dirty=False)
            for mode, error in (("fail-prettier", "prettier failed"), ("empty-prettier", "prettier returned no valid source text"),
                                ("cr-prettier", "prettier returned invalid line endings")):
                web_format_mode(root, mode)
                marrow.send(b"gq")
                marrow.see(f"Formatting failed: {error}")
                marrow.status("NORMAL", dirty=False)
                assert path.read_bytes() == b"const value=1;\r\n"
            (tools / "prettier").rename(root / "prettier")
            before = web_format_log(root)
            marrow.send(b"gq")
            marrow.see("prettier not found · :health prettier")
            assert web_format_log(root) == before
            check_private_format_output(marrow)
            marrow.send(b":qa!\r")
            marrow.finish()


def signal_restore(binary, root):
    with Pty(binary, root) as marrow:
        marrow.see("NORMAL [No Name]")
        show_usage(marrow)
        marrow.child.send_signal(signal.SIGTERM)
        marrow.finish(-signal.SIGTERM)
        assert not usage_path().parent.exists()


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("binary", type=lambda path: Path(path).resolve())
    args.add_argument("--case", action="append", metavar="NAME", help="run only the named scenario (repeatable)")
    options = args.parse_args()
    binary = options.binary
    for command in [["--replay", "iRust <Esc>"], ["iRust <Esc>"]]:
        result = subprocess.run([binary, *command], input=b"hello", capture_output=True, check=True, timeout=5)
        assert result.stdout == b"Rust hello" and not result.stderr, result
    with tempfile.TemporaryDirectory(prefix="marrow-blood-pty-") as temp:
        cases = (frame_and_resize, scratch_and_discard, shortcut_discovery, shortcut_discovery_owners,
                 backward_delete_coaching, ex_shortcut_coaching, save_coaching_width, save_and_quit, switch_buffers,
                 reload_and_close_buffer, focus_refresh, save_all_and_quit, resume_caret, python_auto_indent,
                 messages_report, health_report, usage_report, usage_modal_aliases, usage_concurrent, usage_bad_state,
                 rust_format_edit, rust_format_tools, rust_format_cancel, rust_format_directory, rust_format_budget,
                 ruff_format_edit, ruff_format_empty, ruff_format_failures, ruff_format_cancel, prettier_format,
                 signal_restore)
        unknown = set(options.case or ()) - {case.__name__ for case in cases}
        if unknown:
            args.error(f"unknown scenario(s): {', '.join(sorted(unknown))}")
        for case in cases:
            if options.case and case.__name__ not in options.case:
                continue
            with isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Marrow interactive PTY checks passed")


if __name__ == "__main__":
    main()
