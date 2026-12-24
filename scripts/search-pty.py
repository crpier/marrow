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


# Reuse the same PTY harness (including terminal restoration checks), not the
# other suite's tests. The script name has a hyphen, so normal import won't work.
spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)


CTRL_C = b"\x03"
CTRL_T = b"\x14"
CTRL_Y = b"\x19"
ESC = b"\x1b"


def paste(text):
    return b"\x1b[200~" + text + b"\x1b[201~"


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


def substitute(binary, root):
    path = root / "replace.txt"
    original = b"foo foo\r\nfoo bar foo\r\nfoo foo\r\nend\r\n"
    path.write_bytes(original)
    with pty.Pty(binary, root, path.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"j$:s/foo/pear/")
        marrow.status("COMMAND · INSERT", dirty=False, position="2:11")
        assert "pear bar" not in "\n".join(marrow.screen.display)
        marrow.send(b"\r")
        marrow.see("Replaced 1")
        marrow.see("pear bar foo")
        marrow.status("NORMAL", dirty=True, position="2:1")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, position="2:11")
        marrow.send(b":%s/foo/pear/gc\ra")  # Review choices in the submission burst are ignored.
        marrow.see("1/6 y/n/a, q cancel")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-search-pty-") as temp:
        for case in (navigation, modes_and_viewport, substitute):
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Marrow search and substitute PTY checks passed")


if __name__ == "__main__":
    main()
