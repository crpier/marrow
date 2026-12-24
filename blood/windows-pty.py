#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project blood/windows-pty.py blood/.blood/den

Drives a frozen Blood build through a POSIX PTY; pyte observes the screen.
"""

import argparse
import importlib.util
from pathlib import Path
import tempfile

import pyte


# Shared PTY, key delivery, screen emulation, and cooked-terminal restoration.
spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)

W = b"\x17"
ESC = b"\x1b"
ALT = b"\x1b[54;5u"  # CSI-u Ctrl-6
REDO = b"\x12"
VERTICAL = "│"
HORIZONTAL = "─"
CTRL_SLASH = b"\x1b[47;5u"


class WindowScreen(pyte.Screen):
    # pyte 0.8.2 omits SU/SD, which Blood uses for retained-screen line shifts.
    def scroll(self, count, down):
        top, bottom = self.margins or (0, self.lines - 1)
        count = min(max(count, 1), bottom - top + 1)
        rows = range(bottom, top - 1, -1) if down else range(top, bottom + 1)
        for row in rows:
            source = row - count if down else row + count
            if top <= source <= bottom:
                self.buffer[row] = self.buffer[source]
            else:
                self.buffer.pop(row, None)
        self.dirty.update(rows)

    def scroll_up(self, count=1):
        self.scroll(count, False)

    def scroll_down(self, count=1):
        self.scroll(count, True)


class WindowStream(pyte.ByteStream):
    csi = {**pyte.ByteStream.csi, "S": "scroll_up", "T": "scroll_down"}
    events = pyte.ByteStream.events | {"scroll_up", "scroll_down"}


class Pty(pty.Pty):
    def __init__(self, binary, cwd, *args, columns=58, rows=8):
        super().__init__(binary, cwd, *args, columns=columns, rows=rows)
        self.screen = WindowScreen(columns, rows)
        self.stream = WindowStream(self.screen)


def caret(den, *, position, side=None, dirty=False, buffer=None, mode="NORMAL"):
    den.status(mode, position=position, dirty=dirty, buffer=buffer)
    if side is not None:
        column = den.screen.columns // 2
        den.wait(lambda: (den.screen.cursor.x > column if side == "right"
                          else den.screen.cursor.x < column), f"hardware cursor on the {side}")


def halves(den):
    column = den.screen.columns // 2
    return ([row[:column] for row in den.screen.display[:-1]],
            [row[column + 1:] for row in den.screen.display[:-1]])


def see_in_half(den, text, side):
    den.wait(lambda: any(text in row for row in halves(den)[side]), f"{text!r} in pane {side}")


def write_shared_document(root):
    lines = [f"row-{n:02} mark\n" for n in range(1, 49)]
    lines[33] = "row-34 " + "a" * 100 + "TAIL\n"
    original = "".join(lines)
    (root / "shared.txt").write_text(original)
    return original


def independent_views(binary, root):
    name = "shared.txt"
    original = write_shared_document(root)
    with Pty(binary, root, name, columns=100, rows=11) as den:
        caret(den, position="1:1")
        den.send(b"6G3l" + W + b"v")
        caret(den, position="6:4", side="right")
        den.cursor_on("-")
        den.see(VERTICAL)
        left, _ = halves(den)
        den.send(b"10001" + W + b"s")
        den.see("Count exceeds 10000")
        den.send(W)
        den.see("^W")
        den.send(b"\x03" + b"34G$")
        caret(den, position="34:111", side="right")
        see_in_half(den, "TAIL", 1)
        assert halves(den)[0] == left
        right = halves(den)[1]
        den.send(W + b"h")
        caret(den, position="6:4", side="left")
        assert halves(den)[1] == right

        # A new row in the left window shifts the inactive right caret and
        # logical viewport, but keeps its horizontal offset and visible text.
        den.send(b"ggONEW" + ESC)
        den.see("NEW")
        caret(den, position="1:3", dirty=True, side="left")
        see_in_half(den, "TAIL", 1)
        den.send(W + b"\x1b[C")
        caret(den, position="35:111", side="right", dirty=True)
        den.send(W + b"p" + b"u")
        caret(den, position="1:1", side="left")
        assert halves(den)[1] == right
        den.send(W + b"l")
        caret(den, position="34:111", side="right")
        den.send(W + b"h" + REDO)
        den.see("NEW")
        den.send(W + b"l")
        caret(den, position="35:111", side="right", dirty=True)

        # Insufficient dimensions hide siblings, without dropping their visits.
        den.resize(1, 3)
        den.wait(lambda: not any(VERTICAL in row for row in den.screen.display), "cramped focused pane")
        den.resize(100, 11)
        den.see(VERTICAL)
        caret(den, position="35:111", side="right", dirty=True)
        den.send(b":q\r")
        den.wait(lambda: not any(VERTICAL in row for row in den.screen.display), "one surviving pane")
        den.send(b":close\r")
        den.see("Cannot close the last pane")
        den.send(b":q\r")
        den.see("Unsaved changes in 1 buffer(s)")
        den.send(b":qa!\r")
        den.finish()
    assert (root / name).read_text() == original


def file_and_tab_commands(binary, root):
    for directory, prefix in (("left", "A"), ("right", "B")):
        (root / directory).mkdir()
        (root / directory / "main.txt").write_text(f"{prefix}-first\n{prefix}-second\n{prefix}-third\n")
    (root / "broken.txt").write_bytes(b"not UTF-8: \xff")
    with Pty(binary, root, columns=102, rows=15) as den:
        den.see("NORMAL [No Name]")
        den.send(b":e left/main.txt\r")
        den.see("A-first")
        assert "[No Name" not in den.screen.display[0]
        den.send(b":vsplit right/main.txt\r")
        den.wait(lambda: "left/main.txt" in den.screen.display[0] and "right/main.txt" in den.screen.display[0],
                 "one row with distinct duplicate basenames")
        den.see(VERTICAL)
        caret(den, position="1:1", side="right", buffer="right/main.txt")
        den.send(b":vsplit broken.txt\r")
        den.see("Open failed")
        den.send(b"3G4l")
        caret(den, position="3:5", buffer="right/main.txt")
        assert "broken.txt" not in den.screen.display[0] and den.screen.display[1].count(VERTICAL) == 1
        den.send(b"[b3l")
        caret(den, position="1:4", side="right", buffer="left/main.txt")
        den.send(W + b"h")
        caret(den, position="1:1", side="left", buffer="left/main.txt")
        den.send(W + b"l" + ALT)
        caret(den, position="3:5", side="right", buffer="right/main.txt")
        den.send(ALT)
        caret(den, position="1:4", side="right", buffer="left/main.txt")
        den.send(b"]b")
        caret(den, position="3:5", side="right", buffer="right/main.txt")

        den.send(b":split left/main.txt\r")
        den.see(HORIZONTAL)
        caret(den, position="1:4", buffer="left/main.txt")
        den.send(W + b"kA!" + ESC)
        caret(den, position="3:8", dirty=True, buffer="right/main.txt")
        assert "right/main.txt +" in den.screen.display[0]
        den.send(b":only\r")
        den.wait(lambda: not any(VERTICAL in row or HORIZONTAL in row for row in den.screen.display), ":only layout")
        assert "left/main.txt" in den.screen.display[0]

        den.send(b":tabnew\r")
        den.see("[2*]")
        caret(den, position="1:1", buffer="[No Name]")
        den.send(b":bn\r")
        # Await a real response by inserting into the scratch and checking the row.
        den.send(b"iDRAFT" + ESC)
        caret(den, position="1:5", dirty=True, buffer="[No Name]")
        assert "DRAFT" in den.screen.display[1] and "right/main.txt" not in den.screen.display[0]
        den.send(b":tabclose\r")
        den.see("Unsaved changes in this tab")
        den.send(b"gt")
        caret(den, position="3:8", dirty=True, buffer="right/main.txt")
        den.see("[1*]")
        den.send(b"2gt")
        caret(den, position="1:5", dirty=True, buffer="[No Name]")
        den.send(b"gT:tabnew right/main.txt\r")
        den.see("[3*]")
        caret(den, position="1:1", dirty=True, buffer="right/main.txt")
        den.send(b":tabclose\r")  # The dirty file is still reachable from tab one.
        caret(den, position="1:5", dirty=True, buffer="[No Name]")
        den.send(b":q!\r")  # Force-closes the dirty scratch tab, not Den.
        caret(den, position="3:8", dirty=True, buffer="right/main.txt")

        den.send(b":new\r")
        den.see(HORIZONTAL)
        caret(den, position="1:1", buffer="[No Name]")
        den.send(b":close\r")
        caret(den, position="3:8", dirty=True, buffer="right/main.txt")
        den.send(b":bnext\r")
        caret(den, position="1:1", buffer="[No Name]")
        den.send(b":bd\r")
        caret(den, position="3:8", dirty=True, buffer="right/main.txt")

        den.send(b":split\r")
        den.see(HORIZONTAL)
        den.send(b":wq export.txt\r")
        den.see("Copy written; original buffer unchanged")
        assert any(HORIZONTAL in row for row in den.screen.display)
        assert (root / "right/main.txt").read_text() == "B-first\nB-second\nB-third\n"
        assert (root / "export.txt").read_text() == "B-first\nB-second\nB-third!\n"
        den.send(b":wq\r")
        den.wait(lambda: not any(HORIZONTAL in row for row in den.screen.display), "write-and-close only one window")
        caret(den, position="3:8", buffer="right/main.txt")
        den.send(b":q\r")
        den.finish()
    assert (root / "right/main.txt").read_text() == "B-first\nB-second\nB-third!\n"


def search_and_shared_substitute(binary, root):
    path = root / "words.txt"
    path.write_text("zero\ncat alpha cat middle cat omega\nlast\n")
    with Pty(binary, root, path.name, columns=102, rows=10) as den:
        caret(den, position="1:1")
        den.send(b":vsplit\r2G14l")
        caret(den, position="2:15", side="right")
        den.send(W + b"h/last")
        den.see("Exact")
        den.see("1/1")
        den.status("SEARCH · INSERT", position="3:1", dirty=False)
        den.send(ESC)
        den.status("SEARCH · NORMAL", position="3:1", dirty=False)
        den.see("/last")
        den.send(ESC)
        caret(den, position="1:1", side="left")
        den.send(W + b"l")
        caret(den, position="2:15", side="right")
        den.send(b":tabnew words.txt\r")
        den.see("[2*]")
        den.send(b":%s/cat/ground/g\r")
        den.see("Replaced 3")
        den.send(b"gT")
        caret(den, position="2:21", side="right", dirty=True)
        assert den.screen.buffer[den.screen.cursor.y][den.screen.cursor.x].data == "m"
        den.send(b"gtu")
        den.see("cat alpha cat middle cat omega")
        den.send(b"gT")
        caret(den, position="2:15", side="right")
        assert den.screen.buffer[den.screen.cursor.y][den.screen.cursor.x].data == "m"
        den.send(b":qa\r")
        den.finish()


def syntax_and_special_keys(binary, root):
    original = "fn work() {\n    let n = 41;\n}\n"
    with Pty(binary, root, columns=102, rows=12) as den:
        # Rename an existing scratch without changing the text revision.
        den.see("NORMAL [No Name]")
        den.send(b"i\x1b[200~" + original.encode() + b"\x1b[201~" + ESC)
        den.see("let n = 41")
        den.status("NORMAL", dirty=True)
        den.send(b":w syntax.rs\r")
        den.see("Wrote")
        den.send(b"gg:vsplit\r")
        caret(den, position="1:1", side="right", buffer="syntax.rs")
        row = den.screen.display[0]
        left, right = row.index("fn work"), row.rindex("fn work")
        assert den.screen.buffer[0][left].fg == "c6a0f6"
        assert den.screen.buffer[0][right].fg == "c6a0f6"
        den.send(b"j0" + b"\x01")  # Ctrl-A advances n's number, not the caret.
        den.wait(lambda: den.screen.display[1].count("42") == 2, "numeric increment in both panes")
        den.send(b"\x18")
        den.wait(lambda: den.screen.display[1].count("41") == 2, "numeric decrement in both panes")
        row = den.screen.display[1]
        assert row.count("▎") == 2
        assert den.screen.buffer[1][row.index("▎")].fg == "363a4f"
        assert den.screen.buffer[1][row.rindex("▎")].fg == "cad3f5"
        den.send(b"ggOabc def" + W + b"\x01X\x05Z")
        den.see("Xabc Z")
        den.send(b"\x15\tmarker" + ESC)
        den.status("NORMAL", dirty=True, position="1:8")
        assert den.screen.display[0].count("marker") == 2
        assert den.screen.display[1].count("fn work") == 2
        den.send(b":w\r")
        den.see("Wrote")
        # Ctrl-W, Ctrl-E and Ctrl-U belong to Insert, not window routing. Physical
        # Tab uses the scratch editor's two-space unit (not a pasted literal Tab).
        assert (root / "syntax.rs").read_text() == "  marker\n" + original
        assert any(VERTICAL in row for row in den.screen.display)
        den.send(b":qa\r")
        den.finish()


def split_preflight(binary, root):
    (root / "origin.txt").write_text("origin\n")
    candidate = root / "candidate.txt"
    candidate.write_text("old content\n")
    with Pty(binary, root, "origin.txt", columns=100, rows=4) as den:
        caret(den, position="1:1")
        den.send(b":split candidate.txt\r")
        den.see("Not enough room for the pane layout")
        candidate.write_text("new content\n")
        den.send(W + b"s")
        den.see(HORIZONTAL)  # Same-file split does not reserve a buffer row.
        den.wait(lambda: den.screen.cursor.y == 2, "focused bottom window")
        den.send(W + b"k")
        den.wait(lambda: den.screen.cursor.y == 0, "focused top window")
        den.send(W + b"j")
        den.wait(lambda: den.screen.cursor.y == 2, "focused bottom window again")
        den.send(b":only\r:e candidate.txt\r")
        den.see("new content")  # The failed split did not retain the old read.
        den.send(b":bd\r")
        den.wait(lambda: den.screen.display[0].startswith("1 origin"), "single buffer without a row")
        den.send(b":qa\r")
        den.finish()


def persisted_split_caret(binary, root):
    origin = root / "origin.txt"
    target = root / "target.txt"
    origin.write_text("origin\n")
    target.write_text("first\nsecond\nabc!tail\n")
    with Pty(binary, root, target.name, columns=100, rows=12) as den:
        caret(den, position="1:1", buffer=target.name)
        den.send(b"3G3l")
        caret(den, position="3:4", buffer=target.name)
        den.cursor_on("!")
        den.send(b":qa\r")
        den.finish()

    with Pty(binary, root, origin.name, columns=100, rows=12) as den:
        caret(den, position="1:1", buffer=origin.name)
        den.send(b":vsplit target.txt\r")
        caret(den, position="3:4", side="right", buffer=target.name)
        den.cursor_on("!")
        den.send(W + b"h")
        caret(den, position="1:1", side="left", buffer=origin.name)
        den.cursor_on("o")
        den.send(W + b"l")
        caret(den, position="3:4", side="right", buffer=target.name)
        den.cursor_on("!")
        den.send(b":qa\r")
        den.finish()


def shell_over_document_panes(binary, root):
    write_shared_document(root)
    config = root / "config" / "den"
    config.mkdir()
    (config / "config.toml").write_text('shell = "/bin/sh"\n')
    with Pty(binary, root, "shared.txt", columns=100, rows=14) as den:
        caret(den, position="1:1")
        den.send(b":vsplit\r34G$")
        caret(den, position="34:111", side="right")
        before = den.screen.display[:-1].copy()
        den.send(CTRL_SLASH)
        den.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        den.send(b"printf 'LOWER-%s\\n' SHELL\r")
        den.see("LOWER-SHELL")
        assert any(VERTICAL in row for row in den.screen.display)
        den.send(CTRL_SLASH)
        caret(den, position="34:111", side="right")
        assert den.screen.display[:-1] == before
        den.send(b":term\r")
        den.status("TERMINAL INPUT", dirty=False, buffer="shell")
        den.send(b"\x1c\x0e:stop\r")
        caret(den, position="34:111", side="right")
        assert any(VERTICAL in row for row in den.screen.display)
        den.send(b":qa\r")
        den.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-windows-") as temp:
        cases = (independent_views, file_and_tab_commands, search_and_shared_substitute,
                 syntax_and_special_keys, split_preflight, persisted_split_caret, shell_over_document_panes)
        for case in cases:
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Den window, tab, shared-edit, and syntax PTY checks passed")


if __name__ == "__main__":
    main()
