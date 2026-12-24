#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise the editor/PTY boundary for Den's modal single-line inputs."""

import argparse
import importlib.util
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)

ESC = b"\x1b"
CANCEL = b"\x03"
LEFT = b"\x1b[D"
DOWN = b"\x1b[B"


def paste(text):
    return b"\x1b[200~" + text + b"\x1b[201~"


def draft(den, text, cursor=None):
    def matches():
        caret = den.screen.cursor
        if caret.hidden:
            return False
        start = caret.x - (len(text) if cursor is None else cursor)
        return start >= 0 and den.screen.display[caret.y][start : start + len(text)] == text

    den.wait(matches, f"prompt {text!r} with the real caret at {cursor!r}")


def modal_command(binary, root):
    path = root / "source.txt"
    path.write_text("cat proof\n")
    with pty.Pty(binary, root, path.name, columns=100) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b'"ayiwA!')
        den.status("INSERT", dirty=True)
        den.send(ESC)
        den.status("NORMAL", dirty=True)
        den.send(b":w .txt")
        draft(den, ":w .txt")
        den.send(ESC)
        den.status("COMMAND · NORMAL", dirty=True)
        den.send(b'0w"aP')
        draft(den, ":w cat.txt", 5)  # Document's named yank, before the dot.
        den.send(b"u")
        draft(den, ":w .txt", 3)
        den.send(b"\x12")
        draft(den, ":w cat.txt", 5)
        den.send(b'0w"byiw\r')  # Yank within the prompt, then submit from Normal.
        den.see("Copy written")
        assert (root / "cat.txt").read_text() == "cat proof!\n"
        assert path.read_text() == "cat proof\n"
        den.send(b'u0"bP')  # Document undo still removes its own Insert; prompt register survives.
        den.see("catcat proof")
        den.send(b"u:noh\r:")
        draft(den, ":")
        den.see("History")
        assert not any("cat.txt" in row for row in den.screen.display), "path operands are not recalled"
        den.send(DOWN)
        draft(den, ":noh")
        den.send(ESC)  # Leave history preview before leaving modal Insert.
        draft(den, ":")
        den.status("COMMAND · INSERT", dirty=False)
        den.send(DOWN + b"\r")
        den.status("NORMAL", dirty=False)
        den.send(b":q\r")
        den.finish()

    saved = root / "state/den/prompt-blood-v1/commands"
    assert saved.read_text().splitlines() == ["q", "noh"]
    with pty.Pty(binary, root, path.name, columns=100) as den:
        den.status("NORMAL", dirty=False)
        den.send(b"@:")
        den.see("No previous colon command")
        den.send(b":")
        draft(den, ":")
        den.see("History")  # Arrives from the lazy private-state load.
        den.send(DOWN + DOWN)
        draft(den, ":noh")
        den.send(b"\r")
        den.status("NORMAL", dirty=False)
        den.send(b"2@:")
        den.see("@: takes no count")
        den.send(b"@::q\r")
        den.finish()


def cancel_and_refuse(binary, root):
    path = root / "guard.txt"
    path.write_text("first cat\nsecond cat\nlast\n")
    with pty.Pty(binary, root, path.name, columns=100) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"/cat")
        den.status("SEARCH · INSERT", dirty=False, position="1:7")
        draft(den, "/cat")
        den.send(LEFT)
        draft(den, "/cat", 3)
        den.send(ESC)
        den.status("SEARCH · NORMAL", dirty=False, position="1:7")
        den.send(b"0vl")
        den.status("SEARCH · VISUAL", dirty=False, position="1:7")
        draft(den, "/cat", 2)
        cursor = den.screen.cursor
        assert den.screen.buffer[cursor.y][cursor.x].bg != den.screen.buffer[cursor.y][cursor.x - 2].bg
        den.send(ESC)
        den.status("SEARCH · NORMAL", dirty=False, position="1:7")
        draft(den, "/cat", 2)
        den.send(CANCEL)
        den.status("NORMAL", dirty=False, position="1:1")
        den.cursor_on("f")

        den.send(b"A!")
        den.status("INSERT", dirty=True)
        den.send(ESC)
        den.status("NORMAL", dirty=True)
        den.send(b":q!")
        draft(den, ":q!")
        den.send(paste(b"\x1b]52;c;DANGEROUS\x07\n"))
        den.see("printable and on one line")
        den.send(b"\r")
        # A fresh Escape returns to Normal; it must not start a document
        # editing tail or let the guarded Enter execute the old forced quit.
        den.send(ESC)
        den.status("COMMAND · NORMAL", dirty=True)
        draft(den, ":q!", 2)
        den.send(b"0\"+cc")
        den.see("not available inside a prompt")
        # CSI-u Escape is unambiguous in the same burst as the next count.
        den.send(b"ddQ\r\x1b[27u10001i")
        den.see("printable and on one line")
        den.send(b"Qdd\r" + CANCEL)
        den.status("NORMAL", dirty=True)
        den.see("first cat!")
        assert b"\x1b]52;c;DANGEROUS" not in den.output
        assert b"\x1b]5522;" not in den.output
        den.send(b"u:q\r")
        den.finish()
    assert path.read_text() == "first cat\nsecond cat\nlast\n"


def pending_search(binary, root):
    path = root / "pending.txt"
    original = "first source\n" + "unused row\n" * 9000 + "distant needle\n"
    path.write_text(original)
    with pty.Pty(binary, root, path.name, columns=100) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"/needle")
        den.status("SEARCH · INSERT", dirty=False, position="9002:9")
        draft(den, "/needle")
        # A changed query invalidates its checked result. Enter now waits on
        # the worker: cancel it with destructive keys on either side of Ctrl-c.
        den.send(b"\x7fe\rdd\x03dd")
        den.status("NORMAL", dirty=False, position="1:1")
        den.cursor_on("f")
        # A fresh query must own the frame; no late /needle reply can jump it.
        den.send(b"/source")
        den.status("SEARCH · INSERT", dirty=False, position="1:7")
        draft(den, "/source")
        den.send(b"\r")
        den.status("NORMAL", dirty=False, position="1:7")
        den.send(b":w\r")
        den.see("Wrote")
        den.send(b":q\r")
        den.finish()
    assert path.read_text() == original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-prompt-pty-") as temp:
        for case in (modal_command, cancel_and_refuse, pending_search):
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Den modal prompt PTY checks passed")


if __name__ == "__main__":
    main()
