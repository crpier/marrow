#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise manual highlights in a real editor with disposable workspace state."""

import argparse
import importlib.util
from pathlib import Path
import tempfile


spec = importlib.util.spec_from_file_location("interactive", Path(__file__).with_name("interactive-pty.py"))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

SOURCE = "Start here\nShipping rules\nDefault branch\nStaging fallback\nEnd\n"
ESC = b"\x1b[27u"


def normal(m, position=None, dirty=False):
    m.status("NORMAL", buffer="main.txt", position=position, dirty=dirty)


def copies(m, text, count):
    m.wait(lambda: sum(row.count(text) for row in m.screen.display) == count, f"{count} copies of {text}")


def annotate(m, keys, note):
    m.send(keys + b" a")
    m.see("NOTE · INSERT")
    m.send(note.encode() + b"\x13")
    normal(m)
    m.see(note.split("\r")[0])


def quit_editor(m):
    m.send(b":qa\r")
    m.finish()


def editing(binary, root):
    with fixture.Pty(binary, root, "main.txt", columns=112, rows=20) as m:
        normal(m, "1:1")
        annotate(m, b"2GV", "Check policy\rBefore launch")
        m.cursor_on("S")
        source_row = m.screen.cursor.y
        assert "Before launch" in m.screen.display[source_row - 1]
        assert "Check policy" in m.screen.display[source_row - 2]
        m.send(b" a")
        m.see("NOTE · NORMAL")
        m.send(b"A draft\x03")
        normal(m)
        copies(m, "draft", 0)
        m.send(b" a")
        m.see("NOTE · NORMAL")
        m.send(b"ggA amended\x13")
        normal(m)
        m.see("Check policy amended")
        m.send(b"u")
        copies(m, "amended", 0)
        m.see("Check policy")
        m.send(b"dd")
        normal(m, dirty=True)
        copies(m, "Check policy", 0)
        m.send(b"u")
        normal(m)
        m.see("Check policy")
        m.send(b"4Gviw hgg")
        normal(m, "1:1")
        m.send(b"2]h")
        normal(m, "4:1")
        m.send(b"\x0f")
        normal(m, "1:1")
        m.send(b"]h")
        normal(m, "2:1")
        m.send(b":vsplit\r")
        copies(m, "Check policy", 2)
        m.send(b"yov")
        copies(m, "Check policy", 1)
        m.send(b"]ov")
        copies(m, "Check policy", 2)
        m.send(b"[ov")
        copies(m, "Check policy", 1)
        m.send(b":q\r")
        copies(m, "Shipping rules", 1)
        m.send(b":highlightclear\r")
        copies(m, "Check policy", 0)
        m.send(b"u")
        m.see("Check policy")
        m.send(b"\x12")
        copies(m, "Check policy", 0)
        quit_editor(m)


def pickers(binary, root):
    with fixture.Pty(binary, root, "main.txt", columns=112, rows=26) as m:
        normal(m, "1:1")
        annotate(m, b"2GVj", "Outer passage")
        annotate(m, b"3G0viw", "Inner note")
        m.send(b" h")
        m.see("Remove highlight")
        m.send(b"\r")
        normal(m)
        copies(m, "Inner note", 0)
        m.see("Outer passage")
        m.send(b"u")
        m.see("Inner note")
        m.send(b" a")
        m.see("Annotate highlight")
        m.send(b"\x03")
        normal(m)
        m.send(b":e other.txt\r")
        m.status("NORMAL", buffer="other.txt", dirty=False)
        m.send(b"sH")
        m.see("Highlights")
        m.send(b"Inner")
        m.see("1/2")
        m.send(b"\r")
        normal(m, "3:1")
        m.send(b":highlights\r")
        m.see("Highlights")
        m.send(b"Outer")
        m.see("1/2")
        m.send(b"\x18")
        m.see("Append to Quickfix")
        m.send(b"Policies\x0e")
        m.see("Policies: 1 added, 0 duplicates skipped")
        m.see("1/2")
        m.send(b"\x11")
        m.see("main.txt|2 col 1|")
        m.send(b"q")
        normal(m)
        m.send(b"sH")
        m.see("Highlights")
        m.send(b"\t")
        m.see("1 marked")
        m.send(ESC + b"dd")
        m.see("1/1")
        m.send(b"\x03")
        normal(m)
        m.send(b"u")
        m.see("Inner note")
        m.see("Outer passage")
        quit_editor(m)


def restore(binary, root):
    with fixture.Pty(binary, root, "--restore", columns=100, rows=18) as m:
        m.status("NORMAL", dirty=False)
        m.send(b":e main.txt\r")
        normal(m)
        annotate(m, b"2GV", "Remember policy")
        m.send(b":bd\r")
        copies(m, "Shipping rules", 0)
        m.send(b":e main.txt\r")
        normal(m)
        m.see("Remember policy")
        m.send(b":bd\r")
        copies(m, "Shipping rules", 0)
        m.send(b":highlightclear!\r")
        m.see("Highlights cleared")
        m.send(b":e main.txt\r")
        normal(m)
        copies(m, "Remember policy", 0)
        m.send(b"u")
        m.see("Remember policy")
        quit_editor(m)
    snapshot, = (root.parent / "state" / "marrow" / "workspaces").glob("*.bin")
    assert b"Shipping rules" not in snapshot.read_bytes()
    with fixture.Pty(binary, root, "main.txt", columns=100, rows=18) as m:
        normal(m)
        copies(m, "Remember policy", 0)
        quit_editor(m)
    (root / "main.txt").write_text("Inserted elsewhere\n" + SOURCE)
    with fixture.Pty(binary, root, "--restore", columns=100, rows=18) as m:
        normal(m)
        m.see("Remember policy")
        m.send(b"gg]h")
        normal(m, "3:1")
        quit_editor(m)
    (root / "main.txt").write_text(SOURCE + "Shipping rules\n")
    with fixture.Pty(binary, root, "--restore", columns=100, rows=18) as m:
        normal(m)
        copies(m, "Remember policy", 0)
        quit_editor(m)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="marrow-highlights-") as temp:
        for case in (editing, pickers, restore):
            with fixture.isolated_case(Path(temp), case.__name__) as home:
                root = home / "project"
                root.mkdir()
                (root / "main.txt").write_text(SOURCE)
                (root / "other.txt").write_text("Different file\n")
                case(str(args.binary.absolute()), root)
                if case != restore:
                    assert (root / "main.txt").read_text() == SOURCE
    print("Blood manual highlight PTY passed")


if __name__ == "__main__":
    main()
