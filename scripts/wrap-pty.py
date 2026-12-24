#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise live soft wrap through the real terminal protocol and saved bytes."""

import argparse
import importlib.util
from pathlib import Path
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location("marrow_windows_pty", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b"
CTRL_C = b"\x03"
CTRL_W = b"\x17"
DOWN = b"\x1b[B"


def cell(marrow, x, y, glyph):
    marrow.wait(lambda: (marrow.screen.cursor.x, marrow.screen.cursor.y) == (x, y)
             and not marrow.screen.cursor.hidden and marrow.screen.buffer[y][x].data == glyph,
             f"visible caret on {glyph!r} at ({x}, {y})")


def quit(marrow):
    marrow.send(b":qa!\r")
    marrow.finish()


def editing(binary, root):
    path = root / "a.md"
    first = "  abcdefghijklmnopqrs"
    second = "界e\u03019\tWxyzABCDEFGHIJK"
    third = "23456END"
    original = f"{first}{second}{third}\r\nQ\r\n\r\n0123456789LONG\r\n".encode()
    path.write_bytes(original)
    with windows.Pty(binary, root, path.name, columns=24, rows=11) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        assert marrow.screen.display[0] == f"1 {first} "
        assert marrow.screen.display[1].startswith("    界é9 WxyzABCDEFGHIJK"), marrow.screen.display
        assert marrow.screen.display[2].startswith("    23456END"), marrow.screen.display
        marrow.send(b"5l")
        cell(marrow, 7, 0, "d")
        marrow.send(b"j")
        cell(marrow, 7, 1, "9")
        marrow.send(b"2j")
        cell(marrow, 2, 3, "Q")
        marrow.send(b"j")
        cell(marrow, 2, 4, " ")
        marrow.send(b"j")
        cell(marrow, 7, 5, "5")
        marrow.send(b"4k")
        cell(marrow, 7, 1, "9")
        marrow.send(b"k")
        cell(marrow, 7, 0, "d")
        marrow.send(b"gjgk")
        # A following logical arrow must cross the whole first line.
        marrow.send(DOWN)
        cell(marrow, 2, 3, "Q")
        marrow.send(b"gg0vj")
        cell(marrow, 4, 1, "界")
        assert marrow.screen.buffer[0][4].bg == "494d64"
        assert marrow.screen.buffer[0][23].bg == "24273a"  # unused gap before the wide glyph
        assert marrow.screen.buffer[1][4].bg == "494d64"
        marrow.send(b"d")
        marrow.status("NORMAL", dirty=True, position="1:1")
        marrow.cursor_on("é")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.cursor_on("界")
        # dj still deletes both *logical* lines even though j alone stops at 界.
        marrow.send(b"gg0dj")
        marrow.status("NORMAL", dirty=True, position="1:1")
        assert marrow.screen.display[1].startswith("1 0123456789LONG"), marrow.screen.display
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.cursor_on("!")
        marrow.resize(14, 8)
        cell(marrow, 3, 3, "!")
        assert marrow.screen.display[2].endswith("56EN") and marrow.screen.display[3].startswith("  D!")
        marrow.send(b":wq\r")
        marrow.finish()
    assert path.read_bytes() == original.replace(b"END\r\n", b"END!\r\n", 1)


def exact_fill(binary, root):
    path = root / "a.markdown"
    path.write_bytes(b"0123456789ABCDEFGHIJKL\r\nnext")
    with windows.Pty(binary, root, path.name, columns=24, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"A")
        cell(marrow, 2, 1, " ")
        assert marrow.screen.display[1] == " " * 24
        marrow.send(b"X")
        cell(marrow, 3, 1, " ")
        assert marrow.screen.display[1].startswith("  X")
        marrow.send(ESC)
        cell(marrow, 2, 1, "X")
        marrow.send(b":wq\r")
        marrow.finish()
    assert path.read_bytes() == b"0123456789ABCDEFGHIJKLX\r\nnext"


def paging_and_block(binary, root):
    path = root / "a.md"
    path.write_text("abcdefghijklmnopqrstuv" + "ABCDEFGHIJKLMNOPQRSTUV" + "XY\n"
                    + "0123456789abcdefghijkl" + "0123456789ABCDEFGHIJKL" + "zz\n"
                    + "end\n")
    with windows.Pty(binary, root, path.name, columns=24, rows=6) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"\x04")  # half-page advances two display rows, not two lines
        marrow.cursor_on("X")
        marrow.status("NORMAL", dirty=False, position="1:45")
        marrow.send(b"\x15")
        cell(marrow, 2, 0, "a")
        marrow.send(b"\x06")  # full page (height minus two)
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.cursor_on("0")
        marrow.send(b"\x02ggjM")  # H/M/L use the current screen rows without an intervening paint.
        marrow.cursor_on("X")
        marrow.send(b"H")
        cell(marrow, 2, 0, "a")
        marrow.send(b"4l\x16j")
        marrow.cursor_on("E")
        marrow.status("VISUAL BLOCK", dirty=False, position="1:27")
        marrow.send(b"j")
        # A virtual Block caret on the short last continuation does not
        # lose column five; the next logical row stretches to that column.
        marrow.status("VISUAL BLOCK", dirty=False, position="1:49")
        marrow.send(b"j")
        marrow.cursor_on("4")
        marrow.status("VISUAL BLOCK", dirty=False, position="2:5")
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=False, position="2:5")
        quit(marrow)


def split_and_owners(binary, root):
    source = root / "other.txt"
    source.write_text("Q" * 28 + "LEFT-TAIL" + "!" * 32 + "\nSECOND\n")
    with windows.Pty(binary, root, source.name, columns=61, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"j")
        marrow.cursor_on("S")
        marrow.send(b"ggyowj")
        marrow.cursor_on("!")  # End of the first physical segment is not the next logical line.
        marrow.send(b"gg0yowj")
        marrow.cursor_on("S")
        marrow.send(b"gg0]ow" + CTRL_W + b"v")
        windows.caret(marrow, position="1:1", side="right")
        windows.see_in_half(marrow, "LEFT-TAIL", 0)
        windows.see_in_half(marrow, "LEFT-TAIL", 1)
        marrow.send(b"j")
        windows.caret(marrow, position="1:29", side="right")
        marrow.cursor_on("L")
        marrow.send(b"[owj")
        windows.caret(marrow, position="2:6", side="right")
        windows.see_in_half(marrow, "LEFT-TAIL", 0)
        assert all("LEFT-TAIL" not in row for row in windows.halves(marrow)[1])
        marrow.send(CTRL_W + b"hgg")
        windows.caret(marrow, position="1:1", side="left")
        # Prompt input owns literal text; its keys must not change the pane.
        marrow.send(b":yow")
        marrow.see(":yow")
        marrow.send(CTRL_C + b"j")
        windows.caret(marrow, position="1:29", side="left")
        marrow.cursor_on("L")
        marrow.resize(43, 9)
        marrow.cursor_on("L")
        assert marrow.screen.cursor.x < marrow.screen.columns // 2
        marrow.send(CTRL_W + b"lgg" + b"j")
        windows.caret(marrow, position="2:1", side="right")
        marrow.cursor_on("S")
        quit(marrow)


def git(binary, root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    path = root / "a.md"
    path.write_text("old\nlast\n")
    subprocess.run(["git", "-C", str(root), "add", path.name], check=True)
    path.write_text("a" * 28 + "THROUGH" + "b" * 21 + "TAIL\nlast\n")
    with windows.Pty(binary, root, path.name, columns=30, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"mz")
        marrow.wait(lambda: marrow.screen.display[0][1] == "z" and marrow.screen.display[1][1] == "┃"
                 and marrow.screen.display[2][1] == "┃", "mark on first row and Git bars on continuations")
        marrow.send(b"/THROUGH\r")
        marrow.cursor_on("T")
        assert marrow.screen.buffer[1][2].bg == "455c6d"
        marrow.resize(74, 8)
        marrow.send(b":gitdiff --here --unified\r")
        marrow.see("Git diff · Index → Working")
        marrow.send(b"]ow")
        marrow.see("Soft wrap is unavailable")
        marrow.send(b"gg0j")
        marrow.cursor_on("l")
        quit(marrow)


def widget_and_terminal_owners(binary, root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    source = root / "a.md"
    source.write_text("x" * 50 + "NEXT-SEGMENT\nlogical end\n")
    subprocess.run(["git", "-C", str(root), "add", source.name], check=True)
    shell = root / "fake-shell"
    shell.write_text("#!/bin/sh\nPS1='WRAP-SHELL> '; export PS1; exec /bin/sh\n")
    shell.chmod(0o700)
    config = root / "config" / "marrow"
    config.mkdir()
    (config / "config.toml").write_text('shell = "./fake-shell"\n')
    with windows.Pty(binary, root, source.name, columns=52, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"sf")
        marrow.see("Files")
        marrow.send(b"yow")
        marrow.see("yow")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":term\r")
        marrow.see("WRAP-SHELL>")
        marrow.send(b"printf 'owner:%s\\n' yow\r")
        marrow.see("owner:yow")
        marrow.send(b"\x1c\x0e:stop\r")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"j")
        cell(marrow, 2, 1, "N")
        quit(marrow)


def default_git_message(binary, root):
    (root / "COMMIT_EDITMSG").write_text("a" * 22 + "WRAPPED\nshort\n")
    (root / "plain.rs").write_text("q" * 22 + "NO-WRAP\nlast\n")
    with windows.Pty(binary, root, "COMMIT_EDITMSG", columns=24, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"j")
        cell(marrow, 2, 1, "W")
        marrow.resize(63, 9)
        marrow.send(b":vsplit plain.rs\r")
        windows.caret(marrow, position="1:1", side="right", buffer="plain.rs")
        marrow.send(b"j")
        windows.caret(marrow, position="2:1", side="right")
        marrow.cursor_on("l")
        quit(marrow)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-blood-wrap-") as temp:
        for scenario in (editing, exact_fill, paging_and_block, split_and_owners, git,
                         widget_and_terminal_owners, default_git_message):
            with windows.pty.isolated_case(Path(temp), scenario.__name__) as root:
                scenario(binary, root)
    print("Blood Marrow live wrap PTY checks passed")


if __name__ == "__main__":
    main()
