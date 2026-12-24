#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Run: uv run --no-project blood/navigation-pty.py blood/.blood/den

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


spec = importlib.util.spec_from_file_location("den_windows", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b[27u"
BACK = b"\x0f"
FORWARD = b"\x1b[105;5u"
TAB = b"\x1b[9u"
CANCEL = b"\x03"


def status(den, file, position, dirty=False):
    den.status("NORMAL", dirty=dirty, position=position, buffer=file)


def quit_clean(den):
    den.send(b":qa\r")
    den.finish()


def trail_in_each_split(binary, root):
    name = "trail.txt"
    (root / name).write_text("".join(
        f"{'match' if n in (9, 14) else 'plain'} {n:02d}\n" for n in range(1, 26)
    ))
    with windows.Pty(binary, root, name, columns=150, rows=15) as den:
        status(den, name, "1:1")
        den.send(b"4G8G:vsplit\r17G2" + BACK)
        windows.caret(den, position="4:1", side="right", buffer=name)
        den.send(FORWARD)
        windows.caret(den, position="8:1", side="right")
        den.send(b"\x17h")
        windows.caret(den, position="8:1", side="left")
        den.send(BACK)
        windows.caret(den, position="4:1", side="left")

        # Neither physical Tab nor Ctrl-O while an operator owns the key
        # can travel. Cancel the operator explicitly before the next action.
        den.send(TAB + b"\t" + b"d" + BACK)
        den.wait(lambda: " d " in den.screen.display[-1], "pending delete")
        status(den, name, "4:1")
        den.send(ESC)
        den.wait(lambda: " d " not in den.screen.display[-1], "delete canceled")
        den.send(b"/match")
        den.see("/match")
        den.send(CANCEL)
        status(den, name, "4:1")
        den.send(b"/match\r")
        status(den, name, "9:1")
        den.send(b"n")
        status(den, name, "14:1")
        den.send(b"jjjl:nearback\r")
        status(den, name, "17:1")
        den.send(b":nearback\r")
        status(den, name, "14:1")
        den.send(BACK)
        status(den, name, "9:1")
        den.send(b":jumps\r")
        den.see("Jumplist")
        den.see("4:1")
        den.send(b"jq")
        den.wait(lambda: not any("Jumplist" in row for row in den.screen.display), "jumplist closed")
        status(den, name, "9:1")

        den.send(b"\x17l")
        windows.caret(den, position="8:1", side="right")
        den.send(FORWARD)
        status(den, name, "17:1")
        den.send(b":5\r")
        status(den, name, "5:1")
        den.send(BACK)
        status(den, name, "17:1")
        quit_clean(den)


def marks_and_edits(binary, root):
    (root / ".git").mkdir()
    (root / "sub").mkdir()
    (root / "other" / ".git").mkdir(parents=True)
    (root / "sub" / "peer.txt").write_text("peer\n")
    (root / "other" / "unrelated.txt").write_text("unrelated\n")
    marked = root / "marked.txt"
    marked.write_text("one\n  é👋target\nlast")
    with windows.Pty(binary, root, marked.name, columns=150, rows=15) as den:
        status(den, marked.name, "1:1")
        den.send(b"jmz4lmt")
        den.see("Mark t set")
        den.wait(lambda: den.screen.display[1].startswith("2t  é"), "newest mark in the separator cell")
        den.send(b"G$:e sub/peer.txt\r")
        status(den, "peer.txt", "1:1")
        den.send(b"`t")
        status(den, marked.name, "2:6")
        den.send(b'`"')
        status(den, marked.name, "3:4")
        den.send(b"``")
        status(den, marked.name, "2:6")

        den.send(b"ggONEW" + ESC + b"`t")
        status(den, marked.name, "3:6", dirty=True)
        den.wait(lambda: den.screen.display[3].startswith("3t  é"), "gutter follows insertion of a line")
        den.send(b"u`t")
        status(den, marked.name, "2:6")
        den.send(b"I+" + ESC + b"`t")
        status(den, marked.name, "2:7", dirty=True)
        den.send(b":w\rG$")
        status(den, marked.name, "3:4")
        quit_clean(den)

    with windows.Pty(binary, root, "other/unrelated.txt", columns=150) as den:
        status(den, "unrelated.txt", "1:1")
        den.send(b"`t")
        den.see("Mark is not set")
        status(den, "unrelated.txt", "1:1")
        den.send(b"`0")
        status(den, marked.name, "3:4")
        quit_clean(den)

    with windows.Pty(binary, root, "sub/peer.txt", columns=150) as den:
        status(den, "peer.txt", "1:1")
        # A saved cross-file navigation owns the input burst, not the
        # newly opened file. In particular the x must not delete its text.
        den.send(b"`tx")
        status(den, marked.name, "2:7")
        den.send(BACK)
        status(den, "peer.txt", "1:1")
        den.send(FORWARD)
        status(den, marked.name, "2:7")
        quit_clean(den)
    assert marked.read_text() == "one\n  +é👋target\nlast"


def restore_and_missing(binary, root):
    a = root / "alpha.txt"
    b = root / "beta.txt"
    for path in (a, b):
        path.write_text("abcdef\n" * 10)
    elsewhere = root / "elsewhere"
    elsewhere.mkdir()
    with windows.Pty(binary, root, a.name, columns=150) as den:
        status(den, a.name, "1:1")
        den.send(b"4Gll:e beta.txt\rjjjjjlll")
        status(den, b.name, "6:4")
        quit_clean(den)

    with windows.Pty(binary, elsewhere, "--last-file", columns=150) as den:
        status(den, b.name, "6:4")
        den.send(b":vsplit ../alpha.txt\r")
        status(den, a.name, "4:3")
        den.send(b"\x17h")
        status(den, b.name, "6:4")
        quit_clean(den)

    b.unlink()
    with windows.Pty(binary, elsewhere, "--last-file", columns=150) as den:
        status(den, a.name, "4:3")
        den.send(b"`0")
        den.see("Cannot visit mark")
        status(den, a.name, "4:3")
        den.send(BACK)
        den.see("Cannot visit jump")
        status(den, a.name, "4:3")
        # The stale target is pruned, not retried on the next key.
        den.send(BACK)
        status(den, a.name, "1:1")
        quit_clean(den)
    assert not b.exists()
    with windows.Pty(binary, root, a.name, columns=150) as den:
        status(den, a.name, "1:1")
        quit_clean(den)
    a.unlink()
    with windows.Pty(binary, elsewhere, "--last-file", columns=150) as den:
        status(den, "[No Name]", "1:1")
        quit_clean(den)
    assert not a.exists()

    nav_dir = Path(os.environ["XDG_STATE_HOME"]) / "den" / "navigation-blood-v1"
    assert (nav_dir / "state.bin").read_bytes().startswith(b"DENNAV01")
    assert nav_dir.stat().st_mode & 0o077 == 0
    assert (nav_dir / "state.bin").stat().st_mode & 0o077 == 0
    assert not (nav_dir.parent / "jumps").exists()
    assert not (nav_dir.parent / "cursor").exists()


def launch_options(binary, root):
    (root / "--replay").write_text("Literal filename")
    (root / "--preset").write_text('{"current_line_number":"#112233"}')
    with windows.Pty(binary, root, "--theme", "--preset", "--", "--replay", columns=150) as den:
        den.see("Literal filename")
        status(den, "--replay", "1:1")
        assert den.screen.buffer[0][0].fg == "112233"
        quit_clean(den)
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "den"
    config.mkdir(parents=True)
    (config / "theme.json").write_text('{"current_line_number":"#445566"}')
    with windows.Pty(binary, root, "--", "--replay", columns=150) as den:
        den.see("Literal filename")
        assert den.screen.buffer[0][0].fg == "445566"
        quit_clean(den)

    invalid = root / "bad.json"
    invalid.write_text('{"background":"not-a-color"}')
    with windows.Pty(binary, root, "--theme", invalid, "--", "--replay", columns=150) as den:
        assert den.child.wait(timeout=5) == 1
        den.read(0.1)
        assert b"theme " in den.output and b"bad.json" in den.output, den.output
        assert b"\x1b[?1049h" not in den.output, den.output
        if os.uname().sysname != "Darwin":
            assert termios.tcgetattr(den.slave) == den.original

    replay = subprocess.run([binary, "--replay", "--"], cwd=root, input=b"unchanged",
                            capture_output=True, check=True)
    assert replay.stdout == b"unchanged" and not replay.stderr
    conflict = subprocess.run([binary, "--last-file", "--", "--replay"], cwd=root,
                              input=b"", capture_output=True)
    assert conflict.returncode == 1 and b"usage:" in conflict.stderr


def malformed_state(binary, root):
    document = root / "notes.txt"
    document.write_text("readable")
    nav_dir = Path(os.environ["XDG_STATE_HOME"]) / "den" / "navigation-blood-v1"
    nav_dir.mkdir(parents=True, mode=0o700)
    state = nav_dir / "state.bin"
    state.write_bytes(b"not a Den snapshot")
    state.chmod(0o600)
    with windows.Pty(binary, root, document.name, columns=150) as den:
        status(den, document.name, "1:1")
        den.see("Navigation history ignored")
        quit_clean(den)
        assert b"navigation history not written" in den.output
    assert state.read_bytes() == b"not a Den snapshot"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="den-navigation-") as temp:
        for case in (trail_in_each_split, marks_and_edits, restore_and_missing, launch_options, malformed_state):
            root = Path(temp) / case.__name__
            root.mkdir()
            env = {f"XDG_{key}_HOME": str(root / key.lower()) for key in ("CONFIG", "STATE", "CACHE", "DATA")}
            env["HOME"] = str(root / "home")
            Path(env["HOME"]).mkdir()
            with patch.dict(os.environ, env):
                case(binary, root)
    print("Blood Den navigation and startup PTY checks passed")


if __name__ == "__main__":
    main()
