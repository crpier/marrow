#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project scripts/navigation-pty.py .blood/marrow

Uses a real POSIX PTY, a fresh home and XDG directories per case, and the
existing screen assertions and cooked-mode cleanup checks.
"""

import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import termios
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("marrow_windows", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b[27u"
BACK = b"\x0f"
FORWARD = b"\x1b[105;5u"
TAB = b"\x1b[9u"
CANCEL = b"\x03"


def status(marrow, file, position, dirty=False):
    marrow.status("NORMAL", dirty=dirty, position=position, buffer=file)


def quit_clean(marrow):
    marrow.send(b":qa\r")
    marrow.finish()


def trail_in_each_split(binary, root):
    name = "trail.txt"
    (root / name).write_text("".join(
        f"{'match' if n in (9, 14) else 'plain'} {n:02d}\n" for n in range(1, 26)
    ))
    with windows.Pty(binary, root, name, columns=150, rows=15) as marrow:
        status(marrow, name, "1:1")
        marrow.send(b"4G8G:vsplit\r17G2" + BACK)
        windows.caret(marrow, position="4:1", side="right", buffer=name)
        marrow.send(FORWARD)
        windows.caret(marrow, position="8:1", side="right")
        marrow.send(b"\x17h")
        windows.caret(marrow, position="8:1", side="left")
        marrow.send(BACK)
        windows.caret(marrow, position="4:1", side="left")

        # Neither physical Tab nor Ctrl-O while an operator owns the key
        # can travel. Cancel the operator explicitly before the next action.
        marrow.send(TAB + b"\t" + b"d" + BACK)
        marrow.wait(lambda: " d " in marrow.screen.display[-1], "pending delete")
        status(marrow, name, "4:1")
        marrow.send(ESC)
        marrow.wait(lambda: " d " not in marrow.screen.display[-1], "delete canceled")
        marrow.send(b"/match")
        marrow.see("/match")
        marrow.send(CANCEL)
        status(marrow, name, "4:1")
        marrow.send(b"/match\r")
        status(marrow, name, "9:1")
        marrow.send(b"n")
        status(marrow, name, "14:1")
        marrow.send(b"jjjl:nearback\r")
        status(marrow, name, "17:1")
        marrow.send(b":nearback\r")
        status(marrow, name, "14:1")
        marrow.send(BACK)
        status(marrow, name, "9:1")
        marrow.send(b":jumps\r")
        marrow.see("Jumplist")
        marrow.see("4:1")
        marrow.send(b"jq")
        marrow.wait(lambda: not any("Jumplist" in row for row in marrow.screen.display), "jumplist closed")
        status(marrow, name, "9:1")

        marrow.send(b"\x17l")
        windows.caret(marrow, position="8:1", side="right")
        marrow.send(FORWARD)
        status(marrow, name, "17:1")
        marrow.send(b":5\r")
        status(marrow, name, "5:1")
        marrow.send(BACK)
        status(marrow, name, "17:1")
        quit_clean(marrow)


def marks_and_edits(binary, root):
    (root / ".git").mkdir()
    (root / "sub").mkdir()
    (root / "other" / ".git").mkdir(parents=True)
    (root / "sub" / "peer.txt").write_text("peer\n")
    (root / "other" / "unrelated.txt").write_text("unrelated\n")
    marked = root / "marked.txt"
    marked.write_text("one\n  é👋target\nlast")
    with windows.Pty(binary, root, marked.name, columns=150, rows=15) as marrow:
        status(marrow, marked.name, "1:1")
        marrow.send(b"jmz4lmt")
        marrow.see("Mark t set")
        marrow.wait(lambda: marrow.screen.display[1].startswith("2t  é"), "newest mark in the separator cell")
        marrow.send(b"G$:e sub/peer.txt\r")
        status(marrow, "peer.txt", "1:1")
        marrow.send(b"`t")
        status(marrow, marked.name, "2:6")
        marrow.send(b'`"')
        status(marrow, marked.name, "3:4")
        marrow.send(b"``")
        status(marrow, marked.name, "2:6")

        marrow.send(b"ggONEW" + ESC + b"`t")
        status(marrow, marked.name, "3:6", dirty=True)
        marrow.wait(lambda: marrow.screen.display[3].startswith("3t  é"), "gutter follows insertion of a line")
        marrow.send(b"u`t")
        status(marrow, marked.name, "2:6")
        marrow.send(b"I+" + ESC + b"`t")
        status(marrow, marked.name, "2:7", dirty=True)
        marrow.send(b":w\rG$")
        status(marrow, marked.name, "3:4")
        quit_clean(marrow)

    with windows.Pty(binary, root, "other/unrelated.txt", columns=150) as marrow:
        status(marrow, "unrelated.txt", "1:1")
        marrow.send(b"`t")
        marrow.see("Mark is not set")
        status(marrow, "unrelated.txt", "1:1")
        marrow.send(b"`0")
        status(marrow, marked.name, "3:4")
        quit_clean(marrow)

    with windows.Pty(binary, root, "sub/peer.txt", columns=150) as marrow:
        status(marrow, "peer.txt", "1:1")
        # A saved cross-file navigation owns the input burst, not the
        # newly opened file. In particular the x must not delete its text.
        marrow.send(b"`tx")
        status(marrow, marked.name, "2:7")
        marrow.send(BACK)
        status(marrow, "peer.txt", "1:1")
        marrow.send(FORWARD)
        status(marrow, marked.name, "2:7")
        quit_clean(marrow)
    assert marked.read_text() == "one\n  +é👋target\nlast"


def yank_operation_marks(binary, root):
    name = "yank-marks.txt"
    original = "zero\r\n  e\u0301👩‍💻\r\nabc\r\n\r\nlast".encode()
    path = root / name
    path.write_bytes(original)
    with windows.Pty(binary, root, name, columns=150, rows=15) as marrow:
        status(marrow, name, "1:1")
        marrow.send(b"lrx3G0vl" + ESC + b"2G2lY")
        status(marrow, name, "2:3", dirty=True)
        marrow.send(b"`]")  # End at the start of the joined emoji, not on CRLF.
        status(marrow, name, "2:4", dirty=True)
        marrow.send(b"`[")
        status(marrow, name, "2:1", dirty=True)
        marrow.send(BACK)
        status(marrow, name, "2:4", dirty=True)
        for key, landing in [(b".", "1:2"), (b"<", "3:1"), (b">", "3:2")]:
            marrow.send(b"`" + key)
            status(marrow, name, landing, dirty=True)

        marrow.send(b'3G$"ay00yf!')  # Backward yank; failed find leaves it set.
        marrow.send(b"`]")
        status(marrow, name, "3:2", dirty=True)
        for keys, landing in [(b"3G0yH`[", "1:1"), (b"5G0yM`[", "3:1"),
                              (b"2G0y2L`]", "4:1")]:
            marrow.send(keys)
            status(marrow, name, landing, dirty=True)

        since = len(marrow.output)
        marrow.send(b'5G0"+y$')
        marrow.wait(lambda: b"\x1b]5522;type=wdata\x1b\\" in marrow.output[since:],
                    "clipboard write on the PTY (not terminal acceptance)")
        marrow.send(b"`]")
        status(marrow, name, "5:4", dirty=True)
        marrow.send(b">p")  # The edit's row, not the yank's, is shifted.
        marrow.see("  zxro")
        status(marrow, name, "1:1", dirty=True)
        marrow.send(b"uu")
        status(marrow, name, "1:2")
        marrow.send(b"\x1b[114;5u")
        status(marrow, name, "1:2", dirty=True)
        marrow.send(b"u")
        status(marrow, name, "1:2")
        quit_clean(marrow)
    assert path.read_bytes() == original


def restore_and_missing(binary, root):
    a = root / "alpha.txt"
    b = root / "beta.txt"
    for path in (a, b):
        path.write_text("abcdef\n" * 10)
    elsewhere = root / "elsewhere"
    elsewhere.mkdir()
    with windows.Pty(binary, root, a.name, columns=150) as marrow:
        status(marrow, a.name, "1:1")
        marrow.send(b"4Gll:e beta.txt\rjjjjjlll")
        status(marrow, b.name, "6:4")
        quit_clean(marrow)

    with windows.Pty(binary, elsewhere, "--last-file", columns=150) as marrow:
        status(marrow, b.name, "6:4")
        marrow.send(b":vsplit ../alpha.txt\r")
        status(marrow, a.name, "4:3")
        marrow.send(b"\x17h")
        status(marrow, b.name, "6:4")
        quit_clean(marrow)

    b.unlink()
    with windows.Pty(binary, elsewhere, "--last-file", columns=150) as marrow:
        status(marrow, a.name, "4:3")
        marrow.send(b"`0")
        marrow.see("Cannot visit mark")
        status(marrow, a.name, "4:3")
        marrow.send(BACK)
        marrow.see("Cannot visit jump")
        status(marrow, a.name, "4:3")
        # The stale target is pruned, not retried on the next key.
        marrow.send(BACK)
        status(marrow, a.name, "1:1")
        quit_clean(marrow)
    assert not b.exists()
    with windows.Pty(binary, root, a.name, columns=150) as marrow:
        status(marrow, a.name, "1:1")
        quit_clean(marrow)
    a.unlink()
    with windows.Pty(binary, elsewhere, "--last-file", columns=150) as marrow:
        status(marrow, "[No Name]", "1:1")
        quit_clean(marrow)
    assert not a.exists()

    nav_dir = Path(os.environ["XDG_STATE_HOME"]) / "marrow" / "navigation-blood-v1"
    assert (nav_dir / "state.bin").read_bytes().startswith(b"DENNAV01")
    assert nav_dir.stat().st_mode & 0o077 == 0
    assert (nav_dir / "state.bin").stat().st_mode & 0o077 == 0
    assert not (nav_dir.parent / "jumps").exists()
    assert not (nav_dir.parent / "cursor").exists()


def launch_options(binary, root):
    (root / "--replay").write_text("Literal filename")
    (root / "--preset").write_text('{"current_line_number":"#112233"}')
    with windows.Pty(binary, root, "--theme", "--preset", "--", "--replay", columns=150) as marrow:
        marrow.see("Literal filename")
        status(marrow, "--replay", "1:1")
        assert marrow.screen.buffer[0][0].fg == "112233"
        quit_clean(marrow)
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "marrow"
    config.mkdir(parents=True)
    (config / "theme.json").write_text('{"current_line_number":"#445566"}')
    with windows.Pty(binary, root, "--", "--replay", columns=150) as marrow:
        marrow.see("Literal filename")
        assert marrow.screen.buffer[0][0].fg == "445566"
        quit_clean(marrow)

    invalid = root / "bad.json"
    invalid.write_text('{"background":"not-a-color"}')
    with windows.Pty(binary, root, "--theme", invalid, "--", "--replay", columns=150) as marrow:
        assert marrow.child.wait(timeout=5) == 1
        marrow.read(0.1)
        assert b"theme " in marrow.output and b"bad.json" in marrow.output, marrow.output
        assert b"\x1b[?1049h" not in marrow.output, marrow.output
        if os.uname().sysname != "Darwin":
            assert termios.tcgetattr(marrow.slave) == marrow.original

    replay = subprocess.run([binary, "--replay", "--"], cwd=root, input=b"unchanged",
                            capture_output=True, check=True)
    assert replay.stdout == b"unchanged" and not replay.stderr
    conflict = subprocess.run([binary, "--last-file", "--", "--replay"], cwd=root,
                              input=b"", capture_output=True)
    assert conflict.returncode == 1 and b"usage:" in conflict.stderr


def malformed_state(binary, root):
    document = root / "notes.txt"
    document.write_text("readable")
    nav_dir = Path(os.environ["XDG_STATE_HOME"]) / "marrow" / "navigation-blood-v1"
    nav_dir.mkdir(parents=True, mode=0o700)
    state = nav_dir / "state.bin"
    state.write_bytes(b"not a Marrow snapshot")
    state.chmod(0o600)
    with windows.Pty(binary, root, document.name, columns=150) as marrow:
        status(marrow, document.name, "1:1")
        marrow.see("Navigation history ignored")
        quit_clean(marrow)
        assert b"navigation history not written" in marrow.output
    assert state.read_bytes() == b"not a Marrow snapshot"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-navigation-") as temp:
        for case in (trail_in_each_split, marks_and_edits, yank_operation_marks,
                     restore_and_missing, launch_options, malformed_state):
            root = Path(temp) / case.__name__
            root.mkdir()
            env = {f"XDG_{key}_HOME": str(root / key.lower()) for key in ("CONFIG", "STATE", "CACHE", "DATA")}
            env["HOME"] = str(root / "home")
            Path(env["HOME"]).mkdir()
            with patch.dict(os.environ, env):
                case(binary, root)
    print("Blood Marrow navigation and startup PTY checks passed")


if __name__ == "__main__":
    main()
