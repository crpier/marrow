#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Pin, inspect, and safely visit real Git/rg results in disposable projects."""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from pty_screen import screen_and_stream


spec = importlib.util.spec_from_file_location("picker_fixture", Path(__file__).with_name("picker-pty.py"))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
bracket = fixture.bracket
PIN, DOWN, UP, CANCEL = b"\x11", b"\x1b[106;5u", b"\x1b[107;5u", b"\x03"
TO_EXACT = b"\x14\x14"  # Fuzzy → Regex → Exact.


class Pty(fixture.Pty):
    def __init__(self, *args, columns, rows, **kwargs):
        super().__init__(*args, columns=columns, rows=rows, **kwargs)
        self.screen, self.stream = screen_and_stream(columns, rows)

ESC = b"\x1b"
LABEL = "[Quickfix List] [-]"


def project(root):
    root.mkdir()
    subprocess.run(["git", "init", "--template=", "-q", root], check=True, timeout=5)
    files = {
        "origin.txt": b"ORIGIN FIRST\nORIGIN SECOND\nORIGIN THIRD\n",
        "alpha.txt": b"Alpha header\nneedle alpha one\nAlpha bridge\nneedle alpha two\n",
        "beta.txt": b"Beta header\nBeta bridge\nneedle beta\n",
        ".gitignore": b"ignored.txt\n",
        "ignored.txt": b"needle not a hit\n",
    }
    for name, data in files.items():
        (root / name).write_bytes(data)
    subprocess.run(["git", "-C", root, "add", "--", "origin.txt", "alpha.txt", "beta.txt", ".gitignore"],
                   check=True, timeout=5)
    return files | {".git/index": (root / ".git/index").read_bytes()}


def status(marrow, path, position=None, *, dirty=False, mode="NORMAL"):
    marrow.status(mode, dirty=dirty, buffer=path, position=position)


def reader(marrow, position=None, mode="NORMAL"):
    status(marrow, LABEL, position, mode=mode)


def absent(marrow, text):
    marrow.wait(lambda: all(text not in row for row in marrow.screen.display), f"no {text!r}")


def files(marrow, query, total="1/4"):
    marrow.send(b"sf" + bracket(query))
    marrow.see("Git Files")
    marrow.see(total)


def grep(marrow, query, total, *, disk=False):
    marrow.send(b"s?" + bracket(query))
    if disk:
        marrow.send(b"\x04")
        marrow.wait(lambda: " · Disk " in " ".join(marrow.screen.display) and "Disk + edits" not in " ".join(marrow.screen.display), "disk-only grep")
    marrow.send(b"\r")
    marrow.see(total)


def quit(marrow):
    marrow.send(b":qa!\r")
    marrow.finish()


def inspect_and_isolate(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        marrow.send(b":vsplit\r")
        marrow.see("│")
        marrow.send(b"j")
        status(marrow, "origin.txt", "2:1")
        files(marrow, ".txt", "3/4")
        marrow.send(TO_EXACT + bracket(".txt"))
        marrow.see("Exact · INSERT")
        marrow.see("3/4")
        marrow.send(PIN + b"dd:w! rejected.txt\r" + bracket(":qa!\r"))
        reader(marrow, "1:1")
        marrow.see("alpha.txt|1 col 1|")
        marrow.see("beta.txt|1 col 1|")
        row = next(i for i, line in enumerate(marrow.screen.display) if "alpha.txt|1 col 1|" in line)
        column = marrow.screen.display[row].index("alpha.txt")
        assert row >= 21 and column < 5, "Quickfix must span both editor splits"
        assert marrow.screen.buffer[row][column].fg == "8aadf4"
        assert marrow.screen.buffer[row][column].bg == "494d64"
        assert marrow.screen.buffer[row][column + len("alpha.txt|")].fg == "eed49f"
        assert not (root / "rejected.txt").exists()
        marrow.send(b"/beta\r")
        reader(marrow, "2:1")
        marrow.send(b"skdd")
        marrow.see("Keymaps: Quickfix window")
        marrow.see("Remove one entry")
        marrow.send(b"\r")
        marrow.see("Ctrl-c: return to Quickfix window")
        marrow.send(b"\x03dd")
        reader(marrow, "2:1")
        marrow.see("beta.txt|1 col 1|")
        marrow.send(b"sxdd\x1b[27u")
        reader(marrow, "2:1")
        marrow.see("beta.txt|1 col 1|")
        marrow.send(b"vlllly")
        reader(marrow, "2:1")
        marrow.send(b":w rejected.txt\r")
        marrow.see("Quickfix is read-only")
        assert not (root / "rejected.txt").exists()
        marrow.send(b"\rdd:w! rejected.txt\r" + bracket("source must not be edited"))
        status(marrow, "beta.txt", "1:1")
        marrow.see("origin.txt|1 col 1|")
        marrow.send(b"p")
        marrow.see("Bbeta.eta header")
        status(marrow, "beta.txt", dirty=True)
        marrow.send(b":e!\r")
        status(marrow, "beta.txt", "1:1")
        marrow.send(DOWN)
        reader(marrow, "2:1")
        marrow.send(b"dd")
        absent(marrow, "beta.txt|1 col 1|")
        reader(marrow, "2:1")
        marrow.send(UP)
        status(marrow, "beta.txt", "1:1")
        marrow.send(b"s " + TO_EXACT + bracket("Quickfix List"))
        marrow.see("0/2")
        marrow.send(CANCEL)
        status(marrow, "beta.txt", "1:1")
        marrow.send(b"]q")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b"]q")
        marrow.see("No Quickfix entry in that direction")
        marrow.send(b"[Q")
        status(marrow, "alpha.txt", "1:1")
        quit(marrow)


def collect_named(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        files(marrow, ".txt", "3/4")
        marrow.send(b"\t")
        marrow.see("1 marked")
        marrow.send(b"\x1b[113;6u")  # Distinct Ctrl-Shift-Q via CSI-u.
        marrow.see("Append to Quickfix")
        marrow.send(bracket("Deploy plan") + b"\x0edd")  # Ctrl-N creates; drain tail.
        marrow.see("Deploy plan: 1 added, 0 duplicates skipped")
        marrow.see("1 marked")
        marrow.send(b"\x18")  # Portable Ctrl-X.
        marrow.see("Append to Quickfix")
        marrow.send(CANCEL + b"zz")
        marrow.see("Git Files")
        marrow.see("1 marked")
        marrow.send(b"\x1a\x18")  # Clear marks, collect all three filtered rows.
        marrow.see("Append to Quickfix")
        marrow.send(bracket("dpln") + b"\r")
        marrow.see("Deploy plan: 2 added, 1 duplicates skipped")
        marrow.see("3/4")
        marrow.send(CANCEL)
        status(marrow, "origin.txt", "1:1")
        marrow.send(b":qlists\r")
        marrow.see("Quickfix lists")
        marrow.see("1/3")
        marrow.send(bracket("dpln") + b"\rdd")
        marrow.see("alpha.txt|1 col 1|")
        marrow.see("beta.txt|1 col 1|")
        marrow.send(b"q")
        status(marrow, "origin.txt", "1:1")
        quit(marrow)


def marks_and_tabs(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        grep(marrow, "needle", "3/3")
        marrow.send(bracket("beta"))
        marrow.see("1/3")
        marrow.send(b"\t\x15" + bracket("alpha"))
        marrow.see("2/3")
        marrow.send(b"\t\t\x15")
        marrow.see("3 marked")
        marrow.see("3/3")
        marrow.send(bracket("beta"))
        marrow.see("2 hidden")
        marrow.send(PIN)
        reader(marrow, "1:1")
        rows = [line.strip() for line in marrow.screen.display if "|" in line and "col" in line]
        assert rows[0].endswith("alpha.txt|2 col 1| needle alpha one"), rows
        assert rows[1].endswith("alpha.txt|4 col 1| needle alpha two"), rows
        assert rows[2].endswith("beta.txt|3 col 1| needle beta"), rows
        marrow.send(b"j")
        reader(marrow, "2:1")
        marrow.send(b"\r")
        status(marrow, "alpha.txt", "4:1")
        marrow.send(b":tabnew beta.txt\r")
        status(marrow, "beta.txt", "1:1")
        absent(marrow, "alpha.txt|4 col 1|")
        marrow.send(PIN)
        marrow.see("No Quickfix entries in this tab")
        files(marrow, "beta.txt")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.see("beta.txt|1 col 1|")
        marrow.send(b"gt")
        status(marrow, "alpha.txt", "4:1")
        marrow.see("alpha.txt|4 col 1|")
        marrow.send(DOWN)
        reader(marrow, "2:1")
        marrow.resize(38, 2)
        reader(marrow, "2:1")
        marrow.send(b"iDROP" + bracket("\n:qa!\r"))
        reader(marrow, "2:1", mode="INSERT")
        marrow.send(ESC)
        reader(marrow, "2:1")
        marrow.resize(127, 32)
        marrow.see("alpha.txt|4 col 1|")
        marrow.send(b":close\r")
        status(marrow, "alpha.txt", "4:1")
        absent(marrow, "alpha.txt|4 col 1|")
        marrow.send(b"gt")
        reader(marrow, "1:1")
        marrow.send(b"dd")
        status(marrow, "beta.txt", "1:1")
        absent(marrow, "beta.txt|1 col 1|")
        marrow.send(PIN)
        marrow.see("No Quickfix entries in this tab")
        quit(marrow)


def named_commands(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        files(marrow, ".txt", "3/4")
        marrow.send(TO_EXACT + bracket(".txt"))
        marrow.see("Exact · INSERT")
        marrow.see("3/4")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(b"j:qname Tour A\r")
        marrow.see("Quickfix named Tour A")
        marrow.send(b"q")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b":tabnew beta.txt\r")
        status(marrow, "beta.txt", "1:1")
        marrow.send(b":qopen TOUR a\r")
        status(marrow, "[Quickfix: Tour A]", "1:1")
        marrow.send(b"dd")
        absent(marrow, "alpha.txt|1 col 1|")
        marrow.send(b":qname Tour B\r")
        marrow.see("Quickfix named Tour B")
        marrow.send(b"gt")
        status(marrow, "origin.txt", "1:1")
        marrow.send(PIN)
        status(marrow, "[Quickfix: Tour B]", "1:1")
        marrow.see("beta.txt|1 col 1|")
        absent(marrow, "alpha.txt|1 col 1|")
        marrow.send(b":qnew Empty\r")
        marrow.see("Quickfix Empty is empty")
        marrow.send(b":qolder\r")
        status(marrow, "origin.txt", "1:1")
        marrow.send(PIN)
        status(marrow, "[Quickfix: Tour B]", "1:1")
        marrow.send(b":qdelete Empty\r")
        marrow.see("Deleted Quickfix list Empty")
        marrow.send(b":qunname\r")
        marrow.see("Quickfix name removed")
        reader(marrow, "1:1")
        marrow.see("beta.txt|1 col 1|")
        marrow.send(b"gt")
        status(marrow, "beta.txt", "1:1")
        absent(marrow, "beta.txt|1 col 1|")
        quit(marrow)


def loaded_evidence(binary, root):
    with Pty(binary, root, "alpha.txt", columns=127, rows=32) as marrow:
        status(marrow, "alpha.txt", "1:1")
        marrow.send(b"Onew unsaved line" + ESC)
        status(marrow, "alpha.txt", "1:16", dirty=True)
        grep(marrow, "needle alpha one", "1/1", disk=True)
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.see("alpha.txt|2 col 1| needle alpha one")
        marrow.send(b"\r\rdd" + bracket(":qa!\r"))
        marrow.see("repeat the visit to confirm")
        reader(marrow, "1:1")
        marrow.see("alpha.txt|2 col 1| needle alpha one")
        marrow.send(b"\r")
        status(marrow, "alpha.txt", "3:1", dirty=True)
        marrow.see("alpha.txt|3 col 1| needle alpha one")
        marrow.send(b"O" + bracket("dirty_only unique"))
        status(marrow, "alpha.txt", "3:18", dirty=True, mode="INSERT")
        marrow.send(ESC)
        status(marrow, "alpha.txt", "3:17", dirty=True)
        marrow.send(b"sl" + bracket("dirty_only"))
        marrow.see("alpha.txt:3:1 dirty_only unique")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.see("alpha.txt|3 col 1| dirty_only unique")
        marrow.send(b"\r")
        status(marrow, "alpha.txt", "3:1", dirty=True)
        marrow.send(b"dd")
        status(marrow, "alpha.txt", "3:1", dirty=True)
        marrow.see("3 needle alpha one")
        marrow.send(DOWN)
        reader(marrow, "1:1")
        marrow.send(b"\r")
        marrow.see("no nearby exact match")
        reader(marrow, "1:1")
        marrow.send(b":qolder\r")
        reader(marrow, "1:1")
        marrow.see("alpha.txt|3 col 1| needle alpha one")
        marrow.send(b":qnewer\r")
        marrow.see("alpha.txt|3 col 1| dirty_only unique")
        marrow.send(b":qswap\r")
        marrow.see("alpha.txt|3 col 1| needle alpha one")
        quit(marrow)


def additional_sources(binary, root):
    beta = root / "beta.txt"
    saved = beta.read_bytes()
    beta.write_bytes(saved + b"unstaged only\n")
    try:
        with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
            status(marrow, "origin.txt", "1:1")
            marrow.send(b"sgc" + bracket("beta.txt"))
            marrow.see("Changed Files")
            marrow.see("1/4")
            marrow.send(PIN)
            reader(marrow, "1:1")
            marrow.see("beta.txt|1 col 1|")
            marrow.send(b"Q")
            status(marrow, "origin.txt", "1:1")
            marrow.send(b"sF" + bracket("alpha.txt"))
            marrow.see("Filesystem")
            marrow.see("1/4")
            marrow.send(PIN)
            reader(marrow, "1:1")
            marrow.see("alpha.txt|1 col 1|")
            marrow.send(b"\r")
            status(marrow, "alpha.txt", "1:1")
            marrow.send(b"so" + TO_EXACT + bracket("/origin.txt"))
            marrow.see("Recent Files")
            marrow.see("1/1")
            marrow.send(PIN)
            reader(marrow, "1:1")
            marrow.see("origin.txt|1 col 1|")
            marrow.send(b"q")
            status(marrow, "alpha.txt", "1:1")
            marrow.send(b":new\r")
            status(marrow, "[No Name]", "1:1")
            # With a scratch buffer active, file rows use absolute paths.
            marrow.send(b"s " + TO_EXACT + bracket("No Name"))
            marrow.see("1/3")
            marrow.send(PIN)
            marrow.see("No eligible local file locations to pin")
            marrow.send(CANCEL)
            status(marrow, "[No Name]", "1:1")
            marrow.send(b"s " + TO_EXACT + bracket("/alpha.txt"))
            marrow.see("Exact · INSERT")
            marrow.see("1/3")
            marrow.send(PIN)
            reader(marrow, "1:1")
            marrow.see("alpha.txt|1 col 1|")
            quit(marrow)
    finally:
        beta.write_bytes(saved)


def changed_disk_offer(binary, root):
    beta = root / "beta.txt"
    saved = beta.read_bytes()
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        grep(marrow, "needle beta", "1/1")
        marrow.send(PIN)
        reader(marrow, "1:1")
        try:
            beta.write_bytes(b"new line\n" + saved)
            marrow.send(b"\r")
            marrow.see("line moved to 4")
            beta.write_bytes(b"another header\n" + saved)
            # The line has the same new coordinate, but this is not the
            # snapshot the offer established. A repeat gives a fresh offer.
            offset = len(marrow.output)
            marrow.send(b"\r")
            marrow.wait(lambda: b"confirm" in marrow.output[offset:], "fresh relocation offer")
            reader(marrow, "1:1")
            marrow.send(b"\r")
            status(marrow, "beta.txt", "4:1")
        finally:
            beta.write_bytes(saved)
        quit(marrow)


def failed_visits(binary, root):
    beta = root / "beta.txt"
    backup = root / "beta.backup"
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        files(marrow, "beta.txt")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(b"\r" + CANCEL + b"dd:q!\r")
        marrow.see("Quickfix visit canceled")
        reader(marrow, "1:1")
        beta.rename(backup)
        try:
            marrow.send(b"\r")
            marrow.see("not found")
            reader(marrow, "1:1")
            assert not beta.exists()
            os.mkfifo(beta)
            marrow.send(b"\r")
            marrow.see("Not an identifiable regular file")
            reader(marrow, "1:1")
        finally:
            beta.unlink(missing_ok=True)
            backup.rename(beta)
        marrow.send(b"\r")
        status(marrow, "beta.txt", "1:1")
        quit(marrow)


def picked_identity(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        grep(marrow, "needle", "3/3")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(b"Q")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b":tabnew origin.txt\r")
        status(marrow, "origin.txt", "1:1")
        grep(marrow, "needle", "3/3")  # The same coordinates in a different list.
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(b"Q")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b"gT")
        marrow.see("[1*]")
        marrow.send(b"sq" + TO_EXACT + bracket(str(root / "alpha.txt")))
        marrow.see("2/3")
        marrow.see("Alpha bridge")  # Cold preview, not just captured hit text.
        marrow.send(DOWN + b"\t" + DOWN)
        marrow.see("1 marked")
        marrow.send(PIN)
        marrow.see("does not pin local files")
        marrow.send(CANCEL)
        status(marrow, "origin.txt", "1:1")
        # Remove the row before the selected/marked row from the reader.
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(b"dd")
        marrow.see("alpha.txt|4 col 1|")
        absent(marrow, "alpha.txt|2 col 1|")
        marrow.send(b"Q")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b"sr")
        marrow.see("1/2")
        marrow.see("1 marked")
        marrow.see("Exact · INSERT")
        marrow.send(b"\rdd:w! rejected.txt\r")
        status(marrow, "alpha.txt", "4:1")
        marrow.send(b"gt")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b"sr")
        marrow.see("2/3")
        marrow.see("Results changed")
        marrow.send(ESC)
        status(marrow, "origin.txt", "1:1", mode="Exact · NORMAL")
        marrow.send(b"dd\r")  # Stale fallback may neither visit nor delete.
        marrow.see("2/3")
        marrow.send(DOWN + b"dd")
        marrow.see("1/2")
        marrow.send(CANCEL)
        status(marrow, "origin.txt", "1:1")
        marrow.send(PIN)
        reader(marrow)
        marrow.see("alpha.txt|2 col 1|")
        absent(marrow, "alpha.txt|4 col 1|")
        marrow.see("beta.txt|3 col 1|")
        quit(marrow)


def picked_atomic_batch(binary, root):
    with Pty(binary, root, "alpha.txt", columns=127, rows=32) as marrow:
        marrow.send(b"4Gccgone" + ESC)
        status(marrow, "alpha.txt", "4:4", dirty=True)
        marrow.send(b":e origin.txt\r")
        status(marrow, "origin.txt", "1:1")
        marrow.send(b"j")
        status(marrow, "origin.txt", "2:1")
        grep(marrow, "needle", "3/3", disk=True)
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(b"Q")
        status(marrow, "origin.txt", "2:1")
        marrow.send(b"sq\t\t\t")
        marrow.see("3 marked")
        marrow.send(b"\rdd:w! rejected.txt\r")
        marrow.see("no nearby exact match")
        marrow.see("3 marked")
        marrow.send(CANCEL)
        status(marrow, "origin.txt", "2:1")
        marrow.send(b"s " + TO_EXACT + bracket(str(root / "beta.txt")))
        marrow.see("0/2")  # Even though the worker read beta, it wasn't enrolled.
        marrow.send(CANCEL)
        status(marrow, "origin.txt", "2:1")
        marrow.send(b":e alpha.txt\r")
        status(marrow, "alpha.txt", dirty=True)
        marrow.send(b"u2GOnew unsaved line" + ESC)
        status(marrow, "alpha.txt", "2:16", dirty=True)
        marrow.send(b":e origin.txt\r")
        status(marrow, "origin.txt", "2:1")
        marrow.send(b"sq\t\t\t")
        marrow.see("3 marked")
        marrow.send(b"\x16\x16dd")
        marrow.see("2 Quickfix lines moved; repeat the visit to confirm")
        marrow.see("3 marked")
        marrow.send(b"\x16")
        status(marrow, "alpha.txt", "3:1", dirty=True)
        marrow.see("│")
        marrow.wait(lambda: "beta.txt" in marrow.screen.display[0], "background beta enrolled")
        marrow.send(b"2]b")
        status(marrow, "beta.txt", "1:1")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.see("alpha.txt|3 col 1|")
        marrow.see("alpha.txt|5 col 1|")
        quit(marrow)


def picked_cramped_split(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as marrow:
        status(marrow, "origin.txt", "1:1")
        marrow.send(b":split\r:split\r:split\r")
        marrow.see("────")
        grep(marrow, "needle", "3/3")
        marrow.send(PIN)
        reader(marrow, "1:1")
        marrow.send(UP)
        status(marrow, "origin.txt", "1:1")
        marrow.send(b"sq" + TO_EXACT + bracket(str(root / "beta.txt")))
        marrow.see("1/3")
        marrow.resize(127, 11)
        marrow.see("1/3")
        marrow.send(b"\x13dd:w! rejected.txt\r")
        marrow.see("Not enough room for the pane layout")
        marrow.resize(127, 32)
        marrow.see("1/3")
        marrow.send(b"\x13")
        status(marrow, "beta.txt", "3:1")
        marrow.send(UP)
        status(marrow, "origin.txt", "1:1")
        quit(marrow)


def exploration(binary, root):
    with Pty(binary, root, "origin.txt", columns=150, rows=34) as marrow:
        status(marrow, "origin.txt", "1:1")
        files(marrow, ".txt", "3/4")
        marrow.send(TO_EXACT + bracket(".txt"))
        marrow.see("Exact · INSERT")
        marrow.see("3/4")
        marrow.send(PIN)
        reader(marrow)
        marrow.send(b":coverage quickfix\r")
        marrow.see("Exploration started: 3")
        marrow.absent_for("1/3 files", seconds=0.46)
        marrow.send(b":coverage status\r")
        marrow.see("0/3 files")
        marrow.send(b"\r")
        status(marrow, "alpha.txt")
        marrow.send(b"j")
        status(marrow, "alpha.txt", "2:1")
        marrow.absent_for("2/3 files", seconds=0.5)
        marrow.send(b":coverage status\r")
        marrow.see("1/3 files")
        marrow.send(b"]u")
        status(marrow, "beta.txt")
        marrow.send(b" xv")
        marrow.see("2/3 files")
        marrow.send(b":coverage\r")
        marrow.see("Exploration started: 1")
        marrow.send(b":coverage previous\r")
        marrow.see("2/3 files")
        marrow.send(b" xp")
        marrow.see("Exploration paused")
        quit(marrow)
    with Pty(binary, root, "origin.txt", columns=150, rows=34) as marrow:
        status(marrow, "origin.txt")
        marrow.send(b"su")
        marrow.see("Explorations")
        marrow.send(bracket("3 selected"))
        marrow.see("2/3 files")
        marrow.send(b"\r")
        marrow.see("Exploration resumed")
        marrow.send(b":coverage files\r")
        marrow.see("Exploration files")
        marrow.send(CANCEL)
        marrow.wait(lambda: "Exploration files" not in "".join(marrow.screen.display), "files closed")
        marrow.send(b"sU")
        marrow.see("Exploration files")
        marrow.send(bracket("beta.txt") + b"\r")
        status(marrow, "beta.txt")
        marrow.send(b" xu")
        marrow.see("1/3 files")
        marrow.absent_for("2/3 files", seconds=0.5)
        marrow.send(b":coverage status\r")
        marrow.see("1/3 files")
        marrow.send(b":coverage stop\r:coverage status\r")
        marrow.see("No exploration in progress")
        marrow.send(b":coverage project\r")
        marrow.see("Exploration started: 4")
        marrow.send(b" xs")
        marrow.see("Exploration colors on")
        marrow.send(b"ggVj xv")
        marrow.see("2/11 lines")
        marrow.send(b"ggVj xu")
        marrow.see("0/11 lines")
        marrow.absent_for("2/11 lines", seconds=0.45)
        marrow.send(b" xv")
        marrow.see("3/11 lines")
        marrow.send(b" xr")
        marrow.see("Exploration refreshed")
        marrow.see("3/11 lines")
        marrow.send(b"ggx")
        marrow.see("2/11 lines")
        (root / "nested").mkdir()
        (root / "nested/new.txt").write_text("extra\n")
        marrow.send(b" xr")
        marrow.see("2/12 lines")
        marrow.send(b" xe")
        marrow.see("Exclude from exploration")
        marrow.send(bracket("nested/") + b"\r")
        marrow.see("Directory excluded")
        marrow.see("2/11 lines")
        (root / "nested/next.txt").write_text("another\n")
        marrow.send(b" xr")
        marrow.see("Exploration refreshed")
        marrow.see("2/11 lines")
        quit(marrow)
    with Pty(binary, root, "origin.txt", columns=150, rows=34) as marrow:
        status(marrow, "origin.txt")
        marrow.send(b"su")
        marrow.see("Explorations")
        marrow.send(bracket("Project paused"))
        marrow.see("Project · 1/4 files")
        marrow.send(b"\x04\r")
        marrow.see("Enter deletes this exploration")
        marrow.absent_for("Exploration deleted", seconds=0.2)
        marrow.send(ESC)
        marrow.wait(lambda: "Enter deletes this exploration" not in "".join(marrow.screen.display),
                    "confirmation dismissed")
        marrow.send(b"\r")
        marrow.see("Exploration resumed")
        marrow.send(b" xr")
        marrow.see("Exploration refreshed")
        marrow.see("0/11 lines")
        quit(marrow)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve()
    git, rg = shutil.which("git"), shutil.which("rg")
    if not git or not rg:
        parser.error("Git and ripgrep are required")
    with tempfile.TemporaryDirectory(prefix="marrow-quickfix-pty-") as temp:
        for case in (inspect_and_isolate, collect_named, marks_and_tabs, named_commands, loaded_evidence, additional_sources,
                     changed_disk_offer, failed_visits, picked_identity, picked_atomic_batch, picked_cramped_split, exploration):
            parent = Path(temp) / case.__name__
            with fixture.case_environment(parent, git, rg):
                os.environ["MARROW_LSP"] = "off"
                root = parent / "checkout"
                before = project(root)
                case(binary, root)
                assert {name: (root / name).read_bytes() for name in before} == before, case.__name__
                assert not (root / "rejected.txt").exists()
    print("Blood Quickfix PTY passed")


if __name__ == "__main__":
    main()
