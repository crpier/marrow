#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Local Markdown through the actual editor, worker, and terminal protocol."""

import argparse
import importlib.util
from pathlib import Path
import tempfile

from wcwidth import wcswidth

spec = importlib.util.spec_from_file_location("den_windows_pty", Path(__file__).with_name("windows-pty.py"))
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


def screen(den):
    return "\n".join(den.screen.display)


def absent(den, text):
    den.wait(lambda: text not in screen(den), f"absence of {text!r}")


def points_at(den, text, *, side=None):
    def matches():
        x, y = den.screen.cursor.x, den.screen.cursor.y
        if side is not None and (x > den.screen.columns // 2) != (side == "right"):
            return False
        return not den.screen.cursor.hidden and den.screen.display[y][x:].startswith(text)

    den.wait(matches, f"caret at {text!r} in {side or 'the'} pane")


def trail_columns(path, minimum):
    # A nested TMPDIR can make the absolute path crowd out the trail.
    # Reserve room for the longest trail, mode, markers, and position.
    return max(minimum, wcswidth(str(path.resolve())) + 80)


def trail(den, text):
    den.wait(lambda: text in den.screen.display[-1], f"status trail {text!r}")


def preview(den, text):
    def focused():
        for y, row in enumerate(den.screen.display[:-1]):
            at = row.find(text, den.screen.columns // 2)
            if at >= 0 and den.screen.buffer[y][at].bg == "303347":
                return True
        return False

    den.wait(focused, f"focused preview containing {text!r}")


def ink_at(den, text):
    den.see(text)
    for y, row in enumerate(den.screen.display):
        if text in row:
            return den.screen.buffer[y][row.index(text)]
    raise AssertionError(text)


def command(den, text):
    den.send(b":" + text.encode() + b"\r")


def quit(den):
    command(den, "qa!")
    den.finish()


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
    with windows.Pty(binary, root, other.name, columns=112, rows=18) as den:
        command(den, f"e {path.name}")
        den.see("# Alpha *intro*")
        den.send(b"2]2")
        points_at(den, "## Third")
        den.send(CTRL_O)
        points_at(den, "# Alpha")
        den.send(b"3GA live-draft" + ESC)
        den.see("live-draft")
        den.status("NORMAL", dirty=True)
        den.send(b"5Ggm")  # The opening fence has no reader row: land on the previous passage.
        points_at(den, "Some strong")
        den.status("NORMAL", dirty=False, buffer="[Rendered]")
        assert ink_at(den, "Alpha").bold
        assert ink_at(den, "strong").bold
        assert ink_at(den, "lean").italics
        assert ink_at(den, "jump here").underscore
        assert ink_at(den, "literal").fg == "a6da95"
        assert ink_at(den, "return").fg == "c6a0f6"
        assert "**strong**" not in screen(den) and "```" not in screen(den)
        assert hazard not in den.output and path.read_bytes() == original
        command(den, "buffers")
        den.see("Open Buffers")
        den.see("other.txt")
        # The item row shows the reader replacing its source, not a second stop.
        assert den.screen.display[0].count("notes.md") == 1, den.screen.display
        den.send(CTRL_C)
        absent(den, "Open Buffers")
        den.send(windows.ALT)
        den.status("NORMAL", dirty=False, buffer=other.name)
        den.send(b"]b")
        den.status("NORMAL", dirty=False, buffer="[Rendered]")
        command(den, "buffers")
        den.see("Open Buffers")
        den.send(b"other.txt")
        den.see("unrelated alternate")
        den.send(b"\rdd:qa!\r")
        den.status("NORMAL", dirty=False, buffer=other.name)
        points_at(den, "unrelated alternate")
        den.send(windows.ALT)
        den.status("NORMAL", dirty=False, buffer="[Rendered]")
        den.send(b"gg2]2")
        points_at(den, "Third")
        den.send(b"[[")
        points_at(den, "Second")
        den.send(CTRL_O)
        points_at(den, "Third")
        den.send(b"/jump here\r")
        points_at(den, "jump here")
        assert ink_at(den, "jump here").bg == "455c6d"
        den.send(b"K")
        den.see("Link destination")
        den.see("#third")
        den.send(b"K" + ESC)
        points_at(den, "jump here")
        den.send(b"gf")
        points_at(den, "Third")
        den.send(CTRL_O)
        points_at(den, "jump here")
        den.send(b"/strong\r")
        points_at(den, "strong")
        den.send(b"v5l")
        den.status("VISUAL", dirty=False)
        assert ink_at(den, "strong").bg == "494d64"
        den.send(b"y")
        den.status("NORMAL", dirty=False)
        command(den, "render")
        den.status("NORMAL", dirty=True, position="5:1")
        points_at(den, "```python")
        den.send(b"u")
        absent(den, "live-draft")
        den.status("NORMAL", dirty=False)
        # A reader yank is an ordinary shared register, not Markdown source bytes.
        den.send(b"gg0P")
        den.see("strong# Alpha")
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        den.send(b"gm")
        points_at(den, "strong and")
        quit(den)
    assert path.read_bytes() == original


def split_refresh_and_refusals(binary, root):
    path = root / "live.markdown"
    payload = "X" * 530
    original = ("# Before\n\nreader stays here\n\n## Last\n\n" + payload + "\n").encode()
    path.write_bytes(original)
    columns = trail_columns(path, 156)
    with windows.Pty(binary, root, path.name, columns=columns, rows=19) as den:
        den.status("NORMAL", dirty=False)
        command(den, "vsplit")
        windows.caret(den, position="1:1", side="right")
        den.send(b"gm" + ESC)
        den.status("NORMAL", dirty=False, position="1:1")
        den.see("Markdown operation canceled")
        absent(den, "[Rendered]")
        den.send(b"gm")
        den.status("NORMAL", dirty=False, buffer="[Rendered]")
        den.send(b"/reader stays\r")
        points_at(den, "reader stays", side="right")
        den.send(CTRL_H)
        points_at(den, "# Before", side="left")
        den.send(b"A transient" + ESC + b"uA newest" + ESC)
        windows.see_in_half(den, "# Before newest", 0)
        windows.see_in_half(den, "Before newest", 1)
        assert not any("transient" in row for row in windows.halves(den)[1])
        assert path.read_bytes() == original
        den.send(CTRL_L)
        points_at(den, "reader stays", side="right")
        for attempted in (b"i", b"ciw", b"S", b"R", b"s"):
            den.send(attempted + b":qa!\r\x1cgm:term\r" + ESC)
            den.status("NORMAL", dirty=False, buffer="[Rendered]")
            points_at(den, "reader stays", side="right")
        for draft in ("w forbidden.txt", "write forbidden.txt", "wq", "wa", "wall", "%s/Before/changed/",
                      "edit!", "term", "terminal", "paste", "copyfile forbidden.txt", "gitdiff", "tabnew",
                      "buffer 1", "vsplit forbidden.txt"):
            command(den, draft)
            den.see("is read-only")
        assert not (root / "forbidden.txt").exists()
        assert path.read_bytes() == original
        command(den, "qa")
        den.see("Unsaved changes")
        den.send(CTRL_H)
        windows.see_in_half(den, "# Before newest", 0)
        # One source edit crosses 512 KiB. Delay its refusal until the idle
        # projection attempt; the reader's last successful version remains.
        den.send(b"7Gyy1000pggA source-only" + ESC)
        den.see("512 KiB")
        den.send(b"sh")
        den.see("Markdown outline exceeds 512 KiB")
        den.send(CTRL_C)
        absent(den, "Markdown headings")
        den.send(CTRL_L)
        den.status("NORMAL", dirty=False, buffer="[out of date]")
        points_at(den, "reader stays", side="right")
        windows.see_in_half(den, "Before newest", 1)
        trail(den, "# Before newest")
        assert "source-only" not in den.screen.display[-1]
        den.send(b"s ")
        den.see("Open Buffers")
        den.send(CTRL_C)
        points_at(den, "reader stays", side="right")
        den.send(b"sh")
        den.see("Markdown headings")
        den.see("H1  Before newest")
        preview(den, "Before newest")
        assert "source-only" not in "\n".join(row[den.screen.columns // 2:] for row in den.screen.display)
        den.send(CTRL_C + b"dd:qa!\r")
        points_at(den, "reader stays", side="right")
        den.send(b"sr")
        den.see("Markdown headings")
        den.send(b"H2")
        den.see("1/2")
        preview(den, "Last")
        den.send(CTRL_S)
        den.see("Headings open in this window only")
        den.send(b"\rdd:qa!\r")
        points_at(den, "Last", side="right")
        trail(den, "# Before newest > # Last")
        den.send(CTRL_O)
        points_at(den, "reader stays", side="right")
        den.send(CTRL_H)
        windows.caret(den, position="1:27", side="left", dirty=True)
        den.send(b"2uggA repaired" + ESC)
        windows.see_in_half(den, "Before newest repaired", 1)
        den.send(CTRL_L)
        points_at(den, "reader stays", side="right")
        trail(den, "# Before newest repaired")
        den.resize(73, 12)
        points_at(den, "reader stays", side="right")
        command(den, "bd!")
        den.status("NORMAL", dirty=True, buffer=path.name)
        absent(den, "[Rendered]")
        command(den, "qa")
        den.see("Unsaved changes")
        quit(den)
    assert path.read_bytes() == original


def wraps_use_full_width(binary, root):
    p = root / "wide.md"
    prose = "a" * 78 + " last-word Zebra"
    code = "    " + "b" * 74 + " last-word CodeTail"
    p.write_text(f"{prose}\n\n```\n{code}\n```\n")
    with windows.Pty(binary, root, p.name, columns=89, rows=9) as den:
        den.status("NORMAL", dirty=False)
        den.send(b"gm")
        den.status("NORMAL", dirty=False, buffer="[Rendered]")
        rows = den.screen.display
        assert rows[0][2:81] == "a" * 78 + " ", rows
        assert rows[1].startswith("  last-word Zebra"), rows
        assert rows[3].startswith("2     " + "b" * 74 + " last-wor"), rows
        assert rows[4].startswith("  d CodeTail"), rows
        den.send(b"3G0j")
        points_at(den, "d CodeTail")
        den.send(b"gg0j")
        points_at(den, "last-word Zebra")
        den.send(b"[owj")
        den.status("NORMAL", dirty=False, position="2:1")
        den.send(b"]owgg0j")
        points_at(den, "last-word Zebra")
        den.resize(112, 9)
        den.see("a last-word Zebra")
        points_at(den, "last-word Zebra")
        quit(den)


def independent_viewports(binary, root):
    path = root / "passages.md"
    path.write_text("\n\n".join(f"# Topic {i:02}" for i in range(1, 31)))
    with windows.Pty(binary, root, path.name, columns=96, rows=12) as den:
        den.status("NORMAL", dirty=False)
        den.send(b"23G3l")
        den.status("NORMAL", dirty=False, position="23:4")
        source = tuple(den.screen.display[:-1])
        den.send(b"gm")
        points_at(den, "Topic 12")
        den.send(b"G?Topic 24\r")
        points_at(den, "Topic 24")
        reader = tuple(den.screen.display[:-1])
        den.send(b"gm")
        den.status("NORMAL", dirty=False, position="23:4")
        assert tuple(den.screen.display[:-1]) == source
        den.send(b"gm")
        points_at(den, "Topic 24")
        assert tuple(den.screen.display[:-1]) == reader
        quit(den)


def source_outline(binary, root):
    path = root / "outline.md"
    saved = "Preface\n\n# Outer\n\nLevel **Two**\n-------------\n\n###### Deep `code`\n\nLanding passage\n\n## Sibling\n"
    path.write_text(saved)
    columns = trail_columns(path, 155)
    with windows.Pty(binary, root, path.name, columns=columns, rows=24) as den:
        points_at(den, "Preface")
        assert "# Outer" not in den.screen.display[-1]
        den.send(b"sh")
        den.see("Markdown headings")
        den.see("4/4")
        rows = screen(den)
        assert rows.index("H1  Outer") < rows.index("H2  Level Two") < rows.index("H6  Deep code") < rows.index("H2  Sibling")
        den.send(b"H6")
        den.see("1/4")
        preview(den, "###### Deep `code`")
        den.send(ESC)
        den.see("Fuzzy · NORMAL")
        den.send(ESC + b"dd")
        points_at(den, "Preface")
        command(den, "vsplit")
        points_at(den, "Preface", side="right")
        den.send(b"sr")
        den.see("Return to the original Markdown window to resume the outline")
        points_at(den, "Preface", side="right")
        den.send(CTRL_H)
        points_at(den, "Preface", side="left")
        den.send(b"sr")
        den.see("1/4")
        den.send(b"\rdd:qa!\r")
        points_at(den, "###### Deep `code`")
        trail(den, "# Outer > # Level Two > # Deep code")
        den.send(b"A live" + ESC)
        trail(den, "# Outer > # Level Two > # Deep code live")
        den.send(b"shlive")
        den.see("1/4")
        preview(den, "###### Deep `code` live")
        den.send(CTRL_C)
        absent(den, "Markdown headings")
        den.send(b"j")
        trail(den, "# Outer > # Level Two > # Deep code live")
        den.send(b"]]")
        points_at(den, "## Sibling", side="left")
        trail(den, "# Outer > # Sibling")
        den.resize(46, 14)
        den.status("NORMAL", dirty=True, position="12:1", buffer=path.name)
        den.send(b"2d")
        den.wait(lambda: den.screen.display[-1].endswith("2d 12:1"), "narrow status retains pending input and position")
        assert "# Outer" not in den.screen.display[-1]
        den.send(ESC + CTRL_O + CTRL_O)
        points_at(den, "Preface", side="left")
        assert "# Outer" not in den.screen.display[-1]
        quit(den)
    assert path.read_text() == saved


def resumed_outline(binary, root):
    path = root / "resume.md"
    saved = "# Root\n\n## Early\n\n## Twin\n\n## Pick me\n\n## Last\n"
    path.write_text(saved)
    with windows.Pty(binary, root, path.name, columns=156, rows=23) as den:
        points_at(den, "# Root")
        den.send(b"sh" + CTRL_T + CTRL_T + b"H2 ")
        den.see("Exact · INSERT")
        den.see("4/5")
        den.send(DOWN * 2)
        preview(den, "## Pick me")
        den.send(CTRL_C)
        points_at(den, "# Root")
        den.send(b"3GO## Inserted" + ESC + b"ggsr")
        den.see("Exact · INSERT")
        den.see("5/6")
        preview(den, "## Pick me")
        den.send(b"\r")
        points_at(den, "## Pick me")
        den.send(CTRL_O)
        points_at(den, "# Root")
        den.send(b"Go## Pick me" + ESC + b"ggsr\r")
        den.see("Results changed; check selection and marks")
        den.send(b"\r")
        den.see("Markdown headings")
        den.send(CTRL_C)
        points_at(den, "# Root")

        # Fresh outlines retain both occurrences and can land on either one.
        den.send(b"shPick me")
        den.see("2/7")
        den.send(DOWN + b"\r")
        points_at(den, "## Pick me")
        den.status("NORMAL", dirty=True, position="12:1")
        den.send(CTRL_O)
        points_at(den, "# Root")
        den.send(b"sr\r")  # The same immutable revision distinguishes duplicates.
        den.status("NORMAL", dirty=True, position="12:1")
        den.send(b"ddggsr\r")     # But no ordinal may resume across the edit that removed it.
        den.see("Results changed; check selection and marks")
        den.see("1/6")
        den.send(b"\r" + CTRL_C)
        points_at(den, "# Root")
        quit(den)
    assert path.read_text() == saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-markdown-pty-") as temp:
        for name, run in (("toggle", toggle_style_and_navigation), ("split", split_refresh_and_refusals),
                          ("wrap", wraps_use_full_width), ("positions", independent_viewports),
                          ("outline", source_outline), ("resume", resumed_outline)):
            with windows.pty.isolated_case(Path(temp), name) as root:
                run(binary, root)
    print("Markdown PTY: local projection, ownership, split refresh, wrap, outline, and status trail passed")


if __name__ == "__main__":
    main()
