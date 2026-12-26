#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Local Markdown through the actual editor, worker, and terminal protocol."""

import argparse
import base64
import re
import importlib.util
import shutil
import subprocess
from pathlib import Path
import tempfile

from wcwidth import wcswidth

spec = importlib.util.spec_from_file_location("marrow_windows_pty", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b[27u"
CTRL_C = b"\x03"
CTRL_H = b"\x1b[104;5u"
CTRL_L = b"\x1b[108;5u"
CTRL_O = b"\x0f"
CTRL_S = b"\x13"
CTRL_T = b"\x14"
DOWN = b"\x1b[B"


def screen(marrow):
    return "\n".join(marrow.screen.display)


def absent(marrow, text):
    marrow.wait(lambda: text not in screen(marrow), f"absence of {text!r}")


def points_at(marrow, text, *, side=None):
    def matches():
        x, y = marrow.screen.cursor.x, marrow.screen.cursor.y
        if side is not None and (x > marrow.screen.columns // 2) != (side == "right"):
            return False
        return not marrow.screen.cursor.hidden and marrow.screen.display[y][x:].startswith(text)

    marrow.wait(matches, f"caret at {text!r} in {side or 'the'} pane")


def trail_columns(path, minimum):
    # A nested TMPDIR can make the absolute path crowd out the trail.
    # Reserve room for the longest trail, mode, markers, and position.
    return max(minimum, wcswidth(str(path.resolve())) + 80)


def trail(marrow, text):
    marrow.wait(lambda: text in marrow.screen.display[-1], f"status trail {text!r}")


def preview(marrow, text):
    def focused():
        for y, row in enumerate(marrow.screen.display[:-1]):
            at = row.find(text, marrow.screen.columns // 2)
            if at >= 0 and marrow.screen.buffer[y][at].bg == "303347":
                return True
        return False

    marrow.wait(focused, f"focused preview containing {text!r}")


def ink_at(marrow, text):
    marrow.see(text)
    for y, row in enumerate(marrow.screen.display):
        if text in row:
            return marrow.screen.buffer[y][row.index(text)]
    raise AssertionError(text)


def command(marrow, text):
    marrow.send(b":" + text.encode() + b"\r")


def quit(marrow):
    command(marrow, "qa!")
    marrow.finish()


def local_media(binary, root):
    decoder = shutil.which("ffmpeg")
    if not decoder:
        print("SKIP Markdown media decode: FFmpeg unavailable")
        return
    for extension, options in (("png", ["-frames:v", "1"]), ("gif", []),
                               ("mp4", ["-c:v", "mpeg4"])):
        # A trailing moov atom beyond FFmpeg's input buffer requires seeking.
        fixture = "320x160:rate=10:duration=12" if extension == "mp4" else "64x32:rate=10:duration=1"
        subprocess.run([decoder, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size={fixture}", "-threads", "1",
                        *options, str(root / f"demo.{extension}")], check=True)
    assert (root / "demo.mp4").read_bytes().find(b"moov") > 65536
    (root / "still.md").write_text("![Still](demo.png)\n")
    with windows.pty.Pty(binary, root, "still.md", columns=84, rows=14, term_program="ghostty") as native:
        native.status("NORMAL", dirty=False)
        native.send(b"gm")
        native.wait(lambda: b"\x1b\\\x1b8" in native.output and b"\x1b_Ga=T" in native.output,
                    "native image and cursor restore")
        chunks = re.findall(rb"\x1b_G[^;]+;([A-Za-z0-9+/=]+)\x1b\\", native.output)
        assert len(chunks) == 8 and len(base64.b64decode(b"".join(chunks))) == 128 * 64 * 3
        native.resize(34, 10)
        native.wait(lambda: b"\x1b_Ga=d,d=I,i=1297216000" in native.output, "remove hidden placement")
        native.send(b":qa!\r")
        native.finish(0)
    path = root / "local.md"
    path.write_text('Start\n\n![Still](demo.png)\n\n![Loop](demo.gif)\n\n'
                    '<video src="demo.mp4"></video>\n\nEnd\n')
    with windows.Pty(binary, root, path.name, columns=84, rows=30) as marrow:
        points_at(marrow, "Start")
        marrow.send(b"gm")
        marrow.see("[Video]")
        marrow.wait(lambda: sum(row.count("▀") for row in marrow.screen.display) >= 3 * 28 * 7,
                    "three local previews")
        def colors(start, end):
            return tuple(marrow.screen.buffer[y][x].fg for y in range(start, end) for x in range(56, 84))

        before = colors(9, 16)
        marrow.wait(lambda: colors(9, 16) != before, "GIF frame advance")
        marrow.send(b"Vjy")
        marrow.see("Yanked text only")
        assert b"mime=aW1hZ2UvcG5n" not in marrow.output
        marrow.send(b"gg")
        marrow.send(b"]i")
        points_at(marrow, "[Still]")
        (root / "demo.png").unlink()
        marrow.send(b"Vy")
        marrow.wait(lambda: b"mime=aW1hZ2UvcG5n;iVBORw0KGgo" in marrow.output, "snapshot PNG clipboard")
        marrow.send(b"]v")
        points_at(marrow, "[Video]")
        marrow.send(b"\r")
        marrow.see("Video paused")
        still = colors(16, 23)
        before = colors(9, 16)
        marrow.wait(lambda: colors(9, 16) != before, "GIF still playing")
        assert colors(16, 23) == still
        marrow.send(b"\r")
        marrow.see("Video playing")
        marrow.wait(lambda: colors(16, 23) != still, "resumed video frame advance")
        marrow.resize(34, 10)
        marrow.wait(lambda: marrow.screen.columns == 34 and "▀" not in screen(marrow), "narrow fallback")
        quit(marrow)


def media_motion(binary, root):
    path = root / "media.md"
    path.write_text('Start\n\n![Still](a.png)\n\n<video src="a.mp4"></video>\n\n'
                    'Text ![Loop](b.gif)\n\n[Plain link](c.mp4)\n\n<video src="b.mp4"></video>\n')
    with windows.Pty(binary, root, path.name, columns=112, rows=18) as marrow:
        points_at(marrow, "Start")
        marrow.send(b"gm")
        marrow.see("[Video]")
        marrow.send(b"2]i")
        points_at(marrow, "[Loop]")
        marrow.send(b"]v")
        points_at(marrow, "[Video]")
        marrow.send(b"]v")
        marrow.see("No further video")
        marrow.send(b"[v[i")
        points_at(marrow, "[Still]")
        marrow.send(CTRL_O)
        points_at(marrow, "[Video]")
        quit(marrow)


def toggle_style_and_navigation(binary, root):
    path = root / "notes.md"
    other = root / "other.txt"
    other.write_text("unrelated alternate\n")
    hazard = b"\x1b]52;c;MARKDOWN-OSC\x07"
    original = (b"# Alpha *intro*\r\n\r\n"
                b"Some **strong** and *lean* text; [jump here](#third) or `literal`.\r\n\r\n"
                b"```python\r\n    return True\r\n```\r\n\r\n"
                b"Second\r\n------\r\n\r\n## Third\r\n\r\nFenced data: `" + hazard + b"`\r\n")
    path.write_bytes(original)
    with windows.Pty(binary, root, other.name, columns=112, rows=18) as marrow:
        command(marrow, f"e {path.name}")
        marrow.see("# Alpha *intro*")
        marrow.send(b"2]2")
        points_at(marrow, "## Third")
        marrow.send(CTRL_O)
        points_at(marrow, "# Alpha")
        marrow.send(b"3GA live-draft" + ESC)
        marrow.see("live-draft")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"5Ggm")  # The opening fence has no reader row: land on the previous passage.
        points_at(marrow, "Some strong")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        assert ink_at(marrow, "Alpha").bold
        assert ink_at(marrow, "strong").bold
        assert ink_at(marrow, "lean").italics
        assert ink_at(marrow, "jump here").underscore
        assert ink_at(marrow, "literal").fg == "a6da95"
        assert ink_at(marrow, "return").fg == "c6a0f6"
        assert "**strong**" not in screen(marrow) and "```" not in screen(marrow)
        assert hazard not in marrow.output and path.read_bytes() == original
        marrow.send(b"sksh")
        marrow.see("Keymaps: Markdown reader")
        marrow.see("Search the heading outline")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        points_at(marrow, "Some strong")
        command(marrow, "buffers")
        marrow.see("Open Buffers")
        marrow.see("other.txt")
        # The item row shows the reader replacing its source, not a second stop.
        assert marrow.screen.display[0].count("notes.md") == 1, marrow.screen.display
        marrow.send(CTRL_C)
        absent(marrow, "Open Buffers")
        marrow.send(windows.ALT)
        marrow.status("NORMAL", dirty=False, buffer=other.name)
        marrow.send(b"]b")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        command(marrow, "buffers")
        marrow.see("Open Buffers")
        marrow.send(b"other.txt")
        marrow.see("unrelated alternate")
        marrow.send(b"\rdd:qa!\r")
        marrow.status("NORMAL", dirty=False, buffer=other.name)
        points_at(marrow, "unrelated alternate")
        marrow.send(windows.ALT)
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        marrow.send(b"gg2]2")
        points_at(marrow, "Third")
        marrow.send(b"[[")
        points_at(marrow, "Second")
        marrow.send(CTRL_O)
        points_at(marrow, "Third")
        marrow.send(b"/jump here\r")
        points_at(marrow, "jump here")
        assert ink_at(marrow, "jump here").bg == "455c6d"
        marrow.send(b"K")
        marrow.see("Link destination")
        marrow.see("#third")
        marrow.send(b"K" + ESC)
        points_at(marrow, "jump here")
        marrow.send(b"gf")
        points_at(marrow, "Third")
        marrow.send(CTRL_O)
        points_at(marrow, "jump here")
        marrow.send(b"/strong\r")
        points_at(marrow, "strong")
        marrow.send(b"v5l")
        marrow.status("VISUAL", dirty=False)
        assert ink_at(marrow, "strong").bg == "494d64"
        marrow.send(b"y")
        marrow.status("NORMAL", dirty=False)
        command(marrow, "render")
        marrow.status("NORMAL", dirty=True, position="5:1")
        points_at(marrow, "```python")
        marrow.send(b"u")
        absent(marrow, "live-draft")
        marrow.status("NORMAL", dirty=False)
        # A reader yank is an ordinary shared register, not Markdown source bytes.
        marrow.send(b"gg0P")
        marrow.see("strong# Alpha")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"gm")
        points_at(marrow, "strong and")
        quit(marrow)
    assert path.read_bytes() == original


def split_refresh_and_refusals(binary, root):
    path = root / "live.markdown"
    payload = "X" * 530
    original = ("# Before\n\nreader stays here\n\n## Last\n\n" + payload + "\n").encode()
    path.write_bytes(original)
    columns = trail_columns(path, 156)
    with windows.Pty(binary, root, path.name, columns=columns, rows=19) as marrow:
        marrow.status("NORMAL", dirty=False)
        command(marrow, "vsplit")
        windows.caret(marrow, position="1:1", side="right")
        marrow.send(b"gm" + ESC)
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.see("Markdown operation canceled")
        absent(marrow, "[Rendered]")
        marrow.send(b"gm")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        marrow.send(b"/reader stays\r")
        points_at(marrow, "reader stays", side="right")
        marrow.send(CTRL_H)
        points_at(marrow, "# Before", side="left")
        marrow.send(b"A transient" + ESC + b"uA newest" + ESC)
        windows.see_in_half(marrow, "# Before newest", 0)
        windows.see_in_half(marrow, "Before newest", 1)
        assert not any("transient" in row for row in windows.halves(marrow)[1])
        assert path.read_bytes() == original
        marrow.send(CTRL_L)
        points_at(marrow, "reader stays", side="right")
        for attempted in (b"i", b"ciw", b"S", b"R", b"s"):
            marrow.send(attempted + b":qa!\r\x1cgm:term\r" + ESC)
            marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
            points_at(marrow, "reader stays", side="right")
        for draft in ("w forbidden.txt", "write forbidden.txt", "wq", "wa", "wall", "%s/Before/changed/",
                      "edit!", "term", "terminal", "paste", "copyfile forbidden.txt", "gitdiff", "tabnew",
                      "buffer 1", "vsplit forbidden.txt"):
            command(marrow, draft)
            marrow.see("is read-only")
        assert not (root / "forbidden.txt").exists()
        assert path.read_bytes() == original
        command(marrow, "qa")
        marrow.see("s Save · d Discard")
        marrow.send(CTRL_C)
        points_at(marrow, "reader stays", side="right")
        marrow.send(CTRL_H)
        windows.see_in_half(marrow, "# Before newest", 0)
        # One source edit crosses 512 KiB. Delay its refusal until the idle
        # projection attempt; the reader's last successful version remains.
        marrow.send(b"7Gyy1000pggA source-only" + ESC)
        marrow.see("512 KiB")
        marrow.send(b"sh")
        marrow.see("Markdown outline exceeds 512 KiB")
        marrow.send(CTRL_C)
        absent(marrow, "Markdown headings")
        marrow.send(CTRL_L)
        marrow.status("NORMAL", dirty=False, buffer="[out of date]")
        points_at(marrow, "reader stays", side="right")
        windows.see_in_half(marrow, "Before newest", 1)
        trail(marrow, "# Before newest")
        assert "source-only" not in marrow.screen.display[-1]
        marrow.send(b"s ")
        marrow.see("Open Buffers")
        marrow.send(CTRL_C)
        points_at(marrow, "reader stays", side="right")
        marrow.send(b"sh")
        marrow.see("Markdown headings")
        marrow.see("H1  Before newest")
        preview(marrow, "Before newest")
        assert "source-only" not in "\n".join(row[marrow.screen.columns // 2:] for row in marrow.screen.display)
        marrow.send(CTRL_C + b"dd:qa!\r")
        points_at(marrow, "reader stays", side="right")
        marrow.send(b"sr")
        marrow.see("Markdown headings")
        marrow.send(b"H2")
        marrow.see("1/2")
        preview(marrow, "Last")
        marrow.send(CTRL_S)
        marrow.see("Headings open in this window only")
        marrow.send(b"\rdd:qa!\r")
        points_at(marrow, "Last", side="right")
        trail(marrow, "# Before newest > # Last")
        marrow.send(CTRL_O)
        points_at(marrow, "reader stays", side="right")
        marrow.send(CTRL_H)
        windows.caret(marrow, position="1:27", side="left", dirty=True)
        marrow.send(b"2uggA repaired" + ESC)
        windows.see_in_half(marrow, "Before newest repaired", 1)
        marrow.send(CTRL_L)
        points_at(marrow, "reader stays", side="right")
        trail(marrow, "# Before newest repaired")
        marrow.resize(73, 12)
        points_at(marrow, "reader stays", side="right")
        command(marrow, "bd!")
        marrow.status("NORMAL", dirty=True, buffer=path.name)
        absent(marrow, "[Rendered]")
        command(marrow, "qa")
        marrow.see("s Save · d Discard")
        marrow.send(CTRL_C)
        marrow.status("NORMAL", dirty=True, buffer=path.name)
        quit(marrow)
    assert path.read_bytes() == original


def reader_git(binary, root):
    p = root / "notes.md"
    p.write_text("# Start\n\n## Before\n\nlast\n")
    subprocess.run(["git", "init", "--template=", "-q", root], check=True, timeout=5)
    subprocess.run(["git", "-C", root, "add", "--", p.name], check=True, timeout=5)
    p.write_text("# Start\n\n## After\n\nlast\n")
    with windows.Pty(binary, root, p.name, columns=72, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"gm")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        marrow.wait(lambda: any("┃After" in row for row in marrow.screen.display),
                    "Git sign on rendered heading")
        marrow.send(b"]c")
        points_at(marrow, "After")
        quit(marrow)


def table_width(binary, root):
    p = root / "table.md"
    p.write_text("| Id | Action | Last |\n|---|---|---|\n"
                 "| 1 | alpha beta gamma delta epsilon zeta eta theta iota kappa | END |\n")
    with windows.Pty(binary, root, p.name, columns=43, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"gm")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        marrow.wait(lambda: any("alpha" in row and "END" in row for row in marrow.screen.display),
                    "first and last cells visible together")
        marrow.see("kappa")
        # The query spans two display rows. The underlying line and caret
        # stay put through changes to the pane width and wrap setting.
        marrow.send(b"/gamma delta epsilon zeta eta theta iota kappa\r")
        points_at(marrow, "gamma")
        marrow.send(b"/kappa\r")
        points_at(marrow, "kappa")
        narrow_y = marrow.screen.cursor.y
        assert narrow_y > 2
        marrow.resize(100, 12)
        marrow.see("alpha beta gamma delta epsilon zeta eta theta iota kappa")
        points_at(marrow, "kappa")
        assert marrow.screen.cursor.y == 2
        marrow.resize(43, 12)
        marrow.wait(lambda: any("alpha" in row and "END" in row for row in marrow.screen.display),
                    "table refitted after resize")
        points_at(marrow, "kappa")
        assert marrow.screen.cursor.y == narrow_y
        marrow.send(b"kl")
        marrow.wait(lambda: marrow.screen.cursor.y == narrow_y - 1, "move up one table display row")
        marrow.send(b"j")
        marrow.wait(lambda: marrow.screen.cursor.y == narrow_y, "move down one table display row")
        marrow.send(b"3G$")
        points_at(marrow, "D")
        quit(marrow)


def wraps_use_full_width(binary, root):
    p = root / "wide.md"
    prose = "a" * 78 + " last-word Zebra"
    code = "    " + "b" * 74 + " last-word CodeTail"
    p.write_text(f"{prose}\n\n```\n{code}\n```\n")
    with windows.Pty(binary, root, p.name, columns=89, rows=9) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"gm")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        rows = marrow.screen.display
        assert rows[0][2:81] == "a" * 78 + " ", rows
        assert rows[1].startswith("  last-word Zebra"), rows
        assert rows[3].startswith("2     " + "b" * 74 + " last-wor"), rows
        assert rows[4].startswith("  d CodeTail"), rows
        marrow.send(b"3G0j")
        points_at(marrow, "d CodeTail")
        marrow.send(b"gg0j")
        points_at(marrow, "last-word Zebra")
        marrow.send(b"[owj")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"]owgg0j")
        points_at(marrow, "last-word Zebra")
        marrow.resize(112, 9)
        marrow.see("a last-word Zebra")
        points_at(marrow, "last-word Zebra")
        quit(marrow)


def independent_viewports(binary, root):
    path = root / "passages.md"
    path.write_text("\n\n".join(f"# Topic {i:02}" for i in range(1, 31)))
    with windows.Pty(binary, root, path.name, columns=96, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"23G3l")
        marrow.status("NORMAL", dirty=False, position="23:4")
        source = tuple(marrow.screen.display[:-1])
        marrow.send(b"gm")
        points_at(marrow, "Topic 12")
        marrow.send(b"G?Topic 24\r")
        points_at(marrow, "Topic 24")
        reader = tuple(marrow.screen.display[:-1])
        marrow.send(b"gm")
        marrow.status("NORMAL", dirty=False, position="23:4")
        assert tuple(marrow.screen.display[:-1]) == source
        marrow.send(b"gm")
        points_at(marrow, "Topic 24")
        assert tuple(marrow.screen.display[:-1]) == reader
        quit(marrow)


def source_outline(binary, root):
    path = root / "outline.md"
    saved = "Preface\n\n# Outer\n\nLevel **Two**\n-------------\n\n###### Deep `code`\n\nLanding passage\n\n## Sibling\n"
    path.write_text(saved)
    columns = trail_columns(path, 155)
    with windows.Pty(binary, root, path.name, columns=columns, rows=24) as marrow:
        points_at(marrow, "Preface")
        assert "# Outer" not in marrow.screen.display[-1]
        marrow.send(b"sh")
        marrow.see("Markdown headings")
        marrow.see("4/4")
        rows = screen(marrow)
        assert rows.index("H1  Outer") < rows.index("H2  Level Two") < rows.index("H6  Deep code") < rows.index("H2  Sibling")
        marrow.send(b"H6")
        marrow.see("1/4")
        preview(marrow, "###### Deep `code`")
        marrow.send(ESC)
        marrow.see("Fuzzy · NORMAL")
        marrow.send(ESC + b"dd")
        points_at(marrow, "Preface")
        command(marrow, "vsplit")
        points_at(marrow, "Preface", side="right")
        marrow.send(b"sr")
        marrow.see("Return to the original Markdown window to resume the outline")
        points_at(marrow, "Preface", side="right")
        marrow.send(CTRL_H)
        points_at(marrow, "Preface", side="left")
        marrow.send(b"sr")
        marrow.see("1/4")
        marrow.send(b"\rdd:qa!\r")
        points_at(marrow, "###### Deep `code`")
        trail(marrow, "# Outer > # Level Two > # Deep code")
        marrow.send(b"A live" + ESC)
        trail(marrow, "# Outer > # Level Two > # Deep code live")
        marrow.send(b"shlive")
        marrow.see("1/4")
        preview(marrow, "###### Deep `code` live")
        marrow.send(CTRL_C)
        absent(marrow, "Markdown headings")
        marrow.send(b"j")
        trail(marrow, "# Outer > # Level Two > # Deep code live")
        marrow.send(b"]]")
        points_at(marrow, "## Sibling", side="left")
        trail(marrow, "# Outer > # Sibling")
        marrow.resize(46, 14)
        marrow.status("NORMAL", dirty=True, position="12:1", buffer=path.name)
        marrow.send(b"2d")
        marrow.wait(lambda: marrow.screen.display[-1].endswith("2d 12:1"), "narrow status retains pending input and position")
        assert "# Outer" not in marrow.screen.display[-1]
        marrow.send(ESC + CTRL_O + CTRL_O)
        points_at(marrow, "Preface", side="left")
        assert "# Outer" not in marrow.screen.display[-1]
        quit(marrow)
    assert path.read_text() == saved


def resumed_outline(binary, root):
    path = root / "resume.md"
    saved = "# Root\n\n## Early\n\n## Twin\n\n## Pick me\n\n## Last\n"
    path.write_text(saved)
    with windows.Pty(binary, root, path.name, columns=156, rows=23) as marrow:
        points_at(marrow, "# Root")
        marrow.send(b"sh" + CTRL_T + CTRL_T + b"H2 ")
        marrow.see("Exact · INSERT")
        marrow.see("4/5")
        marrow.send(DOWN * 2)
        preview(marrow, "## Pick me")
        marrow.send(CTRL_C)
        points_at(marrow, "# Root")
        marrow.send(b"3GO## Inserted" + ESC + b"ggsr")
        marrow.see("Exact · INSERT")
        marrow.see("5/6")
        preview(marrow, "## Pick me")
        marrow.send(b"\r")
        points_at(marrow, "## Pick me")
        marrow.send(CTRL_O)
        points_at(marrow, "# Root")
        marrow.send(b"Go## Pick me" + ESC + b"ggsr\r")
        marrow.see("Results changed; check selection and marks")
        marrow.send(b"\r")
        marrow.see("Markdown headings")
        marrow.send(CTRL_C)
        points_at(marrow, "# Root")

        # Fresh outlines retain both occurrences and can land on either one.
        marrow.send(b"shPick me")
        marrow.see("2/7")
        marrow.send(DOWN + b"\r")
        points_at(marrow, "## Pick me")
        marrow.status("NORMAL", dirty=True, position="12:1")
        marrow.send(CTRL_O)
        points_at(marrow, "# Root")
        marrow.send(b"sr\r")  # The same immutable revision distinguishes duplicates.
        marrow.status("NORMAL", dirty=True, position="12:1")
        marrow.send(b"ddggsr\r")     # But no ordinal may resume across the edit that removed it.
        marrow.see("Results changed; check selection and marks")
        marrow.see("1/6")
        marrow.send(b"\r" + CTRL_C)
        points_at(marrow, "# Root")
        quit(marrow)
    assert path.read_text() == saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-markdown-pty-") as temp:
        for name, run in (("toggle", toggle_style_and_navigation), ("split", split_refresh_and_refusals),
                          ("wrap", wraps_use_full_width), ("table", table_width), ("positions", independent_viewports),
                          ("outline", source_outline), ("resume", resumed_outline), ("media", media_motion),
                          ("local", local_media), ("git", reader_git)):
            with windows.pty.isolated_case(Path(temp), name) as root:
                run(binary, root)
    print("Markdown PTY: local projection, ownership, split refresh, wrap, outline, and status trail passed")


if __name__ == "__main__":
    main()
