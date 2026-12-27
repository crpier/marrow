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
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unicodedata

from pty_screen import screen_and_stream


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


class Pty(pty.Pty):
    def __init__(self, binary, cwd, *args, columns=58, rows=8):
        super().__init__(binary, cwd, *args, columns=columns, rows=rows)
        self.screen, self.stream = screen_and_stream(columns, rows)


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
        marrow.see("s Save · d Discard")
        marrow.send(b"\x03")
        caret(marrow, position="1:3", dirty=True)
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
        marrow.status("NORMAL", dirty=False, buffer="left/main.txt")
        marrow.send(ALT)
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b"iDRAFT" + ESC)
        caret(marrow, position="1:5", dirty=True, buffer="[No Name]")
        buffers, tabs = marrow.screen.display[0].split("[1]", 1)
        assert "DRAFT" in marrow.screen.display[1] and "right/main.txt +" in buffers
        assert "right/main.txt +" in tabs, tabs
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
        marrow.send(b":q!\r")  # Even a forced view close keeps the scratch.
        caret(marrow, position="3:8", dirty=True, buffer="right/main.txt")
        marrow.send(b"]b")
        caret(marrow, position="1:5", dirty=True, buffer="[No Name]")
        marrow.see("DRAFT")
        marrow.send(b":bd!\r")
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


def tab_row_layout(binary, root):
    first = root / "first.txt"
    first.write_text("HIDDEN SOURCE\n")
    wide = "very-long-wide-界e\u0301.txt"
    displayed = unicodedata.normalize("NFC", wide)  # pyte composes combining marks in a cell.
    (root / wide).write_text("ACTIVE TEXT\n")
    (root / "second.txt").write_text("TAB TWO\n")
    with Pty(binary, root, first.name, columns=150, rows=12) as marrow:
        caret(marrow, position="1:1", buffer=first.name)
        assert marrow.screen.display[0].startswith("1 HIDDEN SOURCE")
        marrow.send(b"A!" + ESC)
        caret(marrow, position="1:14", buffer=first.name, dirty=True)
        marrow.send(f":e {wide}\r".encode())
        marrow.see("ACTIVE TEXT")
        assert marrow.screen.display[1].startswith("1 ACTIVE TEXT")
        marrow.send(b":tabnew second.txt\r")
        marrow.wait(lambda: marrow.screen.display[0].startswith(f" first.txt +  {displayed}  second.txt ")
                    and marrow.screen.display[0].endswith(f" [1] {displayed} +  [2*] second.txt "),
                    "left and right labels, with hidden dirty sibling on parked tab")
        marrow.send(b":vsplit first.txt\r")
        caret(marrow, position="1:1", buffer=first.name, side="right", dirty=True)
        marrow.wait(lambda: marrow.screen.display[0].endswith("[2*] first.txt + "), "focused split label")
        marrow.send(W + b"h")
        caret(marrow, position="1:1", buffer="second.txt", side="left")
        marrow.wait(lambda: marrow.screen.display[0].endswith("[2*] second.txt + "), "dirty non-focused split label")
        for number in range(3, 9):
            name = f"tab-{number}.txt"
            (root / name).write_text(f"TAB {number}\n")
            marrow.send(f":tabnew {name}\r".encode())
            marrow.see(f"[{number}*]")
        marrow.send(b"1gt")
        marrow.see("ACTIVE TEXT")
        marrow.resize(24, 12)
        marrow.wait(lambda: marrow.screen.display[0].endswith(" [1*]+ ")
                    and "…" in marrow.screen.display[0] and "界é.txt" in marrow.screen.display[0],
                    "cell-safe active buffer suffix and compact dirty tab")
        assert marrow.screen.display[1].startswith("1 ACTIVE TEXT")
        marrow.send(b"4gt")
        marrow.wait(lambda: marrow.screen.display[0].endswith(" [3]  [4*] ")
                    and marrow.screen.display[0].startswith(" tab-4.txt "), "compact ordered range around active tab")
        assert marrow.screen.display[1].startswith("1 TAB 4")
        marrow.resize(5, 12)
        marrow.wait(lambda: "…" in marrow.screen.display[0] and "[" not in marrow.screen.display[0], "tabs omitted at 5 cells")
        assert marrow.screen.display[1].startswith("1 TAB")
        marrow.resize(360, 12)
        marrow.wait(lambda: "[4*] tab-4.txt" in marrow.screen.display[0], "full labels restored after widening")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert first.read_text() == "HIDDEN SOURCE\n"


def project_status_paths(binary, root):
    work = root / "launch"
    repo = root / "checkout"
    source = repo / "src" / "draft.md"
    outside = root / "checkout-other" / ("long-project-directory-" * 2) / "manual"
    tree = work / "tree"
    plain = tree / "nested" / "plain.txt"
    home = Path(os.environ["HOME"])
    homely = home / "homely.txt"
    near_home = home.with_name(home.name + "-other") / "neighbor.txt"
    for directory in (source.parent, outside, plain.parent, near_home.parent):
        directory.mkdir(parents=True)
    # The display hint needs only an on-disk checkout marker, not a Git query.
    (repo / ".git").mkdir()
    for path in (source, plain, homely, near_home):
        path.write_text("local content\n")

    def label(marrow, text, *, dirty=False):
        expected = f" NORMAL {text}" + (" [+]" if dirty else "")
        suffix = "1:1"
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" " + suffix)
                    and marrow.screen.display[-1][:-len(suffix)].rstrip() == expected,
                    f"exact status label {expected!r}; ending {suffix!r}")

    def command(marrow, name, path=None):
        marrow.send((f":{name}" + (f" {path}" if path is not None else "") + "\r").encode())

    wide = len(str(outside)) + len(str(source)) + 40
    with Pty(binary, work, str(source), columns=wide, rows=14) as marrow:
        label(marrow, "src/draft.md")
        command(marrow, "project", source.parent)
        label(marrow, f"[pin: {source.parent}] draft.md")
        command(marrow, "project", outside)
        label(marrow, f"[pin: {outside}] {source}")
        marrow.send(b"x")
        label(marrow, f"[pin: {outside}] {source}", dirty=True)
        marrow.resize(44, 14)
        marrow.wait(lambda: marrow.screen.display[-1].startswith(" NORMAL [pin: …")
                    and "manual] draft.md [+]" in marrow.screen.display[-1], "separately clipped root and dirty file")
        marrow.send(b"2di")
        marrow.wait(lambda: marrow.screen.display[-1].startswith(" NORMAL [pin: …")
                    and "manual] draft.md [+]" in marrow.screen.display[-1]
                    and marrow.screen.display[-1].endswith("2di 1:1"), "pin, dirty marker, pending keys and coordinates")
        marrow.send(ESC)
        marrow.wait(lambda: "2di" not in marrow.screen.display[-1], "pending keys canceled")
        marrow.resize(wide, 14)
        command(marrow, "project!")
        label(marrow, "src/draft.md", dirty=True)
        command(marrow, "e", plain.relative_to(work))
        label(marrow, "tree/nested/plain.txt")
        command(marrow, "e", homely)
        label(marrow, "~/homely.txt")
        command(marrow, "project", home)
        label(marrow, "[pin: ~] homely.txt")
        command(marrow, "project!")
        label(marrow, "~/homely.txt")
        command(marrow, "e", near_home)
        label(marrow, str(near_home))
        command(marrow, "e", plain)
        label(marrow, "tree/nested/plain.txt")
        command(marrow, "project", tree)
        label(marrow, f"[pin: {tree}] nested/plain.txt")
        marrow.send(b" e")
        marrow.status("NORMAL", dirty=False, buffer="Explorer")
        marrow.send(W + b"l")
        label(marrow, f"[pin: {tree}] nested/plain.txt")
        command(marrow, "project!")
        label(marrow, "tree/nested/plain.txt")
        command(marrow, "e", source)
        label(marrow, "src/draft.md", dirty=True)  # A visible tree cannot override the focused checkout.
        command(marrow, "project", repo)
        label(marrow, f"[pin: {repo}] src/draft.md", dirty=True)
        command(marrow, "w")
        label(marrow, f"[pin: {repo}] src/draft.md")
        command(marrow, "qa")
        marrow.finish()
    assert source.read_text() == "ocal content\n"

    # C1 CSI must not be sent as a control, even if it is part of an actual filename.
    unsafe = work / "before\u009b31m-after.txt"
    unsafe.write_text("safe body\n")
    with Pty(binary, work, unsafe.name, columns=100, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="31m-after.txt", position="1:1")
        command(marrow, "tabnew", plain)
        marrow.wait(lambda: "31m-after.txt" in marrow.screen.display[0], "sanitized parked file label")
        command(marrow, "qa")
        marrow.finish()
        assert "\u009b".encode() not in marrow.output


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


def viewport_top(row, line):
    # The gutter is relative except on the caret row; read the fixture label.
    return row.strip() == "61" if line == 61 else f"ab界cd {line:02}" in row


def viewport_positioning(binary, root):
    path = root / "positions.txt"
    original = "".join(f"  ab界cd {n:02}\r\n" for n in range(1, 61)).encode()
    path.write_bytes(original)

    def placed(marrow, top, y, position, mode="NORMAL"):
        caret(marrow, position=position, mode=mode)
        marrow.wait(lambda: viewport_top(marrow.screen.display[0], top)
                    and marrow.screen.cursor.y == y and not marrow.screen.cursor.hidden,
                    f"top line {top}, visible caret on screen row {y}")

    with Pty(binary, root, path.name, columns=72, rows=13) as marrow:
        placed(marrow, 1, 0, "1:1")
        marrow.send(b"8j5l")
        placed(marrow, 2, 7, "9:7")
        marrow.send(b"42")
        marrow.wait(lambda: marrow.screen.display[-1].endswith("42 9:7"), "pending count")
        marrow.send(b"z")
        marrow.wait(lambda: marrow.screen.display[-1].endswith("42z 9:7"), "pending count and z")
        marrow.send(b"z")
        placed(marrow, 37, 5, "42:7")
        assert "42z" not in marrow.screen.display[-1]
        marrow.send(b"\x0f")
        caret(marrow, position="9:7")
        marrow.send(b"42zt")
        placed(marrow, 38, 4, "42:7")
        marrow.send(b"zb")
        placed(marrow, 35, 7, "42:7")
        marrow.send(b"z.")
        placed(marrow, 37, 5, "42:3")
        marrow.send(b"v2l2jz-")
        placed(marrow, 37, 7, "44:3", mode="VISUAL")
        assert marrow.screen.buffer[5][5].bg == "494d64"  # selection still begins at 42:3
        marrow.send(b"17z")
        marrow.wait(lambda: marrow.screen.display[-1].endswith("17z 44:3"), "Visual pending z")
        marrow.send(ESC)
        marrow.wait(lambda: "17z" not in marrow.screen.display[-1], "cancel only the chord")
        caret(marrow, position="44:3", mode="VISUAL")
        marrow.send(b"\x03" + b"16z\r")
        placed(marrow, 12, 4, "16:3")
        marrow.send(b"  ")
        marrow.wait(lambda: marrow.screen.display[-1].endswith("Space 16:3"), "pending Pi chord")
        marrow.send(b"z")
        marrow.see("Focus the Pi draft before stashing")
        assert not marrow.screen.display[-1].endswith("Space 16:3")
        marrow.send(b"l")
        caret(marrow, position="16:4")
        marrow.send(b"h10001zz")
        marrow.see("Count exceeds 10000")
        caret(marrow, position="16:3")

        # Invalid suffixes cannot enter Insert (including held Kitty repeats),
        # start Ex, save a dirty buffer, or turn a bracketed paste into a suffix.
        marrow.send(b"zi")
        marrow.see("Use zt, zz, or zb")
        marrow.send(b"\x1b[105;1:2ul")
        caret(marrow, position="16:4")
        marrow.send(b"h")
        caret(marrow, position="16:3")
        marrow.send(b"z:z\x1b[200~zz:w\r\x1b[201~")
        marrow.wait(lambda: marrow.screen.display[-1].endswith(" z 16:3"), "paste leaves only z pending")
        marrow.send(b"\x03i!" + ESC)
        caret(marrow, position="16:3", dirty=True)
        marrow.send(b"z\x13")
        marrow.see("Use zt, zz, or zb")
        caret(marrow, position="16:3", dirty=True)
        assert path.read_bytes() == original
        marrow.send(b"u:zz")
        marrow.see(":zz")  # Ex input owns its literal z keys.
        marrow.send(b"\x03")
        caret(marrow, position="16:3")
        marrow.send(b"ggzb")
        placed(marrow, 1, 0, "1:1")
        marrow.send(b"9999zt")
        placed(marrow, 57, 4, "61:1")
        marrow.resize(72, 2)
        marrow.send(b"42zz")
        placed(marrow, 42, 0, "42:1")
        marrow.send(b":qa\r")
        marrow.finish()
    assert path.read_bytes() == original


def unwrapped_paging(binary, root):
    path = root / "pages.txt"
    original = "".join(f"  ab界cd {n:02}\n" for n in range(1, 61)).encode()
    path.write_bytes(original)
    with Pty(binary, root, path.name, columns=82, rows=11) as marrow:
        caret(marrow, position="1:1")

        def page(key, top, position, mode="NORMAL"):
            marrow.send(key)
            caret(marrow, position=position, mode=mode)
            marrow.wait(lambda: viewport_top(marrow.screen.display[0], top), f"page from line {top}")

        for key, top, position in [(b"4l\x06", 9, "13:5"), (b"\x06", 17, "21:5"),
                                   (b"\x02", 9, "14:5"), (b"\x02", 1, "6:5"),
                                   (b"gg4l\x04", 6, "10:5"), (b"2\x04", 8, "12:5")]:
            page(key, top, position)
        page(b"v\x15", 6, "10:5", mode="VISUAL")
        assert marrow.screen.buffer[6][7].bg == "494d64"
        page(b"\x03gg4l2\x06", 17, "21:5")
        page(b"\x02", 9, "14:5")  # Full page does not keep its count.
        page(b"55zt\x06", 59, "61:1")
        page(b"\x04", 59, "61:1")  # Half-page down adds no EOF filler.
        page(b"\x06", 61, "61:1")
        page(b"\x02", 51, "56:5")  # The preferred column survives the empty EOF line.

        page(b"020zt", 16, "20:1")
        marrow.send(W + b"v")
        caret(marrow, position="20:1", side="right")
        left, _ = halves(marrow)
        marrow.send(b"3\x04")
        caret(marrow, position="23:1", side="right")
        assert halves(marrow)[0] == left
        right = halves(marrow)[1]
        marrow.send(W + b"h\x04")
        caret(marrow, position="22:1", side="left")  # Left still remembers two, not three.
        assert halves(marrow)[1] == right
        marrow.send(W + b"l28zb")
        marrow.wait(lambda: viewport_top(halves(marrow)[1][0], 23), "only right pane repositioned")
        caret(marrow, position="28:1", side="right")
        assert viewport_top(halves(marrow)[0][0], 18)
        marrow.send(b"\x04")
        caret(marrow, position="31:1", side="right")
        marrow.resize(82, 13)
        caret(marrow, position="31:1", side="right")  # Wait for the resized frame before paging.
        marrow.send(b"\x04")
        caret(marrow, position="37:1", side="right")  # Height change forgets the remembered three.
        marrow.send(b":qa\r")
        marrow.finish()
    assert path.read_bytes() == original


def unwrapped_screen_motions(binary, root):
    path = root / "screen.txt"
    lines = [f"  ab界cd {n:02}\r\n".encode() for n in range(1, 61)]
    original = b"".join(lines)
    path.write_bytes(original)
    with Pty(binary, root, path.name, columns=82, rows=13) as marrow:
        caret(marrow, position="1:1")

        def placed(top, y, position, mode="NORMAL"):
            caret(marrow, position=position, mode=mode)
            marrow.wait(lambda: viewport_top(marrow.screen.display[0], top)
                        and marrow.screen.cursor.y == y and not marrow.screen.cursor.hidden,
                        f"top line {top}, visible caret on screen row {y}")

        def move(key, top, y, position, mode="NORMAL"):
            marrow.send(key)
            placed(top, y, position, mode=mode)

        move(b"15GH", 8, 4, "12:3")  # Recompute the viewport before the first paint.
        move(b"15GzzH", 10, 4, "14:3")
        move(b"8M", 10, 5, "15:3")  # The midpoint ignores counts.
        move(b"L", 10, 7, "17:3")
        move(b"7H", 10, 6, "16:3")
        move(b"8L", 10, 4, "14:3")
        move(b"9999H", 10, 7, "17:3")
        move(b"9999L", 10, 4, "14:3")
        move(b"Mv6L", 10, 6, "16:3", mode="VISUAL")
        move(b"L", 10, 7, "17:3", mode="VISUAL")
        assert marrow.screen.buffer[5][5].bg == "494d64"  # Selection still starts on line 15.
        assert marrow.screen.buffer[4][5].bg == "24273a"

        # Like the Rust pane test, dH includes the actual top row, not H's
        # contextual target.
        marrow.send(b"\x03dH")
        caret(marrow, position="10:1", dirty=True)
        marrow.cursor_on(" ")
        assert viewport_top(marrow.screen.display[marrow.screen.cursor.y], 18)
        marrow.send(b"u")
        caret(marrow, position="17:3")
        move(b"ggH", 1, 0, "1:3")
        move(b"60GzzL", 55, 6, "61:1")  # EOF filler isn't a screen-motion target.
        move(b"M", 55, 4, "59:3")
        marrow.resize(82, 2)
        # pyte preserves the old status on shrink. Wait for Marrow to put
        # line 59 and the visible caret on the only body row before sending HML.
        placed(59, 0, "59:3")
        move(b"42zzHML", 42, 0, "42:3")
        marrow.send(b":qa\r")
        marrow.finish()
    assert path.read_bytes() == original


def wrapped_screen_operator(binary, root):
    path = root / "wrapped.txt"
    # With a three-cell gutter each logical line paints exactly three rows.
    lines = [f"row-{n:02}".ljust(63, "x").encode() + b"\r\n" for n in range(1, 31)]
    original = b"".join(lines)
    path.write_bytes(original)
    with Pty(binary, root, path.name, columns=24, rows=13) as marrow:
        caret(marrow, position="1:1")
        marrow.send(b"]ow15Gzz")
        caret(marrow, position="15:1")
        marrow.wait(lambda: marrow.screen.cursor.y == 5
                    and marrow.screen.display[11].endswith("row-17" + "x" * 15),
                    "wrapped viewport through the start of line 17")
        marrow.send(b"d2L")
        caret(marrow, position="15:1", dirty=True)
        marrow.cursor_on("r")
        assert "row-17" in marrow.screen.display[marrow.screen.cursor.y]
        marrow.send(b":wq\r")
        marrow.finish()
    # The second-last display row is a continuation of line 16. The
    # operator includes that whole line and doesn't touch visible line 17.
    assert path.read_bytes() == b"".join(lines[:14] + lines[16:])


def bracket_blank_lines_shared_edit(binary, root):
    path = root / "blank.txt"
    original = b"head\r\nmid\r\ntail"
    path.write_bytes(original)
    with Pty(binary, root, path.name, columns=100, rows=11) as marrow:
        caret(marrow, position="1:1")
        marrow.send(b"Gmt")
        marrow.see("Mark t set")
        marrow.send(W + b"vgg")
        caret(marrow, position="1:1", side="right")
        marrow.send(b"qa2]")
        marrow.wait(lambda: "] 1:1" in marrow.screen.display[-1], "pending bracket chord")
        marrow.send(b" q")
        caret(marrow, position="2:1", side="right", dirty=True)
        marrow.send(b"G`[")
        caret(marrow, position="1:4", side="right", dirty=True)
        # A bad suffix must not run as an edit. Paste cannot supply Space,
        # and Ctrl-S must not save while the chord still owns input.
        marrow.send(b"]x]\x1b[200~ \x1b[201~\x13j")
        caret(marrow, position="2:1", side="right", dirty=True)
        marrow.send(W + b"h")
        caret(marrow, position="5:1", side="left", dirty=True)
        marrow.send(b"gg")
        caret(marrow, position="1:1", side="left", dirty=True)
        marrow.send(b"`t")
        caret(marrow, position="5:1", side="left", dirty=True)
        marrow.send(b"gg@a")
        caret(marrow, position="2:1", side="left", dirty=True)
        marrow.send(b"uG")
        caret(marrow, position="5:1", side="left", dirty=True)
        # Check the final on-disk bytes before saving so a leaked Ctrl-S or
        # an accidental write through the other pane can't pass unnoticed.
        assert path.read_bytes() == original
        marrow.send(b":only\r")
        marrow.wait(lambda: not any(VERTICAL in row for row in marrow.screen.display), "closed second view")
        marrow.send(b":wq\r")
        marrow.finish()
    assert path.read_bytes() == b"head\r\n\r\n\r\nmid\r\ntail"


def close_choice(marrow, label):
    marrow.see("s Save · d Discard")
    marrow.wait(lambda: any(label in row and marrow.screen.buffer[y][row.index(label)].bg == "494d64"
                            for y, row in enumerate(marrow.screen.display[:-1])), f"selected close target {label!r}")


def last_access_close(binary, root):
    shared = root / "shared.txt"
    shared.write_bytes(b"shared")
    with Pty(binary, root, shared.name, columns=87, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=shared.name)
        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=shared.name)
        marrow.send(b":tabnew shared.txt\r:vsplit\r")
        marrow.see("[2*]")
        marrow.see(VERTICAL)
        marrow.send(b":bdelete\r")
        close_choice(marrow, shared.name)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, buffer=shared.name)
        marrow.send(b"gtu")
        marrow.status("NORMAL", dirty=False, buffer=shared.name)
        marrow.send(REDO + b"gt")
        marrow.status("NORMAL", dirty=True, buffer=shared.name)
        marrow.send(b":bd\r")
        close_choice(marrow, shared.name)
        marrow.send(b"s")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        assert any(VERTICAL in row for row in marrow.screen.display)
        assert shared.read_bytes() == b"shared!"
        marrow.send(b"iEXCLUSIVE" + ESC)
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.send(b"gt")
        marrow.wait(lambda: "[1*]" in marrow.screen.display[0] and "EXCLUSIVE" in marrow.screen.display[1],
                    "same scratch replaced the last document in the inactive tab")
        marrow.send(b"gtQ")  # Close a split, not its tab or the dirty scratch.
        marrow.wait(lambda: "[2*]" in marrow.screen.display[0]
                    and not any(VERTICAL in row for row in marrow.screen.display), "surviving tab pane")
        marrow.send(W + b"q")
        marrow.wait(lambda: "[2" not in marrow.screen.display[0] and "EXCLUSIVE" in marrow.screen.display[0],
                    "one surviving tab")
        marrow.send(b":tabnew\riFORCE" + ESC)
        marrow.see("FORCE")
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.send(b"ZQ")
        marrow.see("EXCLUSIVE")
        marrow.send(b"Q")
        close_choice(marrow, "EXCLUSIVE")
        marrow.send(b"d")
        close_choice(marrow, "FORCE")
        marrow.send(b"d")
        marrow.finish()
    assert shared.read_bytes() == b"shared!"


def close_burst_and_scratch(binary, root):
    occupied = root / "occupied.txt"
    occupied.write_bytes(b"external")
    target = root / "named scratch.txt"
    with Pty(binary, root, columns=80, rows=11) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b"idraft witness" + ESC)
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        # Data queued with the opening key, explicit Kitty repeats and a
        # bracketed paste cannot authorize a discard or start another command.
        marrow.send(b" ddddd:qa!\r")
        close_choice(marrow, "[Scratch] draft witness")
        marrow.send(b"\x1b[100;1:2u\x1b[200~d:qa!\r\x1b[201~")
        marrow.resize(20, 3)
        marrow.see("Esc Cancel · Resize")
        marrow.send(b"d:s\r")
        marrow.resize(80, 11)
        close_choice(marrow, "[Scratch] draft witness")
        marrow.send(b"d\x03dd:qa!\r")  # Cancel a staged approval in its input burst.
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.see("draft witness")
        marrow.send(b":bd\r")
        close_choice(marrow, "[Scratch] draft witness")
        marrow.send(b"soccupied.txt\r")  # Queued text must not fill or submit the naming prompt.
        marrow.see("Enter Save · Esc Cancel")
        marrow.wait(lambda: any(row.strip(" │") == ":w" for row in marrow.screen.display[:-1]), "empty :w path")
        marrow.send(b"occupied.txt\r")
        marrow.see("Save failed:")
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        assert occupied.read_bytes() == b"external"
        marrow.send(b":bdelete\r")
        close_choice(marrow, "[Scratch] draft witness")
        marrow.send(b"s")
        marrow.see("Enter Save · Esc Cancel")
        marrow.send(b"\x03:qa!\r")  # The naming owner consumes the entire cancel burst.
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.see("draft witness")
        marrow.send(b" d")
        close_choice(marrow, "[Scratch] draft witness")
        marrow.send(b"s")
        marrow.see("Enter Save · Esc Cancel")
        marrow.send(target.name.encode() + b"\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        assert target.read_bytes() == b"draft witness"
        marrow.send(b":qa\r")
        marrow.finish()
    # The first-save history belongs to that scratch, not the fallback.
    with Pty(binary, root, target.name, columns=80, rows=11) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=target.name)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True, buffer=target.name)
        assert not any("draft witness" in row for row in marrow.screen.display[:-1])
        marrow.send(b":qa!\r")
        marrow.finish()


def close_hidden_conflict(binary, root):
    a, b = root / "a.txt", root / "b.txt"
    a.write_bytes(b"original a")
    b.write_bytes(b"original b")
    with Pty(binary, root, a.name, columns=82, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=a.name)
        marrow.send(b"ccdraft A" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=a.name)
        marrow.send(b":e b.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=b.name)
        marrow.send(b"ccdraft B" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=b.name)
        marrow.send(b":tabnew\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b":qall\r")
        close_choice(marrow, a.name)
        marrow.send(b"\x1b[Bd")  # Selection and discard must use separate input bursts.
        close_choice(marrow, b.name)
        marrow.send(b"\x1b[A")
        close_choice(marrow, a.name)
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer=a.name)
        marrow.see("draft A")
        marrow.send(b":qa\r")
        close_choice(marrow, a.name)
        marrow.send(b"dddd")
        close_choice(marrow, b.name)
        b.write_bytes(b"external writer")
        marrow.send(b"s")
        marrow.see("Save failed:")
        marrow.status("NORMAL", dirty=True, buffer=b.name)
        marrow.see("draft B")
        assert a.read_bytes() == b"original a" and b.read_bytes() == b"external writer"
        marrow.send(b"[b")  # Visit the previously staged buffer.
        marrow.status("NORMAL", dirty=True, buffer=a.name)
        marrow.see("draft A")
        marrow.send(b":qa\r")
        close_choice(marrow, a.name)
        marrow.send(b"a")  # Save A, fail B, and retain B's unsaved revision.
        marrow.see("Save failed:")
        marrow.status("NORMAL", dirty=True, buffer=b.name)
        assert a.read_bytes() == b"draft A" and b.read_bytes() == b"external writer"
        marrow.send(b":qa\r")
        close_choice(marrow, b.name)
        marrow.send(b"d")
        marrow.finish()
    assert a.read_bytes() == b"draft A" and b.read_bytes() == b"external writer"


def close_tab_save_all(binary, root):
    home, edit, scratch = (root / name for name in ("home.txt", "edit.txt", "scratch.txt"))
    home.write_bytes(b"outside tab")
    edit.write_bytes(b"inside tab")
    with Pty(binary, root, home.name, columns=84, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=home.name)
        marrow.send(b":tabnew\riHIDDEN SCRATCH" + ESC)
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.send(b":e edit.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=edit.name)
        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=edit.name)
        marrow.send(b":tabclose\r")
        marrow.status("NORMAL", dirty=False, buffer=home.name)
        marrow.send(b"s edit.txt")
        marrow.see("1/3")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer=edit.name)
        marrow.send(b":close\r")
        close_choice(marrow, edit.name)
        marrow.send(b"a")
        marrow.see("Enter Save · Esc Cancel")
        marrow.see("[Scratch] HIDDEN SCRATCH")
        assert edit.read_bytes() == b"inside tab!" and not scratch.exists()
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=False, buffer=edit.name)
        marrow.send(b":close\r")  # The final pane uses the same last-access review.
        close_choice(marrow, "HIDDEN SCRATCH")
        marrow.send(b"a")
        marrow.see("Enter Save · Esc Cancel")
        marrow.send(scratch.name.encode() + b"\r")
        marrow.finish()
        assert scratch.read_bytes() == b"HIDDEN SCRATCH"


def close_progress_and_name_resize(binary, root):
    discard = root / "discard.txt"
    saved = root / "saved.txt"
    target = root / "new-scratch.txt"
    discard.write_bytes(b"discard original")
    saved.write_bytes(b"save original")
    with Pty(binary, root, discard.name, columns=111, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=discard.name)
        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=discard.name)
        marrow.send(b":enew\riSCRATCH TARGET" + ESC)
        marrow.status("NORMAL", dirty=True, buffer="[No Name")
        marrow.send(b":e saved.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=saved.name)
        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=saved.name)
        marrow.send(b":qa\r")
        close_choice(marrow, saved.name)
        marrow.send(b"k")
        close_choice(marrow, "SCRATCH TARGET")
        marrow.send(b"k")
        close_choice(marrow, discard.name)
        marrow.send(b"d")
        close_choice(marrow, "SCRATCH TARGET")
        marrow.see("Discard on close: 1 · Saved: 0")
        marrow.send(b"j")
        close_choice(marrow, saved.name)
        marrow.send(b"s")
        close_choice(marrow, "SCRATCH TARGET")
        progress = "Discard on close: 1 · Saved: 1"
        marrow.see(progress)
        assert discard.read_bytes() == b"discard original"
        assert saved.read_bytes() == b"save original!"

        title = "Tab 1 · 1/1 [Scratch] SCRATCH TARGET"
        draft = f":w {target.name}"

        def name_frame(text, detail):
            lines = marrow.screen.display
            cursor = marrow.screen.cursor
            return (lines[0].removeprefix(title).strip() == detail
                    and lines[0].startswith(title)
                    and "save original!" in lines[1]
                    and "Enter Save · Esc Cancel" in lines[-1]
                    and not cursor.hidden and 1 < cursor.y < len(lines) - 1
                    and lines[cursor.y][:cursor.x].endswith(text))

        marrow.send(b"s")
        marrow.wait(lambda: name_frame(":w ", progress), "full-width target strip and empty naming prompt")
        marrow.send(target.name.encode())
        marrow.wait(lambda: name_frame(draft, progress), "draft and its caret at wide geometry")
        marrow.resize(46, 9)
        marrow.wait(lambda: name_frame(draft, ""), "same target, draft and caret at narrow geometry")
        marrow.resize(20, 2)
        marrow.wait(lambda: marrow.screen.display[-1].startswith("Esc Cancel · Resize"), "Escape visible at tiny geometry")
        # Enter must not submit the valid draft while its target is hidden.
        marrow.send(b"\r")
        marrow.absent_for("NORMAL", seconds=0.15)
        assert not target.exists()
        marrow.resize(46, 9)
        marrow.wait(lambda: name_frame(draft, ""), "draft restored before fresh confirmation")
        marrow.send(b"\x1b[13;1:2u")  # A held Enter is not a new approval after resize.
        marrow.absent_for("NORMAL", seconds=0.15)
        assert name_frame(draft, "") and not target.exists()
        marrow.send(b"\x1b[27u:qa!\r")
        marrow.status("NORMAL", dirty=False, buffer=saved.name)
        marrow.send(b"[b")
        marrow.status("NORMAL", dirty=True, buffer="[No Name")
        marrow.see("SCRATCH TARGET")
        marrow.send(b"[b")
        marrow.status("NORMAL", dirty=True, buffer=discard.name)
        marrow.see("discard original!")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert discard.read_bytes() == b"discard original"
    assert saved.read_bytes() == b"save original!" and not target.exists()


def layout_separators(marrow):
    return {(x, y, glyph) for y, row in enumerate(marrow.screen.display[:-1])
            for x, glyph in enumerate(row) if glyph in (VERTICAL, HORIZONTAL)}


def restore_layout(binary, root):
    project = root / "checkout"
    nested = project / "deep" / "nested"
    nested.mkdir(parents=True)
    # A linked-worktree marker; restore must not resolve or read its operand.
    (project / ".git").write_text("gitdir: ../unavailable-worktree-metadata\n")
    path = project / "shared.txt"
    original = "\n".join(f"line-{i:03d} abcdef" for i in range(1, 125))
    path.write_text(original)
    extras = {"hidden.txt": "hidden-first\nhidden-second", "gone.txt": "gone-first\ngone-second"}
    for name, text in extras.items():
        (project / name).write_text(text)
    geometry = dict(columns=120, rows=24)
    with Pty(binary, nested, "--restore", **geometry) as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        assert not (root / "state" / "marrow" / "workspaces").exists()
        marrow.send(b":e ../../hidden.txt\r2G2l:e ../../shared.txt\r24G2l:vsplit\r65G4l")
        caret(marrow, position="65:5", buffer="shared.txt", side="right")
        marrow.send(b":split ../../gone.txt\r2G")
        caret(marrow, position="2:1", buffer="gone.txt")
        marrow.send(W + b"k" + W + b"9>" + W + b"3+")
        caret(marrow, position="65:5", buffer="shared.txt")
        # Save a non-default vertical divider and a non-default horizontal divider.
        marrow.wait(lambda: any(x < 55 and c == VERTICAL for x, _, c in layout_separators(marrow))
                   and any(y > 13 and c == HORIZONTAL for _, y, c in layout_separators(marrow)), "resized nested splits")
        before = layout_separators(marrow)
        marrow.send(b":tabnew ../../shared.txt\r101G6l")
        caret(marrow, position="101:7", buffer="shared.txt")
        marrow.send(b":qa\r")
        marrow.finish()

    snapshots = root / "state" / "marrow" / "workspaces"
    snapshot, = snapshots.glob("*.bin")
    assert stat.S_IMODE(snapshots.stat().st_mode) == 0o700
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o600
    saved = snapshot.read_bytes()
    assert b"line-001" not in saved

    with Pty(binary, project, **geometry) as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":e hidden.txt\rG:qa\r")
        marrow.finish()
    assert snapshot.read_bytes() == saved

    theme = project / "theme.json"
    theme.write_text('{"foreground":"#112233"}')
    with Pty(binary, project, "--theme", theme, "--restore", **geometry) as marrow:
        caret(marrow, position="101:7", buffer="shared.txt")
        assert b"38;2;17;34;51" in marrow.output, "--theme must apply to the first restored frame"
        marrow.send(b"gt")
        caret(marrow, position="65:5", buffer="shared.txt")
        assert layout_separators(marrow) == before
        marrow.send(W + b"j")
        caret(marrow, position="2:1", buffer="gone.txt")
        marrow.send(W + b"h")
        caret(marrow, position="24:3", buffer="shared.txt", side="left")
        marrow.send(b"[b")
        caret(marrow, position="2:3", buffer="hidden.txt", side="left")
        marrow.send(b"]b")
        caret(marrow, position="24:3", buffer="shared.txt", side="left")
        # Edit one shared instance, see its dirty revision and undo from the
        # other tab; the non-edited windows retain their original line visits.
        marrow.send(b"ggIX" + ESC)
        caret(marrow, position="1:1", buffer="shared.txt", dirty=True)
        marrow.send(b"gt")
        caret(marrow, position="101:7", buffer="shared.txt", dirty=True)
        marrow.send(b"u")
        caret(marrow, position="1:1", buffer="shared.txt")
        marrow.send(b"101G6lgt" + W + b"l")
        caret(marrow, position="65:5", buffer="shared.txt")
        marrow.send(b":qa\r")
        marrow.finish()
    assert path.read_text() == original

    (project / "gone.txt").unlink()
    path.write_text("👩‍💻é")
    with Pty(binary, nested, "--restore", **geometry) as marrow:
        marrow.see("Workspace skipped 1: gone.txt")
        caret(marrow, position="1:1", buffer="shared.txt")
        marrow.send(b"l")
        caret(marrow, position="1:3", buffer="shared.txt")
        assert VERTICAL in "".join(marrow.screen.display) and HORIZONTAL not in "".join(marrow.screen.display)
        marrow.send(b":qa!\r")
        marrow.finish()
    assert not (project / "gone.txt").exists()


def restore_eligibility(binary, root):
    project = root / "project"
    project.mkdir()
    other = root / "other"
    other.mkdir()
    (project / "keep.txt").write_text("one\ntwo\nkeep third")
    (project / "behind.txt").write_text("behind the tool\nsecond behind the tool")
    (project / "replace.txt").write_text("not a redirect")
    (project / "pipe.txt").write_text("not a pipe")
    (project / "sub").mkdir()
    (project / "sub" / "redirect.txt").write_text("regular")
    (other / "outside.txt").write_text("OUTSIDE-DATA")
    with Pty(binary, project, "--restore", columns=120, rows=20) as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":e keep.txt\r3G2lIUNSAVED-TEXT\x1b[27u0:vsplit ../other/outside.txt\r")
        caret(marrow, position="1:1", buffer="outside.txt")
        marrow.send(b":tabnew replace.txt\r:tabnew pipe.txt\r:tabnew sub/redirect.txt\r:tabnew never-written\r")
        caret(marrow, position="1:1", buffer="never-written")
        marrow.send(b":e ../other/outside.txt\r:tabnew behind.txt\r2G:explore\r")
        marrow.see("NORMAL Explorer")
        marrow.send(b":tabnew\riUNSAVED-SCRATCH\x1b[27u:project ../other\r")
        marrow.see("[pin:")
        marrow.send(b":qa\r")
        marrow.see("s Save · d Discard")
        marrow.send(b"\x03")
        marrow.see("Close canceled")
        assert not list((root / "state" / "marrow" / "workspaces").glob("*.bin"))
        marrow.send(b":qa!\r")
        marrow.finish()
    replace = project / "replace.txt"
    replace.unlink()
    replace.symlink_to(other / "outside.txt")
    pipe = project / "pipe.txt"
    pipe.unlink()
    pipe.parent.joinpath("sub").rename(project / "original-sub")
    (other / "redirect.txt").write_text("REDIRECTED-DATA")
    (project / "sub").symlink_to(other, target_is_directory=True)
    (project / "never-written").write_text("CREATED-LATER")
    # Opening a FIFO must not block startup, even without a writer.
    os.mkfifo(pipe)
    snapshot, = (root / "state" / "marrow" / "workspaces").glob("*.bin")
    saved = snapshot.read_bytes()
    for excluded in (b"outside.txt", b"never-written", b"UNSAVED-", b"../other", b"pin:"):
        assert excluded not in saved
    with Pty(binary, other, "--restore") as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":qa\r")
        marrow.finish()
    with Pty(binary, project, "--restore", columns=120, rows=20) as marrow:
        marrow.see("Workspace skipped 3:")
        caret(marrow, position="3:1", buffer="keep.txt")
        marrow.see("keep third")
        for forbidden in ("OUTSIDE-DATA", "UNSAVED-", "CREATED-LATER", "REDIRECTED-DATA", VERTICAL):
            assert all(forbidden not in row for row in marrow.screen.display)
        marrow.send(b"2gt")
        caret(marrow, position="2:1", buffer="behind.txt")
        marrow.see("second behind the tool")
        marrow.send(b"3gt")
        marrow.see("No such tab")
        marrow.send(b":qa\r")
        marrow.finish()
    assert (project / "keep.txt").read_text() == "one\ntwo\nkeep third"


def restore_state_guard(binary, root):
    (root / "a.txt").write_text("a-first\na-second")
    (root / "b.txt").write_text("b-first\nb-second")
    with Pty(binary, root, "--restore", columns=100) as first, Pty(binary, root, "--restore", columns=100) as stale:
        caret(first, position="1:1", buffer="[No Name]")
        caret(stale, position="1:1", buffer="[No Name]")
        first.send(b":e a.txt\r2G")
        caret(first, position="2:1", buffer="a.txt")
        stale.send(b":e b.txt\r2G")
        caret(stale, position="2:1", buffer="b.txt")
        first.send(b":qa\r")
        first.finish()
        stale.send(b":qa!\r")
        stale.finish()
        assert b"another session or process changed this workspace" in stale.output
    snapshot, = (root / "state" / "marrow" / "workspaces").glob("*.bin")
    original = snapshot.read_bytes()
    with Pty(binary, root, "--restore") as marrow:
        caret(marrow, position="2:1", buffer="a.txt")
        marrow.child.kill()
    assert snapshot.read_bytes() == original

    for payload in (b"unsupported-version", original.replace(b"a.txt", b"../xx")):
        assert payload != original
        snapshot.write_bytes(payload)
        with Pty(binary, root, "--restore", columns=100) as marrow:
            caret(marrow, position="1:1", buffer="[No Name]")
            marrow.see("Cannot restore workspace")
            marrow.send(b":e b.txt\r:qa\r")
            marrow.finish()
        assert snapshot.read_bytes() == payload
    redirected = root / "redirected.bin"
    snapshot.rename(redirected)
    redirected.write_bytes(original)
    snapshot.symlink_to(redirected)
    with Pty(binary, root, "--restore", columns=100) as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.see("Cannot restore workspace")
        marrow.send(b":qa\r")
        marrow.finish()
    assert snapshot.is_symlink() and redirected.read_bytes() == original


def restore_options(binary, root):
    help = subprocess.run([binary, "--help"], cwd=root, capture_output=True, check=True).stdout
    assert b"--restore" in help
    for args in (("--restore", "ordinary.txt"), ("https://example.invalid/", "--restore"),
                 ("--restore", "--last-file"), ("--agent", "--restore"), ("--restore", "--restore")):
        # These must fail before entering raw mode, dispatching services, or
        # falling through to replay, even when stdin and stdout really are ttys.
        with Pty(binary, root, *args, columns=100) as marrow:
            assert marrow.child.wait(timeout=5) == 1
            marrow.read()
            assert b"usage: marrow" in marrow.output and b"\x1b[?1049h" not in marrow.output
    (root / "--restore").write_text("literal filename")
    with Pty(binary, root, "--", "--restore") as marrow:
        caret(marrow, position="1:1", buffer="--restore")
        marrow.see("literal filename")
        marrow.send(b":qa\r")
        marrow.finish()
    assert not (root / "state" / "marrow" / "workspaces").exists()


def restore_named(binary, root):
    def quick(*args, data=None):
        env = os.environ.copy()
        env.pop("MARROW_SOCKET", None)
        result = subprocess.run([binary, "ctl", "quickfix", *args], cwd=root, env=env,
                                input=json.dumps(data) if data else "", text=True, capture_output=True, timeout=6)
        assert result.returncode == 0, (args, result.stderr)
        return json.loads(result.stdout)

    (root / "one").write_text("first\nsecond\n")
    (root / "two").write_text("second tab\n")
    with Pty(binary, root, "--restore", "--listen", columns=100, rows=18) as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        marrow.send(b":e one\riPRIVATE-DRAFT\x1b[27u0")
        caret(marrow, position="1:1", buffer="one", dirty=True)
        tour = quick("create", "--name", "Tour")["id"]
        target = ("--id", str(tour))
        rows = [dict(path=str(root / "one"), line=i, column=1, description=f"Step {i}") for i in (1, 2)]
        quick("append", *target, data=rows)
        quick("activate", *target)
        marrow.send(b"]Q")
        caret(marrow, position="2:1", buffer="one", dirty=True)
        assert quick("inspect")["selected"] == 2
        marrow.send(b":tabnew two\r")
        caret(marrow, position="1:1", buffer="two")
        quick("activate", *target)
        quick("rename", *target, "--name", "Review")
        marrow.send(b":qa!\r")
        marrow.finish()

    snapshot, = (root / "state/marrow/workspaces").glob("*.bin")
    assert b"PRIVATE-DRAFT" not in snapshot.read_bytes()
    with Pty(binary, root, "--listen") as marrow:
        caret(marrow, position="1:1", buffer="[No Name]")
        assert quick("list") == []
        marrow.send(b":qa\r")
        marrow.finish()

    with Pty(binary, root, "--restore", "--listen", columns=100, rows=18) as marrow:
        caret(marrow, position="1:1", buffer="two")
        assert quick("inspect") == dict(id=tour, name="Review", entries=rows, selected=1)
        marrow.send(b"gt")
        caret(marrow, position="2:1", buffer="one")
        assert quick("inspect") == dict(id=tour, name="Review", entries=rows, selected=2)
        assert quick("append", *target, data=rows)["skipped"] == 2
        marrow.send(b":qa\r")
        marrow.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-windows-") as temp:
        cases = (independent_views, file_and_tab_commands, tab_row_layout, project_status_paths, search_and_shared_substitute,
                 syntax_and_special_keys, split_preflight, persisted_split_caret, shell_over_document_panes,
                 viewport_positioning, unwrapped_paging, unwrapped_screen_motions, wrapped_screen_operator,
                 bracket_blank_lines_shared_edit, last_access_close, close_burst_and_scratch,
                 close_hidden_conflict, close_tab_save_all, close_progress_and_name_resize,
                 restore_layout, restore_eligibility, restore_state_guard, restore_options)
        for case in cases:
            with pty.isolated_case(Path(temp).resolve(), case.__name__) as root:
                case(binary, root)
    # Keep the control socket below the platform's Unix path limit.
    with tempfile.TemporaryDirectory(dir="/tmp") as temp, pty.isolated_case(Path(temp).resolve(), "qf") as root:
        restore_named(binary, root)
    print("Blood Marrow window, tab, shared-edit, and syntax PTY checks passed")


if __name__ == "__main__":
    main()
