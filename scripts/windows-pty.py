#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project scripts/windows-pty.py .blood/marrow

Drives a frozen Blood build through a POSIX PTY; pyte observes the screen.
"""

import argparse
import importlib.util
from pathlib import Path
import tempfile

import pyte


# Shared PTY, key delivery, screen emulation, and cooked-terminal restoration.
spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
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


def caret(marrow, *, position, side=None, dirty=False, buffer=None, mode="NORMAL"):
    marrow.status(mode, position=position, dirty=dirty, buffer=buffer)
    if side is not None:
        column = marrow.screen.columns // 2
        marrow.wait(lambda: (marrow.screen.cursor.x > column if side == "right"
                          else marrow.screen.cursor.x < column), f"hardware cursor on the {side}")


def halves(marrow):
    column = marrow.screen.columns // 2
    return ([row[:column] for row in marrow.screen.display[:-1]],
            [row[column + 1:] for row in marrow.screen.display[:-1]])


def see_in_half(marrow, text, side):
    marrow.wait(lambda: any(text in row for row in halves(marrow)[side]), f"{text!r} in pane {side}")


def write_shared_document(root):
    lines = [f"row-{n:02} mark\n" for n in range(1, 49)]
    lines[33] = "row-34 " + "a" * 100 + "TAIL\n"
    original = "".join(lines)
    (root / "shared.txt").write_text(original)
    return original


def independent_views(binary, root):
    name = "shared.txt"
    original = write_shared_document(root)
    with Pty(binary, root, name, columns=100, rows=11) as marrow:
        caret(marrow, position="1:1")
        marrow.send(b"6G3l" + W + b"v")
        caret(marrow, position="6:4", side="right")
        marrow.cursor_on("-")
        marrow.see(VERTICAL)
        left, _ = halves(marrow)
        marrow.send(b"10001" + W + b"s")
        marrow.see("Count exceeds 10000")
        marrow.send(W)
        marrow.see("^W")
        marrow.send(b"\x03" + b"34G$")
        caret(marrow, position="34:111", side="right")
        see_in_half(marrow, "TAIL", 1)
        assert halves(marrow)[0] == left
        right = halves(marrow)[1]
        marrow.send(W + b"h")
        caret(marrow, position="6:4", side="left")
        assert halves(marrow)[1] == right

        # A new row in the left window shifts the inactive right caret and
        # logical viewport, but keeps its horizontal offset and visible text.
        marrow.send(b"ggONEW" + ESC)
        marrow.see("NEW")
        caret(marrow, position="1:3", dirty=True, side="left")
        see_in_half(marrow, "TAIL", 1)
        marrow.send(W + b"\x1b[C")
        caret(marrow, position="35:111", side="right", dirty=True)
        marrow.send(W + b"p" + b"u")
        caret(marrow, position="1:1", side="left")
        assert halves(marrow)[1] == right
        marrow.send(W + b"l")
        caret(marrow, position="34:111", side="right")
        marrow.send(W + b"h" + REDO)
        marrow.see("NEW")
        marrow.send(W + b"l")
        caret(marrow, position="35:111", side="right", dirty=True)

        # Insufficient dimensions hide siblings, without dropping their visits.
        marrow.resize(1, 3)
        marrow.wait(lambda: not any(VERTICAL in row for row in marrow.screen.display), "cramped focused pane")
        marrow.resize(100, 11)
        marrow.see(VERTICAL)
        caret(marrow, position="35:111", side="right", dirty=True)
        marrow.send(b":q\r")
        marrow.wait(lambda: not any(VERTICAL in row for row in marrow.screen.display), "one surviving pane")
        marrow.send(b":close\r")
        marrow.see("Cannot close the last pane")
        marrow.send(b":q\r")
        marrow.see("Unsaved changes in 1 buffer(s)")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert (root / name).read_text() == original


def file_and_tab_commands(binary, root):
    for directory, prefix in (("left", "A"), ("right", "B")):
        (root / directory).mkdir()
        (root / directory / "main.txt").write_text(f"{prefix}-first\n{prefix}-second\n{prefix}-third\n")
    (root / "broken.txt").write_bytes(b"not UTF-8: \xff")
    with Pty(binary, root, columns=102, rows=15) as marrow:
        marrow.see("NORMAL [No Name]")
        marrow.send(b":e left/main.txt\r")
        marrow.see("A-first")
        assert "[No Name" not in marrow.screen.display[0]
        marrow.send(b":vsplit right/main.txt\r")
        marrow.wait(lambda: "left/main.txt" in marrow.screen.display[0] and "right/main.txt" in marrow.screen.display[0],
                 "one row with distinct duplicate basenames")
        marrow.see(VERTICAL)
        caret(marrow, position="1:1", side="right", buffer="right/main.txt")
        marrow.send(b":vsplit broken.txt\r")
        marrow.see("Open failed")
        marrow.send(b"3G4l")
        caret(marrow, position="3:5", buffer="right/main.txt")
        assert "broken.txt" not in marrow.screen.display[0] and marrow.screen.display[1].count(VERTICAL) == 1
        marrow.send(b"[b3l")
        caret(marrow, position="1:4", side="right", buffer="left/main.txt")
        marrow.send(W + b"h")
        caret(marrow, position="1:1", side="left", buffer="left/main.txt")
        marrow.send(W + b"l" + ALT)
        caret(marrow, position="3:5", side="right", buffer="right/main.txt")
        marrow.send(ALT)
        caret(marrow, position="1:4", side="right", buffer="left/main.txt")
        marrow.send(b"]b")
        caret(marrow, position="3:5", side="right", buffer="right/main.txt")

        marrow.send(b":split left/main.txt\r")
        marrow.see(HORIZONTAL)
        caret(marrow, position="1:4", buffer="left/main.txt")
        marrow.send(W + b"kA!" + ESC)
        caret(marrow, position="3:8", dirty=True, buffer="right/main.txt")
        assert "right/main.txt +" in marrow.screen.display[0]
        marrow.send(b":only\r")
        marrow.wait(lambda: not any(VERTICAL in row or HORIZONTAL in row for row in marrow.screen.display), ":only layout")
        assert "left/main.txt" in marrow.screen.display[0]

        marrow.send(b":tabnew\r")
        marrow.see("[2*]")
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":bn\r")
        # Await a real response by inserting into the scratch and checking the row.
        marrow.send(b"iDRAFT" + ESC)
        caret(marrow, position="1:5", dirty=True, buffer="[No Name]")
        assert "DRAFT" in marrow.screen.display[1] and "right/main.txt" not in marrow.screen.display[0]
        marrow.send(b":tabclose\r")
        marrow.see("Unsaved changes in this tab")
        marrow.send(b"gt")
        caret(marrow, position="3:8", dirty=True, buffer="right/main.txt")
        marrow.see("[1*]")
        marrow.send(b"2gt")
        caret(marrow, position="1:5", dirty=True, buffer="[No Name]")
        marrow.send(b"gT:tabnew right/main.txt\r")
        marrow.see("[3*]")
        caret(marrow, position="1:1", dirty=True, buffer="right/main.txt")
        marrow.send(b":tabclose\r")  # The dirty file is still reachable from tab one.
        caret(marrow, position="1:5", dirty=True, buffer="[No Name]")
        marrow.send(b":q!\r")  # Force-closes the dirty scratch tab, not Marrow.
        caret(marrow, position="3:8", dirty=True, buffer="right/main.txt")

        marrow.send(b":new\r")
        marrow.see(HORIZONTAL)
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":close\r")
        caret(marrow, position="3:8", dirty=True, buffer="right/main.txt")
        marrow.send(b":bnext\r")
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":bd\r")
        caret(marrow, position="3:8", dirty=True, buffer="right/main.txt")

        marrow.send(b":split\r")
        marrow.see(HORIZONTAL)
        marrow.send(b":wq export.txt\r")
        marrow.see("Copy written; original buffer unchanged")
        assert any(HORIZONTAL in row for row in marrow.screen.display)
        assert (root / "right/main.txt").read_text() == "B-first\nB-second\nB-third\n"
        assert (root / "export.txt").read_text() == "B-first\nB-second\nB-third!\n"
        marrow.send(b":wq\r")
        marrow.wait(lambda: not any(HORIZONTAL in row for row in marrow.screen.display), "write-and-close only one window")
        caret(marrow, position="3:8", buffer="right/main.txt")
        marrow.send(b":q\r")
        marrow.finish()
    assert (root / "right/main.txt").read_text() == "B-first\nB-second\nB-third!\n"


def search_and_shared_substitute(binary, root):
    path = root / "words.txt"
    path.write_text("zero\ncat alpha cat middle cat omega\nlast\n")
    with Pty(binary, root, path.name, columns=102, rows=10) as marrow:
        caret(marrow, position="1:1")
        marrow.send(b":vsplit\r2G14l")
        caret(marrow, position="2:15", side="right")
        marrow.send(W + b"h/last")
        marrow.see("Exact")
        marrow.see("1/1")
        marrow.status("SEARCH · INSERT", position="3:1", dirty=False)
        marrow.send(ESC)
        marrow.status("SEARCH · NORMAL", position="3:1", dirty=False)
        marrow.see("/last")
        marrow.send(ESC)
        caret(marrow, position="1:1", side="left")
        marrow.send(W + b"l")
        caret(marrow, position="2:15", side="right")
        marrow.send(b":tabnew words.txt\r")
        marrow.see("[2*]")
        marrow.send(b":%s/cat/ground/g\r")
        marrow.see("Replaced 3")
        marrow.send(b"gT")
        caret(marrow, position="2:21", side="right", dirty=True)
        assert marrow.screen.buffer[marrow.screen.cursor.y][marrow.screen.cursor.x].data == "m"
        marrow.send(b"gtu")
        marrow.see("cat alpha cat middle cat omega")
        marrow.send(b"gT")
        caret(marrow, position="2:15", side="right")
        assert marrow.screen.buffer[marrow.screen.cursor.y][marrow.screen.cursor.x].data == "m"
        marrow.send(b":qa\r")
        marrow.finish()


def syntax_and_special_keys(binary, root):
    original = "fn work() {\n    let n = 41;\n}\n"
    with Pty(binary, root, columns=102, rows=12) as marrow:
        # Rename an existing scratch without changing the text revision.
        marrow.see("NORMAL [No Name]")
        marrow.send(b"i\x1b[200~" + original.encode() + b"\x1b[201~" + ESC)
        marrow.see("let n = 41")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":w syntax.rs\r")
        marrow.see("Wrote")
        marrow.send(b"gg:vsplit\r")
        caret(marrow, position="1:1", side="right", buffer="syntax.rs")
        row = marrow.screen.display[0]
        left, right = row.index("fn work"), row.rindex("fn work")
        assert marrow.screen.buffer[0][left].fg == "c6a0f6"
        assert marrow.screen.buffer[0][right].fg == "c6a0f6"
        marrow.send(b"j0" + b"\x01")  # Ctrl-A advances n's number, not the caret.
        marrow.wait(lambda: marrow.screen.display[1].count("42") == 2, "numeric increment in both panes")
        marrow.send(b"\x18")
        marrow.wait(lambda: marrow.screen.display[1].count("41") == 2, "numeric decrement in both panes")
        row = marrow.screen.display[1]
        assert row.count("▎") == 2
        assert marrow.screen.buffer[1][row.index("▎")].fg == "363a4f"
        assert marrow.screen.buffer[1][row.rindex("▎")].fg == "cad3f5"
        marrow.send(b"ggOabc def" + W + b"\x01X\x05Z")
        marrow.see("Xabc Z")
        marrow.send(b"\x15\tmarker" + ESC)
        marrow.status("NORMAL", dirty=True, position="1:8")
        assert marrow.screen.display[0].count("marker") == 2
        assert marrow.screen.display[1].count("fn work") == 2
        marrow.send(b":w\r")
        marrow.see("Wrote")
        # Ctrl-W, Ctrl-E and Ctrl-U belong to Insert, not window routing. Physical
        # Tab uses the scratch editor's two-space unit (not a pasted literal Tab).
        assert (root / "syntax.rs").read_text() == "  marker\n" + original
        assert any(VERTICAL in row for row in marrow.screen.display)
        marrow.send(b":qa\r")
        marrow.finish()


def split_preflight(binary, root):
    (root / "origin.txt").write_text("origin\n")
    candidate = root / "candidate.txt"
    candidate.write_text("old content\n")
    with Pty(binary, root, "origin.txt", columns=100, rows=4) as marrow:
        caret(marrow, position="1:1")
        marrow.send(b":split candidate.txt\r")
        marrow.see("Not enough room for the pane layout")
        candidate.write_text("new content\n")
        marrow.send(W + b"s")
        marrow.see(HORIZONTAL)  # Same-file split does not reserve a buffer row.
        marrow.wait(lambda: marrow.screen.cursor.y == 2, "focused bottom window")
        marrow.send(W + b"k")
        marrow.wait(lambda: marrow.screen.cursor.y == 0, "focused top window")
        marrow.send(W + b"j")
        marrow.wait(lambda: marrow.screen.cursor.y == 2, "focused bottom window again")
        marrow.send(b":only\r:e candidate.txt\r")
        marrow.see("new content")  # The failed split did not retain the old read.
        marrow.send(b":bd\r")
        marrow.wait(lambda: marrow.screen.display[0].startswith("1 origin"), "single buffer without a row")
        marrow.send(b":qa\r")
        marrow.finish()


def persisted_split_caret(binary, root):
    origin = root / "origin.txt"
    target = root / "target.txt"
    origin.write_text("origin\n")
    target.write_text("first\nsecond\nabc!tail\n")
    with Pty(binary, root, target.name, columns=100, rows=12) as marrow:
        caret(marrow, position="1:1", buffer=target.name)
        marrow.send(b"3G3l")
        caret(marrow, position="3:4", buffer=target.name)
        marrow.cursor_on("!")
        marrow.send(b":qa\r")
        marrow.finish()

    with Pty(binary, root, origin.name, columns=100, rows=12) as marrow:
        caret(marrow, position="1:1", buffer=origin.name)
        marrow.send(b":vsplit target.txt\r")
        caret(marrow, position="3:4", side="right", buffer=target.name)
        marrow.cursor_on("!")
        marrow.send(W + b"h")
        caret(marrow, position="1:1", side="left", buffer=origin.name)
        marrow.cursor_on("o")
        marrow.send(W + b"l")
        caret(marrow, position="3:4", side="right", buffer=target.name)
        marrow.cursor_on("!")
        marrow.send(b":qa\r")
        marrow.finish()


def shell_over_document_panes(binary, root):
    write_shared_document(root)
    config = root / "config" / "marrow"
    config.mkdir()
    (config / "config.toml").write_text('shell = "/bin/sh"\n')
    with Pty(binary, root, "shared.txt", columns=100, rows=14) as marrow:
        caret(marrow, position="1:1")
        marrow.send(b":vsplit\r34G$")
        caret(marrow, position="34:111", side="right")
        before = marrow.screen.display[:-1].copy()
        marrow.send(CTRL_SLASH)
        marrow.status("TERMINAL INPUT", dirty=False, buffer="bottom shell")
        marrow.send(b"printf 'LOWER-%s\\n' SHELL\r")
        marrow.see("LOWER-SHELL")
        assert any(VERTICAL in row for row in marrow.screen.display)
        marrow.send(CTRL_SLASH)
        caret(marrow, position="34:111", side="right")
        assert marrow.screen.display[:-1] == before
        marrow.send(b":term\r")
        marrow.status("TERMINAL INPUT", dirty=False, buffer="shell")
        marrow.send(b"\x1c\x0e:stop\r")
        caret(marrow, position="34:111", side="right")
        assert any(VERTICAL in row for row in marrow.screen.display)
        marrow.send(b":qa\r")
        marrow.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-windows-") as temp:
        cases = (independent_views, file_and_tab_commands, search_and_shared_substitute,
                 syntax_and_special_keys, split_preflight, persisted_split_caret, shell_over_document_panes)
        for case in cases:
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Marrow window, tab, shared-edit, and syntax PTY checks passed")


if __name__ == "__main__":
    main()
