#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""A refused Insert or Change must not dispatch its intended body as commands."""

import argparse
import os
from pathlib import Path
import runpy
import tempfile
from unittest.mock import patch


HARNESS = runpy.run_path(str(Path(__file__).with_name("interactive-pty.py")))
ESC = b"\x1b[27u"  # CSI-u Escape stays distinct from Alt-k in the same burst.
CTRL_C = b"\x03"
CTRL_S = b"\x13"
# Save (legacy and CSI-u), bottom shell, split, alternate buffer, buffer picker,
# force quit, ordinary delete, then bracketed paste with an embedded Ctrl-C.
BODY = (CTRL_S + b"\x1b[115;5u\x1f\x17v\x1b[54;5us :q!\rdd"
        b"\x1b[200~PASTED\x03:q!\r\x1b[201~")


def refused_body(binary, root, filename, line, refuse, mode):
    source = root / filename
    original = b"prior\r\n" + line
    source.write_bytes(original)
    (root / "alternate.txt").write_bytes(b"alternate\n")
    with HARNESS["Pty"](binary, root, filename, columns=112, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=filename)
        marrow.send(b":e alternate.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="alternate.txt")
        marrow.send(f":e {filename}\r".encode())
        marrow.status("NORMAL", dirty=False, buffer=filename)
        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=filename, position="1:6")
        for cancel in (ESC, CTRL_C):
            marrow.send(b"j0" + refuse)
            marrow.status(mode, dirty=True, buffer=filename, position="2:1")
            if mode == "NORMAL":
                marrow.see("Clipboard copy exceeds 64 KiB")
            # k0 can move the caret only after the cancel leaves the refused
            # body. Its frame is a barrier for checking disk without a sleep.
            marrow.send(BODY + cancel + b"k0")
            marrow.cursor_on("p")
            assert source.read_bytes() == original, "refused body saved previously dirty text"
            marrow.status("NORMAL", dirty=True, buffer=filename, position="1:1")
            assert sum("prior!" in row for row in marrow.screen.display) == 1, marrow.screen.display
            assert b"Open Buffers" not in marrow.output and b"bottom shell" not in marrow.output
        marrow.send(b"A?" + CTRL_S)
        marrow.status("INSERT", dirty=False, buffer=filename, position="1:8")
        assert source.read_bytes() == b"prior!?\r\n" + line
        marrow.send(ESC + b":q\r")
        marrow.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    cases = (
        ("structural-change", "broken.jsx", b"function broken() { return <div>;", b"cif", "INSERT"),
        ("plain-comment-insert", "plain.txt", b"no comment syntax", b"gco", "INSERT"),
        ("oversized-clipboard-change", "large.txt", b"x" * (64 * 1024 + 1), b'"+c$', "NORMAL"),
    )
    with tempfile.TemporaryDirectory(prefix="marrow-refused-change-pty-") as temp:
        with patch.dict(os.environ, {"PATH": os.defpath, "LANG": "C.UTF-8"}, clear=True):
            for name, *case in cases:
                with HARNESS["isolated_case"](Path(temp), name) as root:
                    refused_body(args.binary, root, *case)
                print(f"PASS {name}")


if __name__ == "__main__":
    main()
