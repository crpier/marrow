#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise live soft wrap through the real terminal protocol and saved bytes."""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("marrow_windows_pty", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b"
CTRL_C = b"\x03"
CTRL_W = b"\x17"
DOWN = b"\x1b[B"
WIDE_SPELL_CHOICE = "界" * 29 + "字"  # 60 display cells, 90 UTF-8 bytes.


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
        marrow.send(b"qa\x04q")
        marrow.status("NORMAL", dirty=False, position="1:45")
        marrow.send(b"gg0")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"@a")
        marrow.status("NORMAL", dirty=False, position="1:45")
        marrow.send(b"gg0")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"\x06")  # full page (height minus two)
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.cursor_on("0")
        marrow.send(b"\x02ggjM")  # H/M/L use the current screen rows without an intervening paint.
        marrow.cursor_on("X")
        marrow.send(b"H")
        cell(marrow, 2, 0, "a")
        marrow.send(b"qbMq")
        marrow.status("NORMAL", dirty=False, position="1:45")
        marrow.send(b"H")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"@b")
        marrow.status("NORMAL", dirty=False, position="1:45")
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
        marrow.send(b":yow yos z= zg")
        marrow.see(":yow yos z= zg")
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
        marrow.send(b"printf 'owner:%s\\n' 'yow yos z= zg'\r")
        marrow.see("owner:yow yos z= zg")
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


def macro_scroll_reversal(binary, root):
    for extension in ("txt", "md"):
        path = root / f"turns.{extension}"
        path.write_text("".join(f"{n:02} " + "x" * 58 + "\n" for n in range(1, 60)))
        with windows.Pty(binary, root, path.name, columns=30, rows=13) as marrow:
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.send(b"qa15j")
            marrow.wait(lambda: marrow.screen.cursor.y == 7, "scroll to lower context boundary")
            marrow.send(b"kq")
            marrow.wait(lambda: marrow.screen.cursor.y == 6, "reverse one screen row")
            visible = marrow.screen.display[:12]
            marrow.send(b"gg0zt")
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.send(b"@a")
            marrow.wait(lambda: marrow.screen.cursor.y == 6 and marrow.screen.display[:12] == visible,
                        "macro preserves the scroll caused by its intermediate motion")
            quit(marrow)


def wrapped_viewport_positioning(binary, root):
    path = root / "position.md"
    original = "".join(f"  {n:02}" + "a" * 17 + "B" + "b" * 20 + "C" + "c" * 20 + "Dend\r\n"
                       for n in range(1, 25)).encode()
    path.write_bytes(original)
    with windows.Pty(binary, root, path.name, columns=24, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"12Gj2lzt")
        cell(marrow, 6, 4, "b")
        marrow.status("NORMAL", dirty=False, position="12:24")
        assert marrow.screen.display[0].lstrip().startswith("B")
        for keys, y in [(b"zz", 5), (b"zb", 7)]:
            marrow.send(keys)
            cell(marrow, 6, y, "b")
            marrow.status("NORMAL", dirty=False, position="12:24")
        marrow.send(b"qa13zzq")
        cell(marrow, 6, 5, "b")
        marrow.status("NORMAL", dirty=False, position="13:24")
        marrow.send(b"12zt")
        cell(marrow, 6, 4, "b")
        marrow.send(b"@a")
        cell(marrow, 6, 5, "b")
        marrow.status("NORMAL", dirty=False, position="13:24")
        # A subsequent motion must not move the anchor of the recorded zz.
        marrow.send(b"qbzzjq")
        cell(marrow, 6, 6, "c")
        marrow.send(b"kzt")
        cell(marrow, 6, 4, "b")
        marrow.send(b"@b")
        cell(marrow, 6, 6, "c")
        marrow.send(b"kzz")
        cell(marrow, 6, 5, "b")
        marrow.send(b"v14z-")
        cell(marrow, 5, 7, "1")
        marrow.status("VISUAL", dirty=False, position="14:3")
        assert marrow.screen.buffer[4][6].bg == "494d64"  # The anchor is still on the previous line.
        marrow.send(CTRL_C + b"24z.")
        cell(marrow, 5, 5, "2")
        marrow.status("NORMAL", dirty=False, position="24:3")
        marrow.send(b":qa\r")
        marrow.finish()
    assert path.read_bytes() == original


def fake_spell(root):
    tools = root / "tools"
    tools.mkdir()
    for name in ("git", "rg"):
        resolved = shutil.which(name)
        if resolved:
            (tools / name).symlink_to(Path(resolved).resolve(strict=True))
    dictionary = root / "dictionary"
    dictionary.mkdir()
    fake = tools / "hunspell"
    fake.write_text(f"#!{sys.executable}\n" + f"""
import os
from pathlib import Path
import re
import sys
import time
root = Path({str(root)!r})
mode, *args = sys.argv[1:]
assert args == ['-i', 'UTF-8', '--no-default-personal'], args
assert os.getcwd() == '/' and 'HOME' not in os.environ and 'WORDLIST' not in os.environ
assert os.environ.get('DICPATH') == {str(dictionary)!r}
raw = sys.stdin.buffer.read().decode('utf-8')
words = raw.splitlines()
assert raw.endswith('\\n') and words
if mode == '-a':
    assert len(words) == 1 and words[0].startswith('^')
    words[0] = words[0][1:]
assert all(re.fullmatch(r"[^\\W\\d_][^\\W\\d_']*(?:'[^\\W\\d_]+)*", word) for word in words), words
with (root / 'requests').open('a') as log:
    print(mode, *words, file=log)
if mode == '-w' and (root / 'slow-check').exists():
    (root / 'slow-check').unlink()
    (root / 'checking').write_text(str(os.getpid()))
    time.sleep(1)
if mode == '-a' and (root / 'slow-guess').exists():
    (root / 'slow-guess').unlink()
    (root / 'guessing').write_text(str(os.getpid()))
    time.sleep(10)
if (root / 'oversize').exists():
    print('x' * 32768)
elif (root / 'malformed').exists():
    print('not a protocol record')
elif mode == '-w':
    bad = {{'wrld', 'lable', 'caféé', 'badcode', 'badpath', 'badcomment', 'badpatch', 'privword', 'otherword',
            'recieve', 'wideword'}}
    for word in words:
        if word in bad:
            sys.stdout.buffer.write(word.encode('utf-8') + b'\\n')
else:
    print('@(#) Fake Hunspell')
    guesses = {{'recieve': ('receive', 'relieve'), 'wideword': ('word', {WIDE_SPELL_CHOICE!r})}}
    options = guesses.get(words[0], ('world', 'World', 'world', 'world wide'))
    print(f'& {{words[0]}} {{len(options)}} 1: {{", ".join(options)}}')
    print()
""")
    fake.chmod(0o700)
    return {"PATH": f".:relative:{tools}", "DICPATH": f".:relative:{dictionary}", "WORDLIST": "unsafe",
            "MARROW_SPELL": "on", "MARROW_LSP": "off", "PYTHONDONTWRITEBYTECODE": "1"}


def word_cells(marrow, word, row, start=0):
    at = marrow.screen.display[row].find(word, start)
    return [] if at < 0 else [marrow.screen.buffer[row][x] for x in range(at, at + len(word))]


def spell_mark(marrow, word, row, *, marked=True, start=0):
    def matches():
        cells = word_cells(marrow, word, row, start)
        return cells and all(c.underscore == marked for c in cells)
    marrow.wait(matches, f"{word} {'underlined' if marked else 'not underlined'} in row {row} after {start}")


def spell_markdown(binary, root):
    path = root / "source.md"
    original = ("wrld and `badcode` and [lable](badpath)\r\n# caféé\r\n\r\n"
                "```text\r\nbadcode\r\n```\r\n\r\n<!-- badcomment -->\r\n").encode()
    path.write_bytes(original)
    env = fake_spell(root)
    with patch.dict(os.environ, env), windows.Pty(binary, root, path.name, columns=100, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        spell_mark(marrow, "wrld", 0)
        spell_mark(marrow, "lable", 0)
        spell_mark(marrow, "caféé", 1)
        for word, row in (("badcode", 0), ("badpath", 0), ("badcode", 4), ("badcomment", 7)):
            spell_mark(marrow, word, row, marked=False)
        assert (root / "requests").read_text().splitlines() == ["-w wrld and lable caféé"]
        marrow.send(CTRL_W + b"v")
        windows.caret(marrow, position="1:1", side="right")
        right = marrow.screen.columns // 2
        spell_mark(marrow, "wrld", 0, start=right)
        marrow.send(b"[os[os")
        spell_mark(marrow, "wrld", 0, marked=False, start=right)
        assert all(c.underscore for c in word_cells(marrow, "wrld", 0))
        marrow.send(b"]os]os")
        spell_mark(marrow, "wrld", 0, start=right)
        marrow.send(b"yos")
        spell_mark(marrow, "wrld", 0, marked=False, start=right)
        marrow.send(b"2]os")
        marrow.see("Spell-check takes no count")
        spell_mark(marrow, "wrld", 0, marked=False, start=right)
        marrow.send(CTRL_W + b"h")
        windows.caret(marrow, position="1:1", side="left")
        marrow.send(b"z")
        marrow.see("z=  Suggest")
        marrow.send(CTRL_C + b"yo")
        marrow.see("yos  Toggle")
        marrow.send(CTRL_C + b"3z=")
        marrow.see("Spell: wrld")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"iunsafe" + CTRL_C + b"cc")  # The menu owns every key and fences the cancel tail.
        marrow.wait(lambda: all("Spell: wrld" not in row for row in marrow.screen.display), "closed spell menu")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"z=")
        marrow.see("Spell: wrld")
        marrow.send(DOWN + b"\r")
        marrow.status("NORMAL", dirty=True, position="1:1")
        windows.see_in_half(marrow, "World and", 0)
        windows.see_in_half(marrow, "World and", 1)
        assert path.read_bytes() == original
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        spell_mark(marrow, "wrld", 0)
        marrow.send(b"sk")
        marrow.see("Keymaps")
        marrow.send(b"zg")
        marrow.see("Add the misspelling")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False)
        quit(marrow)
    assert path.read_bytes() == original


def spell_picker_width(binary, root):
    path = root / "width.md"
    original = b"recieve\nwideword\n"
    path.write_bytes(original)
    resize_hint = "Resize for spelling suggestions · Esc cancels"
    env = fake_spell(root)
    with patch.dict(os.environ, env), windows.Pty(binary, root, path.name, columns=111, rows=13) as marrow:
        spell_mark(marrow, "recieve", 0)
        marrow.send(CTRL_W + b"v")
        windows.caret(marrow, position="1:1", side="right")
        marrow.send(CTRL_W + b"44<")
        cell(marrow, 102, 0, "r")  # The focused pane is now 11 cells wide.
        marrow.send(b"z=")
        marrow.see(resize_hint)
        marrow.send(b"\r" + CTRL_C)
        marrow.wait(lambda: all(resize_hint not in row for row in marrow.screen.display), "closed 11-cell spell picker")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(CTRL_W + b">")
        cell(marrow, 101, 0, "r")
        marrow.send(b"z=")
        marrow.see("┌─ Spell ──┐")
        marrow.see("receive")
        marrow.see("relieve")
        marrow.send(CTRL_C)
        marrow.wait(lambda: all("Spell" not in row for row in marrow.screen.display), "closed compact spell picker")
        marrow.status("NORMAL", dirty=False, position="1:1")

        marrow.send(CTRL_W + b"oj")
        marrow.resize(63, 13)  # 60 suggestion cells plus the borders and inset.
        cell(marrow, 2, 1, "w")
        marrow.send(b"z=")
        marrow.see("Spell: wideword")
        marrow.see(WIDE_SPELL_CHOICE)
        marrow.resize(62, 13)
        marrow.see(resize_hint)
        # A navigation + Enter burst cannot accept a choice that no longer fits.
        marrow.send(DOWN + b"\r" + CTRL_C)
        marrow.wait(lambda: all(resize_hint not in row for row in marrow.screen.display), "closed overlong spell picker")
        marrow.status("NORMAL", dirty=False, position="2:1")
        assert marrow.screen.display[1].rstrip() == "2 wideword"
        assert path.read_bytes() == original

        marrow.send(b"z=")
        marrow.see(resize_hint)
        marrow.resize(63, 13)
        marrow.see("Spell: wideword")
        marrow.see(WIDE_SPELL_CHOICE)
        marrow.send(DOWN + b"\r")
        marrow.status("NORMAL", dirty=True, position="2:1")
        assert marrow.screen.display[1].rstrip() == f"2 {WIDE_SPELL_CHOICE}"
        assert path.read_bytes() == original
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="2:1")
        assert marrow.screen.display[1].rstrip() == "2 wideword"
        quit(marrow)
    assert path.read_bytes() == original


def spell_stale(binary, root):
    path = root / "stale.md"
    path.write_text("wrld stays here\n")
    env = fake_spell(root)
    (root / "slow-check").touch()
    with patch.dict(os.environ, env), windows.Pty(binary, root, path.name, columns=85, rows=9) as marrow:
        marrow.wait(lambda: (root / "checking").exists(), "started check for old revision")
        marrow.send(b"cwplain" + ESC)
        marrow.status("NORMAL", dirty=True, position="1:5")
        marrow.wait(lambda: "-w plain stays here" in (root / "requests").read_text(), "checked revised source")
        spell_mark(marrow, "plain", 0, marked=False)
        marrow.send(b"u0")
        spell_mark(marrow, "wrld", 0)
        (root / "slow-guess").touch()
        marrow.send(b"z=")
        marrow.wait(lambda: (root / "guessing").exists(), "started suggestion lookup")
        pid = int((root / "guessing").read_text())
        marrow.send(b"lh:cancelled")
        marrow.see(":cancelled")
        marrow.absent_for("Spell: wrld", seconds=1.1)
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, position="1:1")
        with_child_gone(marrow, pid)
        marrow.send(b"z=")
        marrow.see("Spell: wrld")
        marrow.send(ESC)
        marrow.wait(lambda: all("Spell: wrld" not in row for row in marrow.screen.display), "dismissed menu")
        (root / "guessing").unlink()
        (root / "slow-guess").touch()
        marrow.send(b"z=")
        marrow.wait(lambda: (root / "guessing").exists(), "suggestion child before exit")
        pid = int((root / "guessing").read_text())
        marrow.send(b":qa!\r")
        marrow.finish()
        with_child_gone(marrow, pid)
    assert path.read_text() == "wrld stays here\n"


def with_child_gone(marrow, pid):
    def gone():
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False
    marrow.wait(gone, f"reaped Hunspell child {pid}")


def spell_dictionary(binary, root):
    path = root / "COMMIT_EDITMSG"
    source = "privword and otherword wrld\n# badcomment\n\ndiff --git a b\n+badpatch\n"
    path.write_text(source)
    env = fake_spell(root)
    dictionary = root / "state" / "marrow" / "spell" / "words.txt"
    with patch.dict(os.environ, env):
        with windows.Pty(binary, root, path.name, columns=85, rows=10) as first, \
                windows.Pty(binary, root, path.name, columns=85, rows=10) as second:
            spell_mark(first, "privword", 0)
            spell_mark(first, "badcomment", 1, marked=False)
            spell_mark(first, "badpatch", 4, marked=False)
            spell_mark(second, "otherword", 0)
            first.send(b"zg")
            second.send(b"2wzg")
            first.see("Added to Marrow dictionary")
            second.see("Added to Marrow dictionary")
            first.status("NORMAL", dirty=False)
            second.status("NORMAL", dirty=False)
            quit(first)
            quit(second)
        assert set(dictionary.read_text().splitlines()) == {"privword", "otherword"}
        assert dictionary.stat().st_mode & 0o777 == 0o600
        assert dictionary.parent.stat().st_mode & 0o777 == 0o700
        with windows.Pty(binary, root, path.name, columns=85, rows=10) as marrow:
            marrow.status("NORMAL", dirty=False)
            spell_mark(marrow, "wrld", 0)
            spell_mark(marrow, "privword", 0, marked=False)
            spell_mark(marrow, "otherword", 0, marked=False)
            marrow.send(b"0z=")
            marrow.see("No misspelling under the caret")
            marrow.send(b"3wzg:qa!\r")
            marrow.finish()
        assert "wrld" in dictionary.read_text().splitlines()
        outside = root / "outside"
        outside.write_text("do not overwrite me\n")
        outside.chmod(0o600)
        for attack in ("corrupt", "symlink", "hardlink", "fifo", "directory"):
            dictionary.unlink()
            if attack == "corrupt":
                dictionary.write_text("two words\n")
                dictionary.chmod(0o600)
            elif attack == "symlink":
                dictionary.symlink_to(outside)
            elif attack == "hardlink":
                dictionary.hardlink_to(outside)
            elif attack == "fifo":
                os.mkfifo(dictionary, 0o600)
            else:
                (dictionary.parent / "words.lock").unlink(missing_ok=True)
                dictionary.parent.rmdir()
                other = root / "other"
                other.mkdir(mode=0o700)
                dictionary.parent.symlink_to(other, target_is_directory=True)
            with windows.Pty(binary, root, path.name, columns=85, rows=10) as marrow:
                spell_mark(marrow, "privword", 0)
                marrow.send(b"0zg")
                marrow.see("existing words were kept" if attack == "corrupt" else "Cannot use Marrow dictionary")
                assert outside.read_text() == "do not overwrite me\n"
                if attack == "corrupt":
                    assert dictionary.read_text() == "two words\n"
                if attack == "directory":
                    assert not list(other.iterdir())
                quit(marrow)
    assert path.read_text() == source


def spell_unavailable(binary, root):
    path = root / "plain.txt"
    path.write_text("wrld sample\n")
    env = fake_spell(root)
    tools = root / "tools"
    with patch.dict(os.environ, env), windows.Pty(binary, root, path.name, columns=85, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"z=")
        marrow.see("Spell-check is off")
        assert not (root / "requests").exists()
        marrow.send(b"]os")
        spell_mark(marrow, "wrld", 0)
        (root / "malformed").touch()
        marrow.send(b"z=")
        marrow.see("Hunspell returned an invalid response")
        (root / "malformed").unlink()
        (root / "oversize").touch()
        marrow.send(b"z=")
        marrow.see("Hunspell exceeded its spell-check limit")
        (root / "oversize").unlink()
        (root / "slow-guess").touch()
        marrow.send(b"z=")
        marrow.see("Hunspell timed out")
        with_child_gone(marrow, int((root / "guessing").read_text()))
        marrow.status("NORMAL", dirty=False)
        quit(marrow)
    path = root / "malformed.md"
    path.write_text("wrld and a long synthetic note that should not gain underlines\n")
    (root / "malformed").touch()
    with patch.dict(os.environ, env), windows.Pty(binary, root, path.name, columns=85, rows=10) as marrow:
        marrow.absent_for("Spell:", seconds=0.4)
        marrow.send(b"z=")
        marrow.see("Hunspell returned an invalid response")
        spell_mark(marrow, "wrld", 0, marked=False)
        quit(marrow)
    responses = (root / "requests").read_text().splitlines()
    assert responses[:4] == ["-w wrld sample", "-a wrld", "-a wrld", "-a wrld"]
    assert len(responses) == 5 and responses[-1].startswith("-w wrld and ")
    path = root / "missing.md"
    path.write_text("wrld again\n")
    (tools / "hunspell").rename(root / "hunspell")  # Only on relative PATH; must never execute.
    with patch.dict(os.environ, env), windows.Pty(binary, root, path.name, columns=85, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False)
        # Allow the debounced availability check to complete without resetting it on input.
        marrow.absent_for("Spell:", seconds=0.4)
        marrow.send(b"z=")
        marrow.see("Hunspell on an absolute PATH entry")
        spell_mark(marrow, "wrld", 0, marked=False)
        quit(marrow)
    assert (root / "requests").read_text().splitlines() == responses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-blood-wrap-") as temp:
        for scenario in (editing, exact_fill, paging_and_block, split_and_owners, git,
                         widget_and_terminal_owners, default_git_message, wrapped_viewport_positioning, macro_scroll_reversal,
                         spell_markdown, spell_picker_width, spell_stale, spell_dictionary, spell_unavailable):
            with windows.pty.isolated_case(Path(temp), scenario.__name__) as root, \
                    patch.dict(os.environ, {"MARROW_LSP": "off", "MARROW_SPELL": "off"}):
                scenario(binary, root)
    print("Blood Marrow live wrap and spelling PTY checks passed")


if __name__ == "__main__":
    main()
