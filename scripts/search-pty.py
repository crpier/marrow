#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project scripts/search-pty.py .blood/marrow

Drives the real Blood executable in a POSIX PTY; pyte observes the screen.
"""

import argparse
import importlib.util
from pathlib import Path
import tempfile


# Reuse the isolated PTY harness and its retained-screen scroll support.
spec = importlib.util.spec_from_file_location("marrow_windows", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)
pty = windows.pty


CTRL_C = b"\x03"
CTRL_T = b"\x14"
CTRL_U = b"\x15"
CTRL_Y = b"\x19"
ESC = b"\x1b"


def paste(text):
    return b"\x1b[200~" + text + b"\x1b[201~"


def draft_search(binary, root):
    source = root / "draft.txt"
    source.write_text("start\ncat in document\nouter hit\nouter hit")
    with pty.Pty(binary, root, source.name, columns=100, rows=16) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"/outer\r")
        marrow.status("NORMAL", dirty=False, position="3:1")
        marrow.send(b":cat once cat twice\x1b[27u0/cat")
        marrow.see("DRAFT SEARCH")
        marrow.send(b"\rrX")
        marrow.see(":cat once Xat twice")
        marrow.send(b"unrY")
        marrow.see(":Yat once cat twice")
        marrow.send(CTRL_C + b"n")
        marrow.status("NORMAL", dirty=False, position="4:1")
        marrow.send(b":qa!\r")
        marrow.finish()


def macro_search(binary, root):
    source = root / "macro.txt"
    source.write_text("start\ncat\ndog\ncat\ncat")
    with pty.Pty(binary, root, source.name, columns=100, rows=16) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"qa/cat\r")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"nq")
        marrow.status("NORMAL", dirty=False, position="4:1")
        marrow.send(b"/dog\r")
        marrow.status("NORMAL", dirty=False, position="3:1")
        marrow.send(b"@a")
        marrow.status("NORMAL", dirty=False, position="5:1")
        marrow.send(b"n")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"qb?dog\r")
        marrow.status("NORMAL", dirty=False, position="3:1")
        marrow.send(b"rDq")
        marrow.status("NORMAL", dirty=True, position="3:1")
        marrow.send(b"ugg@b")
        marrow.status("NORMAL", dirty=True, position="3:1")
        marrow.see("Dog")
        marrow.send(b":qa!\r")
        marrow.finish()


def navigation(binary, root):
    first = root / "navigate.txt"
    original = b"fox ?\ncat catapult CAT\npad\ncat end\n"
    first.write_bytes(original)
    second = root / "other.txt"
    second.write_bytes(b"go\ncat CAT\ncat here\n")
    with pty.Pty(binary, root, first.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"f?")  # Find gets the '?', rather than a new search prompt.
        marrow.status("NORMAL", dirty=False, position="1:5")
        marrow.send(b"r/")  # Replacement gets the '/'.
        marrow.status("NORMAL", dirty=True, position="1:5")
        marrow.see("fox /")
        marrow.send(b"u0d/")  # Unsupported pending operator search must not open a prompt.
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"/cat")
        marrow.status("SEARCH · INSERT", dirty=False, position="2:1")
        marrow.see("/cat")
        marrow.see("Exact")
        marrow.see("1/4")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"2n")
        marrow.status("NORMAL", dirty=False, position="2:14")
        marrow.see("3/4")
        marrow.send(b"?cat")
        marrow.status("SEARCH · INSERT", dirty=False, position="2:5")
        marrow.see("?cat")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, position="2:14")
        marrow.send(b"n")  # The backward draft did not replace the forward search.
        marrow.status("NORMAL", dirty=False, position="4:1")
        marrow.send(b"#")  # Whole word, not catapult or uppercase CAT.
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.see("1/2")
        marrow.send(b"n")
        marrow.status("NORMAL", dirty=False, position="4:1")
        marrow.send(b"*")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"N")
        marrow.status("NORMAL", dirty=False, position="4:1")
        marrow.send(b"2?cat\r")
        marrow.status("NORMAL", dirty=False, position="2:5")
        marrow.send(b"n")  # Accepted '?' repeats backward, now unlike the canceled draft.
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"/CAT\r")  # Uppercase in Exact makes the pattern case-sensitive.
        marrow.status("NORMAL", dirty=False, position="2:14")
        marrow.see("1/1")
        marrow.send(b":e other.txt\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer=second.name)
        marrow.send(b"n")
        marrow.status("NORMAL", dirty=False, position="2:5")
        marrow.see("1/1 CAT")
        marrow.send(b"\x1e")  # Legacy Ctrl-6 switches to the alternate.
        marrow.status("NORMAL", dirty=False, position="2:14", buffer=first.name)
        marrow.send(b":noh\ro")
        marrow.status("INSERT", dirty=True)
        marrow.send(b"/?*#nN" + ESC)
        marrow.see("/?*#nN")
        marrow.status("NORMAL", dirty=True, position="3:6")
        marrow.send(b"u:qa\r")  # One undo removes the Insert group, not search jumps.
        marrow.finish()
    assert first.read_bytes() == original


def modes_and_viewport(binary, root):
    path = root / "preview.txt"
    path.write_text("first Foo\n" + "unused\n" * 20 + "foo x\nf_o_o\nlast Foo\n")
    with pty.Pty(binary, root, path.name, columns=100, rows=7) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"Gk")
        marrow.status("NORMAL", dirty=False, position="24:1")
        original = list(marrow.screen.display[:-1])
        marrow.send(b"/first")
        marrow.status("SEARCH · INSERT", dirty=False, position="1:1")
        marrow.send(ESC)
        marrow.status("SEARCH · NORMAL", dirty=False, position="1:1")
        marrow.see("/first")
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=False, position="24:1")
        assert marrow.screen.display[:-1] == original
        marrow.send(b"/foo" + CTRL_Y)
        marrow.status("SEARCH · INSERT", dirty=False, position="22:1")
        marrow.see("Exact")
        marrow.see("1/1")
        marrow.send(CTRL_T)
        marrow.see("Fuzzy")
        marrow.see("1/4")
        marrow.send(CTRL_T)
        marrow.see("Regex")
        marrow.see("1/1")
        marrow.send(b"\x7f\x7f\x7f[")
        marrow.see("Invalid pattern")
        marrow.send(b"\r")
        marrow.status("SEARCH · INSERT", dirty=False, position="24:1")
        marrow.see("/[")
        marrow.send(CTRL_T)
        marrow.see("/foo")  # The edited Regex draft did not replace the Exact draft.
        marrow.status("SEARCH · INSERT", dirty=False, position="22:1")
        marrow.send(paste(b"\x1b]52;c;DANGEROUS\x07\n:q!"))
        marrow.see("printable and on one line")
        assert b"\x1b]52;c;DANGEROUS" not in marrow.output
        marrow.send(b"\r")  # Refusal owns Enter until explicitly cleared.
        marrow.status("SEARCH · INSERT", dirty=False, position="22:1")
        marrow.send(ESC)
        marrow.status("SEARCH · NORMAL", dirty=False, position="22:1")
        marrow.see("/foo")
        marrow.send(b"\r")
        marrow.wait(lambda: not any("/foo" in row for row in marrow.screen.display), "accepted intact search")
        marrow.status("NORMAL", dirty=False, position="22:1")
        marrow.send(b"gg/\r")  # Empty draft uses the last matcher and case toggle.
        marrow.status("NORMAL", dirty=False, position="22:1")
        marrow.send(b"gg/" + CTRL_T * 2 + paste(b"(F|f)oo$") + b"\r")
        marrow.status("NORMAL", dirty=False, position="1:7")
        marrow.see("1/2")
        marrow.send(b"n")
        marrow.status("NORMAL", dirty=False, position="24:6")
        marrow.see("2/2")
        marrow.send(b"/" + CTRL_T + b"foo\r")
        marrow.see("1/4")
        marrow.send(b"n")
        marrow.see("2/4")
        marrow.send(b":noh\r:q\r")
        marrow.finish()


def visual_search(binary, root):
    path = root / "selected.txt"
    literal = b"\\Ca.b"
    original = b"\n".join({1: literal, 3: b"\\CaXb", 4: b"\\ca.b", 5: literal, 26: literal}.get(n, b"filler")
                          for n in range(1, 41)) + b"\n"
    path.write_bytes(original)
    other = root / "other.txt"
    other.write_bytes(b"first\n\\CaXb\n" + literal + b"\n" + literal + b"\n")
    with windows.Pty(binary, root, path.name, columns=78, rows=9) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"v4lo/")
        marrow.status("VISUAL", dirty=False, position="1:1")
        marrow.wait(lambda: marrow.screen.display[-1].endswith("/ 1:1"), "pending first slash")
        marrow.send(b"/")
        marrow.status("NORMAL", dirty=False, position="5:1")
        assert marrow.screen.display[0].split() == ["4", "\\Ca.b"], marrow.screen.display
        marrow.send(b":noh\r")
        marrow.see("Tip: Esc clears search highlights")
        marrow.status("NORMAL", dirty=False, position="5:1")
        assert "2/3" not in marrow.screen.display[-1], marrow.screen.display
        marrow.send(b"0")  # Keep the caret in place and dismiss the coaching toast.
        marrow.wait(lambda: "Tip:" not in marrow.screen.display[0], "dismissed search coaching")
        assert marrow.screen.display[0].split() == ["4", "\\Ca.b"], marrow.screen.display
        marrow.send(b"\x0f")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"v4l//")
        marrow.status("NORMAL", dirty=False, position="5:1")
        marrow.send(b"v4l//")
        marrow.status("NORMAL", dirty=False, position="26:1")
        assert 0 < marrow.screen.cursor.y < 7, marrow.screen.display
        marrow.send(b"v4l//x" + CTRL_C + b"dd")  # The direct intent and its cancellation own the read.
        marrow.status("NORMAL", dirty=False, position="26:5")
        marrow.send(b"n")  # The canceled jump did not change the last accepted search.
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"\x16j//")
        marrow.see("Search needs a contiguous selection")
        marrow.status("VISUAL BLOCK", dirty=False, position="2:1")
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b":e other.txt\r")
        marrow.status("NORMAL", dirty=False, position="1:1", buffer=other.name)
        marrow.send(b"n")
        marrow.status("NORMAL", dirty=False, position="3:1")
        marrow.send(b"N")
        marrow.status("NORMAL", dirty=False, position="4:1")
        marrow.send(b":q\r")
        marrow.finish()
    assert path.read_bytes() == original


def wrapped_visual_search(binary, root):
    path = root / "wrapped.md"
    path.write_text("".join(letter * 22 for letter in "abcde") + "Target" + "f" * 16 + "g" * 22 + "h" * 22
                    + "Target" + "z" * 180)
    with windows.Pty(binary, root, path.name, columns=24, rows=9) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"110lzt")
        marrow.status("NORMAL", dirty=False, position="1:111")
        marrow.wait(lambda: marrow.screen.display[0].lstrip().startswith("c"), "wrapped top continuation")
        continuation = marrow.screen.display[0]
        marrow.send(b"v5l//")
        marrow.status("NORMAL", dirty=False, position="1:177")
        assert marrow.screen.display[0] == continuation, marrow.screen.display
        marrow.send(b":q\r")
        marrow.finish()


def visual_substitute(binary, root):
    path = root / "selected.txt"
    original = b"foo foo\r\nfoo bar foo\r\nfoo foo\r\nend\r\n"
    path.write_bytes(original)
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"2j$vko:")
        marrow.status("COMMAND · INSERT", dirty=False, position="3:7")
        marrow.see(":'<,'>")
        marrow.send(b"s/foo/canceled/g")
        marrow.see("canceled bar canceled")
        marrow.see("canceled canceled")
        assert any(row.strip().split(maxsplit=1)[-1:] == ["foo foo"] for row in marrow.screen.display[:-1]), marrow.screen.display
        marrow.status("COMMAND · INSERT", dirty=False, position="3:7")
        marrow.send(ESC)
        marrow.status("COMMAND · NORMAL", dirty=False)
        marrow.send(ESC)
        marrow.status("VISUAL", dirty=False, position="3:7")
        marrow.send(b":s/foo/pear/gc\ra")  # A queued choice cannot accept an unseen review.
        marrow.see("1/4 y/n/a, q cancel")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"y")
        marrow.see("2/4 y/n/a, q cancel")
        marrow.send(CTRL_C + b"dd")
        marrow.status("VISUAL", dirty=False, position="3:7")
        assert path.read_bytes() == original
        marrow.send(b":s/foo/pear/gc\r")
        marrow.see("1/4 y/n/a, q cancel")
        marrow.send(b"yna")
        marrow.see("Replaced 3")
        marrow.status("NORMAL", dirty=True, position="2:1")
        assert path.read_bytes() == original
        marrow.send(b":w confirmed.txt\r")
        marrow.see("Copy written")
        assert (root / "confirmed.txt").read_bytes() == b"foo foo\r\npear bar foo\r\npear pear\r\nend\r\n"
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="3:7")
        marrow.send(b":'<,'>s/foo/refused/g\r")
        marrow.see("Substitute range needs an active Visual selection")
        marrow.status("COMMAND · INSERT", dirty=False)
        marrow.send(CTRL_C + b":noh\r:q\r")
        marrow.finish()
    assert path.read_bytes() == original
    history = (root / "state" / "marrow" / "prompt-blood-v1" / "commands").read_bytes()
    assert b"noh" in history and b"s/foo/" not in history


def substitute(binary, root):
    path = root / "replace.txt"
    original = b"foo foo\r\nfoo bar foo\r\nfoo foo\r\nend\r\n"
    path.write_bytes(original)
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"j$:s/foo/pear/")
        marrow.status("COMMAND · INSERT", dirty=False, position="2:11")
        marrow.see("pear bar foo")  # The prospective row is already on screen before Enter.
        assert path.read_bytes() == original
        marrow.send(b"\r")
        marrow.see("Replaced 1")
        marrow.see("pear bar foo")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="2:11")
        marrow.send(b":%s/foo/pear/gc")
        marrow.see("pear bar pear")
        marrow.send(b"\ra")  # Review choices in the submission burst are ignored.
        marrow.see("1/6 y/n/a, q cancel")
        marrow.see("foo bar foo")
        assert not any("pear bar pear" in row for row in marrow.screen.display[:-1])
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"y")
        marrow.see("2/6 y/n/a, q cancel")
        marrow.send(paste(b"a") + b"\x13n")  # Paste, Ctrl-s cannot choose or save during review.
        marrow.see("3/6 y/n/a, q cancel")
        marrow.status("NORMAL", dirty=False, position="2:1")
        assert path.read_bytes() == original
        marrow.send(b"qdd")  # The tail after cancel must not delete a line.
        marrow.see("Substitute canceled")
        marrow.status("NORMAL", dirty=False, position="2:11")
        marrow.send(b":%s/foo/pear/gc\r")
        marrow.see("1/6 y/n/a, q cancel")
        marrow.send(b"yna")
        marrow.see("Replaced 5")
        marrow.see("pear foo")
        marrow.see("pear bar pear")
        marrow.status("NORMAL", dirty=True, position="1:1")
        assert path.read_bytes() == original
        marrow.send(b":w confirmed.txt\r")
        marrow.see("Copy written")
        assert (root / "confirmed.txt").read_bytes() == b"pear foo\r\npear bar pear\r\npear pear\r\nend\r\n"
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="2:11")
        marrow.send(b"\x12")
        marrow.status("NORMAL", dirty=True, position="1:1")
        marrow.send(b"u/foo\r:%s//x/g\r")  # Reuse accepted Exact search including case rules.
        marrow.see("Replaced 6")
        marrow.see("x bar x")
        marrow.send(b"u:%s/x/y/z\r")
        marrow.see("Unsupported substitute flag")
        marrow.status("COMMAND · INSERT", dirty=False)
        marrow.send(CTRL_C + b":q\r")
        marrow.finish()
    assert path.read_bytes() == original


def substitute_review_status(binary, root):
    path = root / "review.txt"
    original = "foo+foo " + "retained top line " * 3 + "tail\nsecond foo\nend\n"
    path.write_text(original)
    with windows.Pty(binary, root, path.name, columns=76, rows=9) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"2GA!\x030gg")
        marrow.status("NORMAL", dirty=True, position="1:1")
        before = marrow.screen.display[:-1].copy()
        marrow.send(b":%s/foo/OPTION/gc\r")
        full = '1/3 y/n/a, q cancel / Esc: "foo" → "OPTION"'
        marrow.wait(lambda: full in marrow.screen.display[-1], "confirmation and excerpt in status")
        marrow.status("NORMAL", dirty=True, position="1:1")
        assert marrow.screen.display[:-1] == before
        marrow.cursor_on("f")
        assert marrow.screen.buffer[0][marrow.screen.cursor.x].bg == "455c6d"

        marrow.resize(24, 9)
        marrow.wait(lambda: "[+] 1/3 y/n/a Esc" in marrow.screen.display[-1], "compact review status")
        assert marrow.screen.display[-1].endswith(" 1:1")
        assert "→" not in marrow.screen.display[-1]
        assert marrow.screen.display[0].startswith("1 foo+foo retained")
        marrow.send(b"n")
        marrow.wait(lambda: "2/3 y/n/a Esc" in marrow.screen.display[-1], "next confirmation in status")
        assert marrow.screen.display[-1].endswith(" 1:5")

        marrow.resize(12, 9)
        marrow.wait(lambda: marrow.screen.display[-1].startswith("Esc"), "tiny review retains cancel hint")
        assert "y/n" not in marrow.screen.display[-1]
        assert marrow.screen.display[0].startswith("1 foo+foo")
        marrow.send(b"\x1b[27udd")  # The tail after cancel still belongs to the review.
        marrow.resize(76, 9)
        marrow.see("Substitute canceled")
        marrow.status("NORMAL", dirty=True, position="1:1")
        assert path.read_text() == original
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b":q\r")
        marrow.finish()
    assert path.read_text() == original


def inline_substitute(binary, root):
    path = root / "inline.txt"
    prefix = "focus " + "x" * 27 + " "
    original = "above foo\nline two\nline three\n" + prefix + "foo then foo\nbelow foo\n"
    path.write_text(original)
    with windows.Pty(binary, root, path.name, columns=100, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"4G$:s/foo/z")
        marrow.see(prefix + "z then foo")  # Includes the part under the box's default position.
        marrow.status("COMMAND · INSERT", dirty=False, position="4:46")
        marrow.send(b"ip")
        marrow.see(prefix + "zip then foo")
        row = next(i for i, text in enumerate(marrow.screen.display) if prefix + "zip then foo" in text)
        start = marrow.screen.display[row].index("zip then foo")
        assert [marrow.screen.buffer[row][x].bg for x in range(start, start + 3)] == ["455c6d"] * 3
        assert marrow.screen.buffer[row][start + 3].bg == "24273a"
        marrow.send(b"\x7f\x7f\x7f" + paste("界界".encode()) + b"/g")
        marrow.see(prefix + "界界 then 界界")
        row = next(i for i, text in enumerate(marrow.screen.display) if prefix + "界界 then 界界" in text)
        assert marrow.screen.buffer[row][start].bg == "455c6d"
        assert marrow.screen.buffer[row][start + 2].data == "界"
        assert marrow.screen.buffer[row][start + 5].data == "t"  # Four cells, then a space.
        assert marrow.screen.buffer[row][start + 5].bg == "24273a"
        marrow.send(b"z")
        marrow.see("Unsupported substitute flag")
        assert not any(cell.bg == "455c6d" for cell in marrow.screen.buffer[row].values())
        marrow.see(":s/foo/界界/gz")
        marrow.send(b"\x7f")
        marrow.see(prefix + "界界 then 界界")
        marrow.send(CTRL_U)
        marrow.wait(lambda: not any(":s/foo/" in text for text in marrow.screen.display), "cleared draft")
        assert not any(cell.bg == "455c6d" for cell in marrow.screen.buffer[row].values())
        marrow.send(paste(b"%s/[a/invalid/g") + b"\r")
        marrow.see("Invalid pattern")
        marrow.see(":%s/[a/invalid/g")
        marrow.send(CTRL_U + paste(b"s/foo//g"))
        marrow.see(prefix + " then ")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, position="4:46")
        marrow.see(prefix + "foo then foo")
        assert path.read_text() == original
        # The transient projection never writes or adds an undo entry.
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="4:46")
        marrow.send(b":q\r")
        marrow.finish()


def split_substitute_preview(binary, root):
    path = root / "shared.txt"
    original = "foo+foo edge\nkeep foo\nend\n"
    path.write_text(original)
    with windows.Pty(binary, root, path.name, columns=120, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":vsplit\r")
        windows.caret(marrow, position="1:1", side="right")
        marrow.send(b":%s/foo/preview/g")
        windows.see_in_half(marrow, "preview+preview edge", 1)
        windows.see_in_half(marrow, "foo+foo edge", 0)
        assert not any("preview+preview edge" in row for row in windows.halves(marrow)[0])
        marrow.send(CTRL_C)
        windows.caret(marrow, position="1:1", side="right")
        windows.see_in_half(marrow, "foo+foo edge", 1)
        marrow.send(windows.W + b"h:%s/foo/Z/g")
        windows.see_in_half(marrow, "Z+Z edge", 0)
        windows.see_in_half(marrow, "foo+foo edge", 1)
        marrow.send(b"\r")
        marrow.see("Replaced 3")
        windows.see_in_half(marrow, "Z+Z edge", 0)
        windows.see_in_half(marrow, "Z+Z edge", 1)
        marrow.send(b"u")
        windows.caret(marrow, position="1:1", side="left")
        windows.see_in_half(marrow, "foo+foo edge", 0)
        windows.see_in_half(marrow, "foo+foo edge", 1)
        marrow.send(b":qa\r")
        marrow.finish()
    assert path.read_text() == original


def wrapped_substitute_preview(binary, root):
    path = root / "wrapped.md"
    original = "one foo tail\nnext line\n"
    path.write_text(original)
    with windows.Pty(binary, root, path.name, columns=24, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"4l")
        marrow.status("NORMAL", dirty=False, position="1:5")
        before = marrow.screen.display[:-1].copy()
        marrow.send(b":s/foo/a-longer-phrase-to-wrap/")
        marrow.see("one a-longer")
        marrow.see("wrap tail")
        marrow.status("COMMAND · INSERT", dirty=False, position="1:5")
        marrow.send(ESC)
        marrow.status("COMMAND · NORMAL", dirty=False, position="1:5")
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=False, position="1:5")
        assert marrow.screen.display[:-1] == before
        marrow.send(b":q\r")
        marrow.finish()
    assert path.read_text() == original


def late_substitute_preview(binary, root):
    path = root / "scanning.txt"
    original = b"needle stays\n" + b"unmatched\n" * 700_000
    path.write_bytes(original)
    with windows.Pty(binary, root, path.name, columns=110, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":%s/needle/late/g\r")
        marrow.see("Checking substitute")
        marrow.send(b"\x1b[O")
        marrow.see("Replaced 1")
        marrow.see("late stays")
        marrow.send(b"\x1b[Iu")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.see("needle stays")
        assert path.read_bytes() == original
        marrow.send(b":%s/needle/late/g\r")
        marrow.see("Checking substitute")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, position="1:1")
        # Reopen the front of the same path with a different generation and
        # start a new draft. Late replies cannot attach to these new bytes.
        path.write_bytes(b"needle reloaded\n")
        marrow.send(b":e!\r")
        marrow.see("needle reloaded")
        marrow.send(b":%s/needle/new/g")
        marrow.see("new reloaded")
        marrow.absent_for("late reloaded", "late stays")
        marrow.send(CTRL_C + b":q\r")
        marrow.finish()
    assert path.read_bytes() == b"needle reloaded\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-search-pty-") as temp:
        for case in (draft_search, macro_search, navigation, modes_and_viewport, visual_search, wrapped_visual_search,
                     visual_substitute, substitute, substitute_review_status, inline_substitute, split_substitute_preview,
                     wrapped_substitute_preview, late_substitute_preview):
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Marrow search and substitute PTY checks passed")


if __name__ == "__main__":
    main()
