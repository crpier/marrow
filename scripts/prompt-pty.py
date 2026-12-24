#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise the editor/PTY boundary for Marrow's modal single-line inputs."""

import argparse
import importlib.util
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)

ESC = b"\x1b"
CANCEL = b"\x03"
LEFT = b"\x1b[D"
DOWN = b"\x1b[B"


def paste(text):
    return b"\x1b[200~" + text + b"\x1b[201~"


def draft(marrow, text, cursor=None):
    def matches():
        caret = marrow.screen.cursor
        if caret.hidden:
            return False
        start = caret.x - (len(text) if cursor is None else cursor)
        return start >= 0 and marrow.screen.display[caret.y][start : start + len(text)] == text

    marrow.wait(matches, f"prompt {text!r} with the real caret at {cursor!r}")


def modal_command(binary, root):
    path = root / "source.txt"
    path.write_text("cat proof\n")
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b'"ayiwA!')
        marrow.status("INSERT", dirty=True)
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":w .txt")
        draft(marrow, ":w .txt")
        marrow.send(ESC)
        marrow.status("COMMAND · NORMAL", dirty=True)
        marrow.send(b'0w"aP')
        draft(marrow, ":w cat.txt", 5)  # Document's named yank, before the dot.
        marrow.send(b"u")
        draft(marrow, ":w .txt", 3)
        marrow.send(b"\x12")
        draft(marrow, ":w cat.txt", 5)
        marrow.send(b'0w"byiw\r')  # Yank within the prompt, then submit from Normal.
        marrow.see("Copy written")
        assert (root / "cat.txt").read_text() == "cat proof!\n"
        assert path.read_text() == "cat proof\n"
        marrow.send(b'u0"bP')  # Document undo still removes its own Insert; prompt register survives.
        marrow.see("catcat proof")
        marrow.send(b"u:noh\r:")
        draft(marrow, ":")
        marrow.see("History")
        assert not any("cat.txt" in row for row in marrow.screen.display), "path operands are not recalled"
        marrow.send(DOWN)
        draft(marrow, ":noh")
        marrow.send(ESC)  # Leave history preview before leaving modal Insert.
        draft(marrow, ":")
        marrow.status("COMMAND · INSERT", dirty=False)
        marrow.send(DOWN + b"\r")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":q\r")
        marrow.finish()

    saved = root / "state/marrow/prompt-blood-v1/commands"
    assert saved.read_text().splitlines() == ["q", "noh"]
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"@:")
        marrow.see("No previous colon command")
        marrow.send(b":")
        draft(marrow, ":")
        marrow.see("History")  # Arrives from the lazy private-state load.
        marrow.send(DOWN + DOWN)
        draft(marrow, ":noh")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"2@:")
        marrow.see("@: takes no count")
        marrow.send(b"@::q\r")
        marrow.finish()


def cancel_and_refuse(binary, root):
    path = root / "guard.txt"
    path.write_text("first cat\nsecond cat\nlast\n")
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"/cat")
        marrow.status("SEARCH · INSERT", dirty=False, position="1:7")
        draft(marrow, "/cat")
        marrow.send(LEFT)
        draft(marrow, "/cat", 3)
        marrow.send(ESC)
        marrow.status("SEARCH · NORMAL", dirty=False, position="1:7")
        marrow.send(b"0vl")
        marrow.status("SEARCH · VISUAL", dirty=False, position="1:7")
        draft(marrow, "/cat", 2)
        cursor = marrow.screen.cursor
        assert marrow.screen.buffer[cursor.y][cursor.x].bg != marrow.screen.buffer[cursor.y][cursor.x - 2].bg
        marrow.send(ESC)
        marrow.status("SEARCH · NORMAL", dirty=False, position="1:7")
        draft(marrow, "/cat", 2)
        marrow.send(CANCEL)
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.cursor_on("f")

        marrow.send(b"A!")
        marrow.status("INSERT", dirty=True)
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":q!")
        draft(marrow, ":q!")
        marrow.send(paste(b"\x1b]52;c;DANGEROUS\x07\n"))
        marrow.see("printable and on one line")
        marrow.send(b"\r")
        # A fresh Escape returns to Normal; it must not start a document
        # editing tail or let the guarded Enter execute the old forced quit.
        marrow.send(ESC)
        marrow.status("COMMAND · NORMAL", dirty=True)
        draft(marrow, ":q!", 2)
        marrow.send(b"0\"+cc")
        marrow.see("not available inside a prompt")
        # CSI-u Escape is unambiguous in the same burst as the next count.
        marrow.send(b"ddQ\r\x1b[27u10001i")
        marrow.see("printable and on one line")
        marrow.send(b"Qdd\r" + CANCEL)
        marrow.status("NORMAL", dirty=True)
        marrow.see("first cat!")
        assert b"\x1b]52;c;DANGEROUS" not in marrow.output
        assert b"\x1b]5522;" not in marrow.output
        marrow.send(b"u:q\r")
        marrow.finish()
    assert path.read_text() == "first cat\nsecond cat\nlast\n"


def pending_search(binary, root):
    path = root / "pending.txt"
    original = "first source\n" + "unused row\n" * 9000 + "distant needle\n"
    path.write_text(original)
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"/needle")
        marrow.status("SEARCH · INSERT", dirty=False, position="9002:9")
        draft(marrow, "/needle")
        # A changed query invalidates its checked result. Enter now waits on
        # the worker: cancel it with destructive keys on either side of Ctrl-c.
        marrow.send(b"\x7fe\rdd\x03dd")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.cursor_on("f")
        # A fresh query must own the frame; no late /needle reply can jump it.
        marrow.send(b"/source")
        marrow.status("SEARCH · INSERT", dirty=False, position="1:7")
        draft(marrow, "/source")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False, position="1:7")
        marrow.send(b":w\r")
        marrow.see("Wrote")
        marrow.send(b":q\r")
        marrow.finish()
    assert path.read_text() == original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-prompt-pty-") as temp:
        for case in (modal_command, cancel_and_refuse, pending_search):
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Marrow modal prompt PTY checks passed")


if __name__ == "__main__":
    main()
