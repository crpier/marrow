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

spec = importlib.util.spec_from_file_location("den_windows_pty", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b"
CTRL_C = b"\x03"
CTRL_W = b"\x17"
DOWN = b"\x1b[B"


def cell(den, x, y, glyph):
    den.wait(lambda: (den.screen.cursor.x, den.screen.cursor.y) == (x, y)
             and not den.screen.cursor.hidden and den.screen.buffer[y][x].data == glyph,
             f"visible caret on {glyph!r} at ({x}, {y})")


def quit(den):
    den.send(b":qa!\r")
    den.finish()


def editing(binary, root):
    path = root / "a.md"
    first = "  abcdefghijklmnopqrs"
    second = "界e\u03019\tWxyzABCDEFGHIJK"
    third = "23456END"
    original = f"{first}{second}{third}\r\nQ\r\n\r\n0123456789LONG\r\n".encode()
    path.write_bytes(original)
    with windows.Pty(binary, root, path.name, columns=24, rows=11) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        assert den.screen.display[0] == f"1 {first} "
        assert den.screen.display[1].startswith("    界é9 WxyzABCDEFGHIJK"), den.screen.display
        assert den.screen.display[2].startswith("    23456END"), den.screen.display
        den.send(b"5l")
        cell(den, 7, 0, "d")
        den.send(b"j")
        cell(den, 7, 1, "9")
        den.send(b"2j")
        cell(den, 2, 3, "Q")
        den.send(b"j")
        cell(den, 2, 4, " ")
        den.send(b"j")
        cell(den, 7, 5, "5")
        den.send(b"4k")
        cell(den, 7, 1, "9")
        den.send(b"k")
        cell(den, 7, 0, "d")
        den.send(b"gjgk")
        # A following logical arrow must cross the whole first line.
        den.send(DOWN)
        cell(den, 2, 3, "Q")
        den.send(b"gg0vj")
        cell(den, 4, 1, "界")
        assert den.screen.buffer[0][4].bg == "494d64"
        assert den.screen.buffer[0][23].bg == "24273a"  # unused gap before the wide glyph
        assert den.screen.buffer[1][4].bg == "494d64"
        den.send(b"d")
        den.status("NORMAL", dirty=True, position="1:1")
        den.cursor_on("é")
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        den.cursor_on("界")
        # dj still deletes both *logical* lines even though j alone stops at 界.
        den.send(b"gg0dj")
        den.status("NORMAL", dirty=True, position="1:1")
        assert den.screen.display[1].startswith("1 0123456789LONG"), den.screen.display
        den.send(b"u")
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"A!" + ESC)
        den.status("NORMAL", dirty=True)
        den.cursor_on("!")
        den.resize(14, 8)
        cell(den, 3, 3, "!")
        assert den.screen.display[2].endswith("56EN") and den.screen.display[3].startswith("  D!")
        den.send(b":wq\r")
        den.finish()
    assert path.read_bytes() == original.replace(b"END\r\n", b"END!\r\n", 1)


def exact_fill(binary, root):
    path = root / "a.markdown"
    path.write_bytes(b"0123456789ABCDEFGHIJKL\r\nnext")
    with windows.Pty(binary, root, path.name, columns=24, rows=8) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"A")
        cell(den, 2, 1, " ")
        assert den.screen.display[1] == " " * 24
        den.send(b"X")
        cell(den, 3, 1, " ")
        assert den.screen.display[1].startswith("  X")
        den.send(ESC)
        cell(den, 2, 1, "X")
        den.send(b":wq\r")
        den.finish()
    assert path.read_bytes() == b"0123456789ABCDEFGHIJKLX\r\nnext"


def paging_and_block(binary, root):
    path = root / "a.md"
    path.write_text("abcdefghijklmnopqrstuv" + "ABCDEFGHIJKLMNOPQRSTUV" + "XY\n"
                    + "0123456789abcdefghijkl" + "0123456789ABCDEFGHIJKL" + "zz\n"
                    + "end\n")
    with windows.Pty(binary, root, path.name, columns=24, rows=6) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"\x04")  # half-page advances two display rows, not two lines
        den.cursor_on("X")
        den.status("NORMAL", dirty=False, position="1:45")
        den.send(b"\x15")
        cell(den, 2, 0, "a")
        den.send(b"\x06")  # full page (height minus two)
        den.status("NORMAL", dirty=False, position="2:1")
        den.cursor_on("0")
        den.send(b"\x02ggjM")  # H/M/L use the current screen rows without an intervening paint.
        den.cursor_on("X")
        den.send(b"H")
        cell(den, 2, 0, "a")
        den.send(b"4l\x16j")
        den.cursor_on("E")
        den.status("VISUAL BLOCK", dirty=False, position="1:27")
        den.send(b"j")
        # A virtual Block caret on the short last continuation does not
        # lose column five; the next logical row stretches to that column.
        den.status("VISUAL BLOCK", dirty=False, position="1:49")
        den.send(b"j")
        den.cursor_on("4")
        den.status("VISUAL BLOCK", dirty=False, position="2:5")
        den.send(ESC)
        den.status("NORMAL", dirty=False, position="2:5")
        quit(den)


def split_and_owners(binary, root):
    source = root / "other.txt"
    source.write_text("Q" * 28 + "LEFT-TAIL" + "!" * 32 + "\nSECOND\n")
    with windows.Pty(binary, root, source.name, columns=61, rows=10) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"j")
        den.cursor_on("S")
        den.send(b"ggyowj")
        den.cursor_on("!")  # End of the first physical segment is not the next logical line.
        den.send(b"gg0yowj")
        den.cursor_on("S")
        den.send(b"gg0]ow" + CTRL_W + b"v")
        windows.caret(den, position="1:1", side="right")
        windows.see_in_half(den, "LEFT-TAIL", 0)
        windows.see_in_half(den, "LEFT-TAIL", 1)
        den.send(b"j")
        windows.caret(den, position="1:29", side="right")
        den.cursor_on("L")
        den.send(b"[owj")
        windows.caret(den, position="2:6", side="right")
        windows.see_in_half(den, "LEFT-TAIL", 0)
        assert all("LEFT-TAIL" not in row for row in windows.halves(den)[1])
        den.send(CTRL_W + b"hgg")
        windows.caret(den, position="1:1", side="left")
        # Prompt input owns literal text; its keys must not change the pane.
        den.send(b":yow")
        den.see(":yow")
        den.send(CTRL_C + b"j")
        windows.caret(den, position="1:29", side="left")
        den.cursor_on("L")
        den.resize(43, 9)
        den.cursor_on("L")
        assert den.screen.cursor.x < den.screen.columns // 2
        den.send(CTRL_W + b"lgg" + b"j")
        windows.caret(den, position="2:1", side="right")
        den.cursor_on("S")
        quit(den)


def git(binary, root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    path = root / "a.md"
    path.write_text("old\nlast\n")
    subprocess.run(["git", "-C", str(root), "add", path.name], check=True)
    path.write_text("a" * 28 + "THROUGH" + "b" * 21 + "TAIL\nlast\n")
    with windows.Pty(binary, root, path.name, columns=30, rows=8) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"mz")
        den.wait(lambda: den.screen.display[0][1] == "z" and den.screen.display[1][1] == "┃"
                 and den.screen.display[2][1] == "┃", "mark on first row and Git bars on continuations")
        den.send(b"/THROUGH\r")
        den.cursor_on("T")
        assert den.screen.buffer[1][2].bg == "455c6d"
        den.resize(74, 8)
        den.send(b":gitdiff --here --unified\r")
        den.see("Git diff · Index → Working")
        den.send(b"]ow")
        den.see("Soft wrap is unavailable")
        den.send(b"gg0j")
        den.cursor_on("l")
        quit(den)


def widget_and_terminal_owners(binary, root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    source = root / "a.md"
    source.write_text("x" * 50 + "NEXT-SEGMENT\nlogical end\n")
    subprocess.run(["git", "-C", str(root), "add", source.name], check=True)
    shell = root / "fake-shell"
    shell.write_text("#!/bin/sh\nPS1='WRAP-SHELL> '; export PS1; exec /bin/sh\n")
    shell.chmod(0o700)
    config = root / "config" / "den"
    config.mkdir()
    (config / "config.toml").write_text('shell = "./fake-shell"\n')
    with windows.Pty(binary, root, source.name, columns=52, rows=10) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"sf")
        den.see("Files")
        den.send(b"yow")
        den.see("yow")
        den.send(CTRL_C)
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b":term\r")
        den.see("WRAP-SHELL>")
        den.send(b"printf 'owner:%s\\n' yow\r")
        den.see("owner:yow")
        den.send(b"\x1c\x0e:stop\r")
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"j")
        cell(den, 2, 1, "N")
        quit(den)


def default_git_message(binary, root):
    (root / "COMMIT_EDITMSG").write_text("a" * 22 + "WRAPPED\nshort\n")
    (root / "plain.rs").write_text("q" * 22 + "NO-WRAP\nlast\n")
    with windows.Pty(binary, root, "COMMIT_EDITMSG", columns=24, rows=8) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"j")
        cell(den, 2, 1, "W")
        den.resize(63, 9)
        den.send(b":vsplit plain.rs\r")
        windows.caret(den, position="1:1", side="right", buffer="plain.rs")
        den.send(b"j")
        windows.caret(den, position="2:1", side="right")
        den.cursor_on("l")
        quit(den)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-blood-wrap-") as temp:
        for scenario in (editing, exact_fill, paging_and_block, split_and_owners, git,
                         widget_and_terminal_owners, default_git_message):
            with windows.pty.isolated_case(Path(temp), scenario.__name__) as root:
                scenario(binary, root)
    print("Blood Den live wrap PTY checks passed")


if __name__ == "__main__":
    main()
