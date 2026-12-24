#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project scripts/history-pty.py .blood/marrow

Uses a real POSIX PTY and a disposable XDG state root. Pyte checks rendered text.
"""

import argparse
import importlib.util
import os
from pathlib import Path
import tempfile


spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)


CTRL_S = b"\x13"
REDO = b"\x12"
ESC = b"\x1b"


def persistent_history(binary, root):
    note = root / "history.txt"
    note.write_bytes(b"base\r\n")
    with pty.Pty(binary, root, note.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"rXurYiZ")  # Abandon Xase, then save an unfinished Insert on Yase.
        marrow.status("INSERT", dirty=True)
        marrow.see("ZYase")
        marrow.send(CTRL_S)
        marrow.status("INSERT", dirty=False)
        assert note.read_bytes() == b"ZYase\r\n"
        marrow.send(b"!" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.see("Z!Yase")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.see("ZYase")
        marrow.send(b":qa\r")
        marrow.finish()

    with pty.Pty(binary, root, note.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        marrow.see("1 Yase")
        marrow.send(b"u")
        marrow.see("1 base")
        marrow.send(REDO * 2)
        marrow.status("NORMAL", dirty=False)
        marrow.see("ZYase")
        marrow.send(b":e\ru:qa\r")  # Explicit reload must reset undo even at identical bytes.
        marrow.finish()

    note.write_bytes(b"outside\r\n")
    with pty.Pty(binary, root, note.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"u:qa\r")  # A mismatched sidecar is a miss, not an undo source.
        marrow.finish()
    assert note.read_bytes() == b"outside\r\n"


def multichunk_save_conflict(binary, root):
    note = root / "multichunk.txt"
    # Span more than two comparison windows with an unterminated final line.
    original = b"base\r\n" + b"0123456789abcdef\r\n" * 32_000 + b"tail"
    saved = b"X" + original
    outside = saved + b" external append"
    note.write_bytes(original)
    state = Path(os.environ["XDG_STATE_HOME"]) / "marrow" / "undo-blood-v1"
    columns = max(120, len(str(note)) + 40)
    with pty.Pty(binary, root, note.name, columns=columns) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"iX" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False)
        assert note.read_bytes() == saved
        (sidecar,) = state.iterdir()
        history = sidecar.read_bytes()

        marrow.send(b"A+")
        marrow.status("INSERT", dirty=True)
        marrow.see("Xbase+")
        note.write_bytes(outside)
        marrow.send(CTRL_S)
        marrow.see("Disk changed; save refused")
        marrow.status("INSERT", dirty=True)
        assert note.read_bytes() == outside
        assert list(state.iterdir()) == [sidecar] and sidecar.read_bytes() == history
        assert list(root.glob(".*.blood-tmp-*")) == []

        marrow.send(b"!" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.see("Xbase+!")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.see("1 Xbase")
        note.write_bytes(saved)
        marrow.send(b":qa\r")
        marrow.finish()

    with pty.Pty(binary, root, note.name, columns=columns) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        marrow.see("1 base")
        assert note.read_bytes() == saved
        marrow.send(REDO)
        marrow.status("NORMAL", dirty=False)
        marrow.see("1 Xbase")
        marrow.send(b":qa\r")
        marrow.finish()

    # Keep the saved digest intact but corrupt the root revision's parent.
    sidecar.write_bytes(history[:48] + b"\x01" + history[49:])
    with pty.Pty(binary, root, note.name, columns=columns) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.see(f"Undo history ignored for {note}")
        marrow.send(b"u:qa\r")
        marrow.finish()
    assert note.read_bytes() == saved


def warning_after_save(binary, root):
    note = root / "warning.txt"
    note.write_text("base")
    other = root / "other.txt"
    other.write_text("other")
    state = Path(os.environ["XDG_STATE_HOME"])
    state.mkdir(parents=True, exist_ok=True)
    (state / "marrow").symlink_to(root, target_is_directory=True)
    # The isolation directories can lengthen the absolute path in the toast.
    columns = max(150, len(str(note)) + 40)
    with pty.Pty(binary, root, note.name, columns=columns) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.see(f"Undo history ignored for {note}")
        marrow.send(b":e other.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=other.name)
        marrow.see(f"Undo history ignored for {other}")

        marrow.send(b"i+")
        marrow.status("INSERT", dirty=True)
        marrow.send(CTRL_S)
        marrow.status("INSERT", dirty=False)
        marrow.see(f"Undo history not written for {other}")
        assert other.read_text() == "+other"
        marrow.send(b"!" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.see("1 +other")

        # A save and a substitute review can arrive in one input turn.
        marrow.send(b"0x:w\r:%s/other/new/gc\r")
        marrow.see("1/1 y/n/a, q cancel")
        assert other.read_text() == "other"
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=False, buffer=other.name)
        marrow.see(f"Undo history not written for {other}")
        marrow.see("1 other")
        assert other.read_text() == "other"

        marrow.send(b"i+" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False)
        marrow.see(f"Undo history not written for {other}")
        assert other.read_text() == "+other"

        marrow.send(b"A!" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=other.name)
        marrow.send(b":e warning.txt\ri?" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=note.name)
        marrow.send(b":wa\r")
        marrow.status("NORMAL", dirty=False)
        marrow.see("Undo history not written")
        assert note.read_text() == "?base"
        assert other.read_text() == "+other!"
        marrow.send(b":qa\r")
        marrow.finish()
    assert not (root / "undo-blood-v1").exists()


def shared_bank(binary, root):
    first = root / "a.txt"
    first.write_text("red")
    second = root / "b.txt"
    second.write_text("ZZ")
    with pty.Pty(binary, root, first.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=first.name)
        marrow.send(b'"ayiwqaxq0@a')
        marrow.status("NORMAL", dirty=True)
        marrow.see("1 d")
        marrow.send(b":e b.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=second.name)
        marrow.send(b'."aP0@@')  # Dot is local; yank and last-played macro cross buffers.
        marrow.status("NORMAL", dirty=True, buffer=second.name)
        marrow.see("1 edZZ")
        marrow.send(b":e!\r")
        marrow.status("NORMAL", dirty=False, buffer=second.name)
        marrow.send(b'u."aP0@a')  # Forced reload resets dot/undo, not the bank.
        marrow.status("NORMAL", dirty=True, buffer=second.name)
        marrow.see("1 edZZ")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert first.read_text() == "red" and second.read_text() == "ZZ"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-blood-history-pty-") as temp:
        for case in (persistent_history, multichunk_save_conflict, shared_bank, warning_after_save):
            with pty.isolated_case(Path(temp), case.__name__) as root:
                case(binary, root)
    print("Blood history PTY: passed")


if __name__ == "__main__":
    main()
