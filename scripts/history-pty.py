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

from pty_screen import screen_and_stream


spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)


class Pty(pty.Pty):
    def __init__(self, binary, cwd, *args, columns=58, rows=8):
        super().__init__(binary, cwd, *args, columns=columns, rows=rows)
        self.screen, self.stream = screen_and_stream(columns, rows)


CTRL_S = b"\x13"
REDO = b"\x12"
ESC = b"\x1b"
KEY_ESC = b"\x1b[27u"  # Unambiguous when concatenated with another key.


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
        marrow.absent_for("Tip:", seconds=0.15)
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


def selected(marrow, label):
    def highlighted():
        for y, row in enumerate(marrow.screen.display):
            x = row.find(label)
            if x >= 0:
                cell = marrow.screen.buffer[y][x]
                return cell.bold and cell.bg == "494d64"
        return False

    marrow.wait(highlighted, f"selected revision row {label!r}")


def preview_color(marrow, text, color):
    def matches():
        for y, row in enumerate(marrow.screen.display):
            x = row.find(text)
            if x >= 0:
                return marrow.screen.buffer[y][x].fg == color
        return False

    marrow.wait(matches, f"Git color {color} for {text!r}")


def branch_browser(binary, root):
    note = root / "fork.txt"
    original = b"base\r\nstay Here\r\nend\r\n"
    note.write_bytes(original)
    saved = original.replace(b"base", b"latest")
    sibling = original.replace(b"base", b"earlier")
    with Pty(binary, root, note.name, columns=112, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"ciwearlier" + KEY_ESC + b"uciwlatest" + KEY_ESC + b":w\r")
        marrow.see("1 latest")
        marrow.status("NORMAL", dirty=False)
        assert note.read_bytes() == saved

        marrow.send(b"2G5l:vsplit\rgg")
        marrow.status("NORMAL", dirty=False, position="1:1")
        # No edits, saves, pane switches, or bracketed paste behind the browser.
        marrow.send(b":history\r\rx:wq\r")
        marrow.status("HISTORY", dirty=False)
        selected(marrow, "#2 from #0 current, saved")
        marrow.see("#0 root → #2")
        marrow.see("#0 → #2")
        marrow.see("- base")
        marrow.see("+ latest")
        for step, cancel in ((b"k", b"q"), (b"\x1b[A", KEY_ESC), (b"\x1b[H\x1b[B", b"\x03")):
            marrow.send(step)
            selected(marrow, "#1 from #0")
            marrow.see("#2 → #1")
            preview_color(marrow, "- latest", "ed8796")
            preview_color(marrow, "+ earlier", "a6da95")
            marrow.send(b"x\x13\x17h\x1b[200~PASTE\x1b[201~")
            marrow.absent_for("PASTE", seconds=0.1)
            marrow.send(cancel + b"iSPILL" + KEY_ESC)
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.see("1 latest")
            assert note.read_bytes() == saved
            marrow.send(b"u")
            marrow.see("1 base")
            marrow.send(REDO)
            marrow.status("NORMAL", dirty=False)
            marrow.see("1 latest")
            marrow.send(b"gg@:")  # Repeat the accepted command; apply the same scope guard.
            selected(marrow, "#2 from #0 current, saved")

        marrow.send(b"kj\x1b[H")
        selected(marrow, "#0 root → #2")
        marrow.send(b"\x1b[F")
        selected(marrow, "#2 from #0 current, saved")
        marrow.send(b"k\r")  # Enter cannot accept a selection not yet drawn.
        selected(marrow, "#1 from #0")
        marrow.send(b"\r:wq\r")
        marrow.status("NORMAL", dirty=True, position="1:7")
        marrow.cursor_on("r")
        marrow.wait(lambda: sum(row.count("1 earlier") for row in marrow.screen.display) == 2,
                    "both views show the visited sibling")
        assert note.read_bytes() == saved
        marrow.send(b"\x17h")
        marrow.status("NORMAL", dirty=True, position="2:6")
        marrow.cursor_on("H")

        marrow.send(b":history\r")
        selected(marrow, "#1 from #0 current")
        marrow.see("#2 from #0 saved")
        marrow.see("#0 root → #1")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=True, position="2:6")
        marrow.send(b"u" + REDO)
        marrow.see("1 earlier")
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa\r")
        marrow.finish()
    assert note.read_bytes() == sibling

    with Pty(binary, root, note.name, columns=112, rows=13) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":history\r")
        selected(marrow, "#1 from #0 current, saved")
        marrow.see("#0 root → #1")
        marrow.send(b"j")
        selected(marrow, "#2 from #0")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, position="1:6")
        marrow.see("1 latest")
        assert note.read_bytes() == sibling
        marrow.send(b":history\r")
        selected(marrow, "#2 from #0 current")
        marrow.send(b"k")
        selected(marrow, "#1 from #0 saved")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False, position="1:7")
        marrow.send(b":q\r")
        marrow.finish()


def long_prefix_and_resize(binary, root):
    note = root / "long-line.txt"
    other = root / "other.txt"
    other.write_text("OTHER_PANE")
    prefix = "λ" * 20_000
    before, after = prefix + "OLD", prefix + "NEW"
    note.write_text(before)
    # A single wide-line replacement has a long common prefix *inside* the
    # undo splice, not just unchanged document bytes before the splice.
    with Pty(binary, root, other.name, columns=100, rows=17) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":split long-line.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"C\x1b[200~" + after.encode() + b"\x1b[201~" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":history\r")
        selected(marrow, "#1 from #0 current")
        marrow.see("- OLD")
        marrow.see("+ NEW")
        marrow.see("OTHER_PANE")
        marrow.resize(29, 11)
        selected(marrow, "#1 C←0")
        marrow.see("- OLD")
        marrow.see("+ NEW")
        marrow.see("OTHER_PANE")
        marrow.send(b"k")
        selected(marrow, "#0 S root→1")
        marrow.see("- NEW")
        marrow.see("+ OLD")
        marrow.resize(96, 17)
        selected(marrow, "#0 root → #1 saved")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.see("OTHER_PANE")
        assert note.read_text() == before and other.read_text() == "OTHER_PANE"
        marrow.send(b":qa\r")
        marrow.finish()


def save_quit_aliases(binary, root):
    note = root / "alias.txt"
    note.write_text("base")
    secret = "unrecalled-path-9af0.txt"
    with Pty(binary, root, note.name, columns=118, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"i+" + KEY_ESC + b":x!\r")
        marrow.see("Unknown command")
        marrow.send(b"\x03ZZ")
        marrow.status("NORMAL", dirty=True)
        assert note.read_text() == "base"
        marrow.send(b":x " + secret.encode() + b"\r")
        marrow.see("Copy written; original buffer unchanged")
        assert (root / secret).read_text() == "+base"
        note.write_text("external")
        marrow.send(b":xit\r")
        marrow.see("Disk changed; save refused")
        assert note.read_text() == "external"
        note.write_text("base")
        marrow.send(b":vsplit\r")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":x\r")
        marrow.status("NORMAL", dirty=False)
        assert note.read_text() == "+base"
        marrow.send(b":xit\r")
        marrow.finish()
    commands = Path(os.environ["XDG_STATE_HOME"]) / "marrow" / "prompt-blood-v1" / "commands"
    recorded = commands.read_text().splitlines()
    assert "x" in recorded and "xit" in recorded
    assert "x!" not in recorded and all(secret not in line for line in recorded)

    with Pty(binary, root, columns=118, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b"iscratch" + KEY_ESC + b":hist")
        marrow.see("Built-in")
        marrow.send(b"\t")
        marrow.see(":history")
        marrow.absent_for(" HISTORY ", seconds=0.1)
        marrow.send(b"\r")
        selected(marrow, "#1 from #0 current")
        marrow.see("+ scratch")
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.send(b":xit\r")
        marrow.see(":wq")
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True, buffer="[No Name]")
        marrow.send(b":x missing/out.txt\r")
        marrow.see("Save failed")
        assert not (root / "missing").exists()
        marrow.send(b":xit out.txt\r")
        marrow.finish()
    assert (root / "out.txt").read_text() == "scratch"


def cwd_report(binary, root):
    pin = root / "pinned"
    pin.mkdir()
    note = pin / "scope.txt"
    note.write_text("yanked text\nsecond\n")
    with Pty(binary, root, note, columns=len(str(root)) + 42, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":project pinned\r")
        marrow.see(f"Project pinned: {pin}")
        marrow.send(b"yyy!")
        marrow.wait(lambda: any(str(root) in row.split() for row in marrow.screen.display),
                    "actual cwd, not the pinned project")
        marrow.send(b"2Gp:w\r")
        marrow.status("NORMAL", dirty=False)
        marrow.see("Wrote")
        assert note.read_text() == "yanked text\nsecond\nyanked text\n"
        marrow.send(b":project!\r:enew\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b"y!")
        marrow.wait(lambda: any(str(root) in row.split() for row in marrow.screen.display), "scratch cwd")
        marrow.send(b"iy!" + ESC)
        marrow.status("NORMAL", dirty=True)
        marrow.see("1 y!")
        marrow.send(b":qa!\r")
        marrow.finish()


    removed_cwd = root / "removed"
    removed_cwd.mkdir()
    with Pty(binary, removed_cwd, note, columns=150, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        removed_cwd.rmdir()
        marrow.send(b"y!")
        marrow.see("Cannot read working directory")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":q\r")
        marrow.finish()


def private_scope(binary, root):
    # Reuse the repository's offline Roam fixture and its on-disk leak audit.
    spec = importlib.util.spec_from_file_location("marrow_pi_pty", Path(__file__).with_name("pi-pty.py"))
    pi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pi)
    with pi.case(root, "roam-history") as roam:
        with pi.start(binary, roam, "--agent") as marrow:
            marrow.see("running @main")
            marrow.send(b"i" + pi.NEWER.encode() + KEY_ESC)
            pi.retained(marrow, pi.NEWER)
            pi.command(marrow, "history")
            marrow.see(":history needs a focused file or scratch pane")
            marrow.absent_for(" HISTORY ", seconds=0.1)
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            for name in ("compare", "recreate"):
                pi.command(marrow, name)
                marrow.see(f":{name} needs a focused local file pane")
                marrow.send(b"\x03")
                marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            pi.command(marrow, "x")
            marrow.see("Pi buffers stay in memory")
            pi.command(marrow, "xit forbidden.txt")
            marrow.see("Pi buffers stay in memory")
            marrow.send(b"y!")
            marrow.absent_for(str(roam / "work"), seconds=0.1)
            pi.retained(marrow, pi.NEWER)
            assert pi.actions(marrow, roam, 1) == [pi.op(roam)]
            pi.command(marrow, "qa!")
            marrow.finish()
        pi.reaped(marrow, roam)
        assert not (roam / "work" / "forbidden.txt").exists()
        state = roam / "state" / "marrow"
        assert not (state / "undo-blood-v1").exists()
        commands = state / "prompt-blood-v1" / "commands"
        if commands.exists():
            assert not {"history", "compare", "recreate", "x", "xit"}.intersection(commands.read_text().splitlines())


def compare_disk_choices(binary, root):
    note = root / "mixed.txt"
    note.write_bytes(b"original\r\nshared\r\ntail\r\nanchor")
    outside = b"theirs\r\ninserted\r\nshared\r\ndisk tail\r\nanchor"
    merged = b"theirs\r\ninserted\r\nshared\r\nmine tail\r\nanchor"
    with Pty(binary, root, note.name, columns=112, rows=11) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=note.name)
        marrow.send(b"3Gccmine tail" + KEY_ESC + b":vsplit\r2G2l")
        marrow.status("NORMAL", dirty=True, position="2:3")
        marrow.send(b"\x1b[104;5u")  # Ctrl-h: leave the right view parked at 'shared'.
        marrow.status("NORMAL", dirty=True, position="3:9")
        note.write_bytes(outside)
        # Submission must not arm choices or hand any of this burst to the file.
        marrow.send(b":compare\rtt\r:qa!\r")
        marrow.see("Block 1/2")
        marrow.see("Mine :1")
        marrow.see("Disk :1")
        marrow.see("[CRLF]")
        marrow.send(b"\r")
        marrow.see("Choose mine or disk for every change first")
        marrow.send(b"t\r")  # Advancing to another block must fence the queued Enter.
        marrow.see("Block 2/2")
        marrow.see("mine tail")
        marrow.see("disk tail")
        marrow.send(b"[")
        marrow.see("Take disk · 1 left")
        marrow.send(b"]")
        marrow.see("Block 2/2")
        marrow.send(b"m")
        marrow.see("Keep mine · 0 left")
        marrow.resize(29, 8)  # The focused vertical pane cannot fit both columns.
        marrow.see("Esc · Resize")
        marrow.send(b"\r\r\r")
        assert note.read_bytes() == outside
        marrow.resize(112, 11)
        marrow.see("Keep mine · 0 left")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True)
        assert note.read_bytes() == outside
        marrow.send(b"\x1b[108;5u")  # Ctrl-l: parked caret followed the inserted row.
        marrow.status("NORMAL", dirty=True, position="3:3")
        marrow.cursor_on("a")
        marrow.send(b"u")
        marrow.see("1 original")
        marrow.status("NORMAL", dirty=True)
        marrow.send(REDO)
        marrow.wait(lambda: any(row.count("inserted") == 2 for row in marrow.screen.display),
                    "inserted row in both shared views")
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False)
        assert note.read_bytes() == merged
        marrow.send(b":only\r:enew\r:e mixed.txt\ru")  # Hide, reopen and undo the same transaction.
        marrow.status("NORMAL", dirty=True, buffer=note.name)
        marrow.see("original")
        marrow.send(REDO + b":qa\r")
        marrow.finish()

    with Pty(binary, root, note.name, columns=112) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"u")
        marrow.see("original")
        marrow.status("NORMAL", dirty=True)
        marrow.send(REDO)
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa\r")
        marrow.finish()
    assert note.read_bytes() == merged


def compare_cancel_and_stale(binary, root):
    note = root / "stale.txt"
    note.write_bytes(b"mine-" + b"x" * 45 + b"-tail")
    outside = b"disk-" + b"x" * 45 + b"-end\r\n"
    with Pty(binary, root, note.name, columns=53, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False)
        note.write_bytes(outside)
        marrow.send(b":compare\r")
        marrow.see("[EOF]")
        marrow.see("[CRLF]")
        marrow.send(b"l" * 30 + b"\x1b[C")
        marrow.see("-tail")
        marrow.send(b"h" * 30 + b"\x1b[D")
        marrow.see("mine-")
        marrow.send(b"t")
        marrow.see("Take disk · 0 left")
        marrow.send(b"q:w\r:qa!\r")
        marrow.status("NORMAL", dirty=False)
        marrow.see("Comparison canceled")
        assert note.read_bytes() == outside
        for cancel in (KEY_ESC, b"\x03"):
            marrow.send(b":compare\r")
            marrow.see("Block 1/1")
            marrow.send(cancel)
            marrow.status("NORMAL", dirty=False)
        marrow.send(b":compare\r")
        marrow.see("Block 1/1")
        marrow.send(b"t")
        marrow.see("Take disk · 0 left")
        newer = b"third and unreviewed\n"
        note.write_bytes(newer)
        marrow.send(b"\r")
        marrow.see("Disk changed")
        marrow.status("NORMAL", dirty=False)
        assert note.read_bytes() == newer
        marrow.send(b":w copy.txt\r")
        marrow.see("Copy written")
        assert (root / "copy.txt").read_bytes().startswith(b"mine-")
        marrow.send(b":e!\r")
        marrow.see("third and unreviewed")
        marrow.send(b":qa\r")
        marrow.finish()


def compare_render_controls(binary, root):
    mine = b"mine-start-" + b"m" * 80 + b"-MINE-END"
    disk = b"disk-start-" + b"d" * 80 + b"-DISK-END"
    outside = b"disk\r\nshared\n" + disk + b"\r\nno final newline"
    for columns in (37, 112):
        note = root / f"compare-{columns}.txt"
        note.write_bytes(b"base\nshared\n" + mine + b"\nfinal LF\n")
        with Pty(binary, root, note.name, columns=columns, rows=18) as marrow:
            def sides(left, right):
                divider = (columns - 1) // 2
                marrow.wait(lambda: any(
                    row[divider] == "│" and left in row[:divider] and right in row[divider + 1:]
                    for row in marrow.screen.display), f"{left!r} in Mine and {right!r} in Disk")

            marrow.status("NORMAL", dirty=False)
            note.write_bytes(outside)
            marrow.send(b":compare\r")
            marrow.see("Choose · 2 left")
            marrow.see("Esc Cancel")
            marrow.see("[/] Blocks · hjkl/arrows scroll")
            marrow.see("m Keep mine · t Take disk")
            marrow.absent_for("Enter Apply", seconds=0)

            marrow.send(b"]")
            marrow.see("Mine :3")
            marrow.send(b"\r")
            # Refusal goes back to the first unresolved block, without accepting.
            marrow.see("Mine :1")
            if columns == 112:
                marrow.see("Choose mine or disk for every change first")
            assert marrow.screen.display[-1].startswith(" COMPARE Esc")
            marrow.absent_for("Enter Apply", seconds=0)
            assert note.read_bytes() == outside

            marrow.send(b"m")
            marrow.see("Mine :3")
            marrow.see("Choose · 1 left")
            marrow.absent_for("Enter Apply", "-MINE-END", "-DISK-END", seconds=0)
            sides(" LF" if columns == 37 else "[LF]", " CRLF" if columns == 37 else "[CRLF]")
            sides("final LF", " EOF" if columns == 37 else "[EOF]")
            marrow.send(b"l" * 64 + b"\x1b[C")
            sides("-MINE-END", "-DISK-END")
            marrow.see("byte +")
            marrow.send(b"h" * 64 + b"\x1b[D")
            sides("mine-start", "disk-start")
            marrow.send(b"t")
            marrow.see("Take disk · 0 left")
            marrow.see("Enter Apply")
            assert marrow.screen.display[-1].startswith(" COMPARE Esc")
            marrow.send(b"[")
            marrow.see("Keep mine · 0 left")
            marrow.send(b"\r")
            marrow.status("NORMAL", dirty=True)
            marrow.see("disk-start")
            assert note.read_bytes() == outside
            marrow.send(b":qa!\r")
            marrow.finish()


def compare_disk_clean(binary, root):
    note = root / "clean.txt"
    note.write_bytes(b"before\r\nend")
    with Pty(binary, root, note.name, columns=100, rows=8) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":compare\r")
        marrow.see("Already identical to disk")
        marrow.see("Enter to accept")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False)
        marrow.see("Matches disk")
        assert note.read_bytes() == b"before\r\nend"
        marrow.send(b"rM:compare\r")
        marrow.see("Block 1/1")
        marrow.send(b"m")
        # Both choice names are already in the help row before a decision.
        marrow.see("Keep mine · 0 left")
        marrow.see("Enter Apply")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)  # Keep-mine did not move the saved node.
        marrow.send(REDO)
        marrow.status("NORMAL", dirty=True)
        external = b"before\r\nend!\n"
        note.write_bytes(external)
        marrow.send(b":compare\r")
        marrow.see("Block 1/1")
        marrow.send(b"t")
        marrow.see("Take disk · 0 left")
        marrow.see("Enter Apply")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=False)
        marrow.see("Matches disk")
        marrow.send(b":qa\r")
        marrow.finish()

    with Pty(binary, root, note.name, columns=100) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        marrow.see("Mefore")
        marrow.send(REDO)
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":qa\r")
        marrow.finish()
    assert note.read_bytes() == external


def compare_limits_and_recreate(binary, root):
    parent = root / "backing"
    parent.mkdir()
    note = parent / "note.txt"
    note.write_bytes(b"original\r\ntail")
    with Pty(binary, root, str(note), columns=140, rows=9) as marrow:
        marrow.status("NORMAL", dirty=False)
        for content, message in ((b"x" * (4 * 1024 * 1024 + 1), "4 MiB"),
                                 (b"\n" * 100_001, "100,000 lines")):
            note.write_bytes(content)
            marrow.send(b":compare\r")
            marrow.see(message)
            marrow.status("NORMAL", dirty=False)
            assert note.read_bytes() == content
        note.write_bytes(b"original\r\ntail")
        marrow.send(b"i+" + KEY_ESC)
        marrow.status("NORMAL", dirty=True)
        note.unlink()
        marrow.send(b":w\r")
        marrow.see("File removed; save refused")
        assert not note.exists()
        note.symlink_to("missing.txt")
        marrow.send(b":recreate\r")
        marrow.see("Destination already exists")
        assert note.is_symlink() and not (parent / "missing.txt").exists()
        note.unlink()
        note.write_bytes(b"a new file is here")
        marrow.send(b":recreate")
        marrow.see(":recreate")
        marrow.send(b"\r")
        marrow.see("Destination already exists")
        assert note.read_bytes() == b"a new file is here"
        note.unlink()
        marrow.send(b":recreate\r")
        marrow.status("NORMAL", dirty=False)
        assert note.read_bytes() == b"+original\r\ntail"
        note.unlink()
        moved = root / "previous-parent"
        parent.rename(moved)
        parent.mkdir()
        marrow.send(b":recreate\r")
        marrow.see("directory changed")
        assert not note.exists() and not (moved / note.name).exists()
        parent.rmdir()
        moved.rename(parent)
        marrow.send(b":recreate\r")
        marrow.see("Recreated")
        marrow.send(b":qa\r")
        marrow.finish()

    with Pty(binary, root, str(note), columns=100) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        marrow.see("1 original")
        marrow.send(REDO + b":qa\r")
        marrow.finish()
    assert note.read_bytes() == b"+original\r\ntail"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    cases = (persistent_history, multichunk_save_conflict, shared_bank, warning_after_save,
             branch_browser, long_prefix_and_resize, save_quit_aliases, cwd_report, private_scope,
             compare_disk_choices, compare_cancel_and_stale, compare_render_controls,
             compare_disk_clean, compare_limits_and_recreate)
    parser.add_argument("case", nargs="?", choices=[case.__name__ for case in cases])
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="marrow-blood-history-pty-") as temp:
        for case in cases:
            if args.case is None or args.case == case.__name__:
                with pty.isolated_case(Path(temp), case.__name__) as root:
                    case(binary, root)
    print("Blood history PTY: passed")


if __name__ == "__main__":
    main()
