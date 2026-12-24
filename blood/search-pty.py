#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project blood/search-pty.py blood/.blood/den

Drives the real Blood executable in a POSIX PTY; pyte observes the screen.
"""

import argparse
import importlib.util
from pathlib import Path
import tempfile


# Reuse the same PTY harness (including terminal restoration checks), not the
# other suite's tests. The script name has a hyphen, so normal import won't work.
spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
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
    with pty.Pty(binary, root, first.name, columns=100) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"f?")  # Find gets the '?', rather than a new search prompt.
        den.status("NORMAL", dirty=False, position="1:5")
        den.send(b"r/")  # Replacement gets the '/'.
        den.status("NORMAL", dirty=True, position="1:5")
        den.see("fox /")
        den.send(b"u0d/")  # Unsupported pending operator search must not open a prompt.
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"/cat")
        den.status("SEARCH · INSERT", dirty=False, position="2:1")
        den.see("/cat")
        den.see("Exact")
        den.see("1/4")
        den.send(b"\r")
        den.status("NORMAL", dirty=False, position="2:1")
        den.send(b"2n")
        den.status("NORMAL", dirty=False, position="2:14")
        den.see("3/4")
        den.send(b"?cat")
        den.status("SEARCH · INSERT", dirty=False, position="2:5")
        den.see("?cat")
        den.send(CTRL_C)
        den.status("NORMAL", dirty=False, position="2:14")
        den.send(b"n")  # The backward draft did not replace the forward search.
        den.status("NORMAL", dirty=False, position="4:1")
        den.send(b"#")  # Whole word, not catapult or uppercase CAT.
        den.status("NORMAL", dirty=False, position="2:1")
        den.see("1/2")
        den.send(b"n")
        den.status("NORMAL", dirty=False, position="4:1")
        den.send(b"*")
        den.status("NORMAL", dirty=False, position="2:1")
        den.send(b"N")
        den.status("NORMAL", dirty=False, position="4:1")
        den.send(b"2?cat\r")
        den.status("NORMAL", dirty=False, position="2:5")
        den.send(b"n")  # Accepted '?' repeats backward, now unlike the canceled draft.
        den.status("NORMAL", dirty=False, position="2:1")
        den.send(b"/CAT\r")  # Uppercase in Exact makes the pattern case-sensitive.
        den.status("NORMAL", dirty=False, position="2:14")
        den.see("1/1")
        den.send(b":e other.txt\r")
        den.status("NORMAL", dirty=False, position="1:1", buffer=second.name)
        den.send(b"n")
        den.status("NORMAL", dirty=False, position="2:5")
        den.see("1/1 CAT")
        den.send(b"\x1e")  # Legacy Ctrl-6 switches to the alternate.
        den.status("NORMAL", dirty=False, position="2:14", buffer=first.name)
        den.send(b":noh\ro")
        den.status("INSERT", dirty=True)
        den.send(b"/?*#nN" + ESC)
        den.see("/?*#nN")
        den.status("NORMAL", dirty=True, position="3:6")
        den.send(b"u:qa\r")  # One undo removes the Insert group, not search jumps.
        den.finish()
    assert first.read_bytes() == original


def modes_and_viewport(binary, root):
    path = root / "preview.txt"
    path.write_text("first Foo\n" + "unused\n" * 20 + "foo x\nf_o_o\nlast Foo\n")
    with pty.Pty(binary, root, path.name, columns=100, rows=7) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"Gk")
        den.status("NORMAL", dirty=False, position="24:1")
        original = list(den.screen.display[:-1])
        den.send(b"/first")
        den.status("SEARCH · INSERT", dirty=False, position="1:1")
        den.send(ESC)
        den.status("SEARCH · NORMAL", dirty=False, position="1:1")
        den.see("/first")
        den.send(ESC)
        den.status("NORMAL", dirty=False, position="24:1")
        assert den.screen.display[:-1] == original
        den.send(b"/foo" + CTRL_Y)
        den.status("SEARCH · INSERT", dirty=False, position="22:1")
        den.see("Exact")
        den.see("1/1")
        den.send(CTRL_T)
        den.see("Fuzzy")
        den.see("1/4")
        den.send(CTRL_T)
        den.see("Regex")
        den.see("1/1")
        den.send(b"\x7f\x7f\x7f[")
        den.see("Invalid pattern")
        den.send(b"\r")
        den.status("SEARCH · INSERT", dirty=False, position="24:1")
        den.see("/[")
        den.send(CTRL_T)
        den.see("/foo")  # The edited Regex draft did not replace the Exact draft.
        den.status("SEARCH · INSERT", dirty=False, position="22:1")
        den.send(paste(b"\x1b]52;c;DANGEROUS\x07\n:q!"))
        den.see("printable and on one line")
        assert b"\x1b]52;c;DANGEROUS" not in den.output
        den.send(b"\r")  # Refusal owns Enter until explicitly cleared.
        den.status("SEARCH · INSERT", dirty=False, position="22:1")
        den.send(ESC)
        den.status("SEARCH · NORMAL", dirty=False, position="22:1")
        den.see("/foo")
        den.send(b"\r")
        den.wait(lambda: not any("/foo" in row for row in den.screen.display), "accepted intact search")
        den.status("NORMAL", dirty=False, position="22:1")
        den.send(b"gg/\r")  # Empty draft uses the last matcher and case toggle.
        den.status("NORMAL", dirty=False, position="22:1")
        den.send(b"gg/" + CTRL_T * 2 + paste(b"(F|f)oo$") + b"\r")
        den.status("NORMAL", dirty=False, position="1:7")
        den.see("1/2")
        den.send(b"n")
        den.status("NORMAL", dirty=False, position="24:6")
        den.see("2/2")
        den.send(b"/" + CTRL_T + b"foo\r")
        den.see("1/4")
        den.send(b"n")
        den.see("2/4")
        den.send(b":noh\r:q\r")
        den.finish()


def substitute(binary, root):
    path = root / "replace.txt"
    original = b"foo foo\r\nfoo bar foo\r\nfoo foo\r\nend\r\n"
    path.write_bytes(original)
    with pty.Pty(binary, root, path.name, columns=100) as den:
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"j$:s/foo/pear/")
        den.status("COMMAND · INSERT", dirty=False, position="2:11")
        assert "pear bar" not in "\n".join(den.screen.display)
        den.send(b"\r")
        den.see("Replaced 1")
        den.see("pear bar foo")
        den.status("NORMAL", dirty=True, position="2:1")
        den.send(b"u")
        den.status("NORMAL", dirty=False, position="2:11")
        den.send(b":%s/foo/pear/gc\ra")  # Review choices in the submission burst are ignored.
        den.see("1/6 y/n/a, q cancel")
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"y")
        den.see("2/6 y/n/a, q cancel")
        den.send(paste(b"a") + b"\x13n")  # Paste, Ctrl-s cannot choose or save during review.
        den.see("3/6 y/n/a, q cancel")
        den.status("NORMAL", dirty=False, position="2:1")
        assert path.read_bytes() == original
        den.send(b"qdd")  # The tail after cancel must not delete a line.
        den.see("Substitute canceled")
        den.status("NORMAL", dirty=False, position="2:11")
        den.send(b":%s/foo/pear/gc\r")
        den.see("1/6 y/n/a, q cancel")
        den.send(b"yna")
        den.see("Replaced 5")
        den.see("pear foo")
        den.see("pear bar pear")
        den.status("NORMAL", dirty=True, position="1:1")
        assert path.read_bytes() == original
        den.send(b":w confirmed.txt\r")
        den.see("Copy written")
        assert (root / "confirmed.txt").read_bytes() == b"pear foo\r\npear bar pear\r\npear pear\r\nend\r\n"
        den.send(b"u")
        den.status("NORMAL", dirty=False, position="2:11")
        den.send(b"\x12")
        den.status("NORMAL", dirty=True, position="1:1")
        den.send(b"u/foo\r:%s//x/g\r")  # Reuse accepted Exact search including case rules.
        den.see("Replaced 6")
        den.see("x bar x")
        den.send(b"u:%s/x/y/z\r")
        den.see("Unsupported substitute flag")
        den.status("COMMAND · INSERT", dirty=False)
        den.send(CTRL_C + b":q\r")
        den.finish()
    assert path.read_bytes() == original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-search-pty-") as temp:
        for case in (navigation, modes_and_viewport, substitute):
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood Den search and substitute PTY checks passed")


if __name__ == "__main__":
    main()
