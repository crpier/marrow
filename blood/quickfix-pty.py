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

import pyte


spec = importlib.util.spec_from_file_location("picker_fixture", Path(__file__).with_name("picker-pty.py"))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
bracket = fixture.bracket
PIN, DOWN, UP, CANCEL = b"\x11", b"\x1b[106;5u", b"\x1b[107;5u", b"\x03"
TO_EXACT = b"\x14\x14"  # Fuzzy → Regex → Exact.


class ScrollScreen(pyte.Screen):
    # Blood moves dirty regions with DECSTBM and CSI S/T. Stock pyte handles
    # the margins, but ignores explicit scroll-up/scroll-down.
    def scroll_region(self, down, count):
        top, bottom = self.margins or (0, self.lines - 1)
        row = self.cursor.y
        self.cursor.y = top if down else bottom
        for _ in range(min(count or 1, bottom - top + 1)):
            if down:
                self.reverse_index()
            else:
                self.index()
        self.cursor.y = row

    def scroll_up(self, count=1):
        self.scroll_region(False, count)

    def scroll_down(self, count=1):
        self.scroll_region(True, count)


class ScrollStream(pyte.ByteStream):
    csi = pyte.ByteStream.csi | {"S": "scroll_up", "T": "scroll_down"}
    events = pyte.ByteStream.events | {"scroll_up", "scroll_down"}


class Pty(fixture.Pty):
    def __init__(self, *args, columns, rows, **kwargs):
        super().__init__(*args, columns=columns, rows=rows, **kwargs)
        self.screen = ScrollScreen(columns, rows)
        self.stream = ScrollStream(self.screen)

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


def status(den, path, position=None, *, dirty=False, mode="NORMAL"):
    den.status(mode, dirty=dirty, buffer=path, position=position)


def reader(den, position=None, mode="NORMAL"):
    status(den, LABEL, position, mode=mode)


def absent(den, text):
    den.wait(lambda: all(text not in row for row in den.screen.display), f"no {text!r}")


def files(den, query, total="1/4"):
    den.send(b"sf" + bracket(query))
    den.see("Git Files")
    den.see(total)


def grep(den, query, total, *, disk=False):
    den.send(b"s?" + bracket(query))
    if disk:
        den.send(b"\x04")
        den.wait(lambda: " · Disk " in " ".join(den.screen.display) and "Disk + edits" not in " ".join(den.screen.display), "disk-only grep")
    den.send(b"\r")
    den.see(total)


def quit(den):
    den.send(b":qa!\r")
    den.finish()


def inspect_and_isolate(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
        status(den, "origin.txt", "1:1")
        den.send(b":vsplit\r")
        den.see("│")
        den.send(b"j")
        status(den, "origin.txt", "2:1")
        files(den, ".txt", "3/4")
        den.send(TO_EXACT + bracket(".txt"))
        den.see("Exact · INSERT")
        den.see("3/4")
        den.send(PIN + b"dd:w! rejected.txt\r" + bracket(":qa!\r"))
        reader(den, "1:1")
        den.see("alpha.txt|1 col 1|")
        den.see("beta.txt|1 col 1|")
        row = next(i for i, line in enumerate(den.screen.display) if "alpha.txt|1 col 1|" in line)
        column = den.screen.display[row].index("alpha.txt")
        assert row >= 21 and column < 5, "Quickfix must span both editor splits"
        assert den.screen.buffer[row][column].fg == "8aadf4"
        assert den.screen.buffer[row][column].bg == "494d64"
        assert den.screen.buffer[row][column + len("alpha.txt|")].fg == "eed49f"
        assert not (root / "rejected.txt").exists()
        den.send(b"/beta\r")
        reader(den, "2:1")
        den.send(b"vlllly")
        reader(den, "2:1")
        den.send(b":w rejected.txt\r")
        den.see("Quickfix is read-only")
        assert not (root / "rejected.txt").exists()
        den.send(b"\rdd:w! rejected.txt\r" + bracket("source must not be edited"))
        status(den, "beta.txt", "1:1")
        den.see("origin.txt|1 col 1|")
        den.send(b"p")
        den.see("Bbeta.eta header")
        status(den, "beta.txt", dirty=True)
        den.send(b":e!\r")
        status(den, "beta.txt", "1:1")
        den.send(DOWN)
        reader(den, "2:1")
        den.send(b"dd")
        absent(den, "beta.txt|1 col 1|")
        reader(den, "2:1")
        den.send(UP)
        status(den, "beta.txt", "1:1")
        den.send(b"s " + TO_EXACT + bracket("Quickfix List"))
        den.see("0/2")
        den.send(CANCEL)
        status(den, "beta.txt", "1:1")
        den.send(b"]q")
        status(den, "origin.txt", "1:1")
        den.send(b"]q")
        den.see("No Quickfix entry in that direction")
        den.send(b"[Q")
        status(den, "alpha.txt", "1:1")
        quit(den)


def marks_and_tabs(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
        status(den, "origin.txt", "1:1")
        grep(den, "needle", "3/3")
        den.send(bracket("beta"))
        den.see("1/3")
        den.send(b"\t\x15" + bracket("alpha"))
        den.see("2/3")
        den.send(b"\t\t\x15")
        den.see("3 marked")
        den.see("3/3")
        den.send(bracket("beta"))
        den.see("2 hidden")
        den.send(PIN)
        reader(den, "1:1")
        rows = [line.strip() for line in den.screen.display if "|" in line and "col" in line]
        assert rows[0].endswith("alpha.txt|2 col 1| needle alpha one"), rows
        assert rows[1].endswith("alpha.txt|4 col 1| needle alpha two"), rows
        assert rows[2].endswith("beta.txt|3 col 1| needle beta"), rows
        den.send(b"j")
        reader(den, "2:1")
        den.send(b"\r")
        status(den, "alpha.txt", "4:1")
        den.send(b":tabnew beta.txt\r")
        status(den, "beta.txt", "1:1")
        absent(den, "alpha.txt|4 col 1|")
        den.send(PIN)
        den.see("No Quickfix entries in this tab")
        files(den, "beta.txt")
        den.send(PIN)
        reader(den, "1:1")
        den.see("beta.txt|1 col 1|")
        den.send(b"gt")
        status(den, "alpha.txt", "4:1")
        den.see("alpha.txt|4 col 1|")
        den.send(DOWN)
        reader(den, "2:1")
        den.resize(38, 2)
        reader(den, "2:1")
        den.send(b"iDROP" + bracket("\n:qa!\r"))
        reader(den, "2:1", mode="INSERT")
        den.send(ESC)
        reader(den, "2:1")
        den.resize(127, 32)
        den.see("alpha.txt|4 col 1|")
        den.send(b":close\r")
        status(den, "alpha.txt", "4:1")
        absent(den, "alpha.txt|4 col 1|")
        den.send(b"gt")
        reader(den, "1:1")
        den.send(b"dd")
        status(den, "beta.txt", "1:1")
        absent(den, "beta.txt|1 col 1|")
        den.send(PIN)
        den.see("No Quickfix entries in this tab")
        quit(den)


def loaded_evidence(binary, root):
    with Pty(binary, root, "alpha.txt", columns=127, rows=32) as den:
        status(den, "alpha.txt", "1:1")
        den.send(b"Onew unsaved line" + ESC)
        status(den, "alpha.txt", "1:16", dirty=True)
        grep(den, "needle alpha one", "1/1", disk=True)
        den.send(PIN)
        reader(den, "1:1")
        den.see("alpha.txt|2 col 1| needle alpha one")
        den.send(b"\r\rdd" + bracket(":qa!\r"))
        den.see("repeat the visit to confirm")
        reader(den, "1:1")
        den.see("alpha.txt|2 col 1| needle alpha one")
        den.send(b"\r")
        status(den, "alpha.txt", "3:1", dirty=True)
        den.see("alpha.txt|3 col 1| needle alpha one")
        den.send(b"O" + bracket("dirty_only unique"))
        status(den, "alpha.txt", "3:18", dirty=True, mode="INSERT")
        den.send(ESC)
        status(den, "alpha.txt", "3:17", dirty=True)
        den.send(b"sl" + bracket("dirty_only"))
        den.see("alpha.txt:3:1 dirty_only unique")
        den.send(PIN)
        reader(den, "1:1")
        den.see("alpha.txt|3 col 1| dirty_only unique")
        den.send(b"\r")
        status(den, "alpha.txt", "3:1", dirty=True)
        den.send(b"dd")
        status(den, "alpha.txt", "3:1", dirty=True)
        den.see("3 needle alpha one")
        den.send(DOWN)
        reader(den, "1:1")
        den.send(b"\r")
        den.see("no nearby exact match")
        reader(den, "1:1")
        den.send(b":qolder\r")
        reader(den, "1:1")
        den.see("alpha.txt|3 col 1| needle alpha one")
        den.send(b":qnewer\r")
        den.see("alpha.txt|3 col 1| dirty_only unique")
        den.send(b":qswap\r")
        den.see("alpha.txt|3 col 1| needle alpha one")
        quit(den)


def additional_sources(binary, root):
    beta = root / "beta.txt"
    saved = beta.read_bytes()
    beta.write_bytes(saved + b"unstaged only\n")
    try:
        with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
            status(den, "origin.txt", "1:1")
            den.send(b"sgc" + bracket("beta.txt"))
            den.see("Changed Files")
            den.see("1/4")
            den.send(PIN)
            reader(den, "1:1")
            den.see("beta.txt|1 col 1|")
            den.send(b"Q")
            status(den, "origin.txt", "1:1")
            den.send(b"sF" + bracket("alpha.txt"))
            den.see("Filesystem")
            den.see("1/4")
            den.send(PIN)
            reader(den, "1:1")
            den.see("alpha.txt|1 col 1|")
            den.send(b"\r")
            status(den, "alpha.txt", "1:1")
            den.send(b"so" + TO_EXACT + bracket("/origin.txt"))
            den.see("Recent Files")
            den.see("1/1")
            den.send(PIN)
            reader(den, "1:1")
            den.see("origin.txt|1 col 1|")
            den.send(b"q")
            status(den, "alpha.txt", "1:1")
            den.send(b":new\r")
            status(den, "[No Name]", "1:1")
            # With a scratch buffer active, file rows use absolute paths.
            den.send(b"s " + TO_EXACT + bracket("No Name"))
            den.see("1/3")
            den.send(PIN)
            den.see("No eligible local file locations to pin")
            den.send(CANCEL)
            status(den, "[No Name]", "1:1")
            den.send(b"s " + TO_EXACT + bracket("/alpha.txt"))
            den.see("Exact · INSERT")
            den.see("1/3")
            den.send(PIN)
            reader(den, "1:1")
            den.see("alpha.txt|1 col 1|")
            quit(den)
    finally:
        beta.write_bytes(saved)


def changed_disk_offer(binary, root):
    beta = root / "beta.txt"
    saved = beta.read_bytes()
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
        status(den, "origin.txt", "1:1")
        grep(den, "needle beta", "1/1")
        den.send(PIN)
        reader(den, "1:1")
        try:
            beta.write_bytes(b"new line\n" + saved)
            den.send(b"\r")
            den.see("line moved to 4")
            beta.write_bytes(b"another header\n" + saved)
            # The line has the same new coordinate, but this is not the
            # snapshot the offer established. A repeat gives a fresh offer.
            offset = len(den.output)
            den.send(b"\r")
            den.wait(lambda: b"confirm" in den.output[offset:], "fresh relocation offer")
            reader(den, "1:1")
            den.send(b"\r")
            status(den, "beta.txt", "4:1")
        finally:
            beta.write_bytes(saved)
        quit(den)


def failed_visits(binary, root):
    beta = root / "beta.txt"
    backup = root / "beta.backup"
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
        status(den, "origin.txt", "1:1")
        files(den, "beta.txt")
        den.send(PIN)
        reader(den, "1:1")
        den.send(b"\r" + CANCEL + b"dd:q!\r")
        den.see("Quickfix visit canceled")
        reader(den, "1:1")
        beta.rename(backup)
        try:
            den.send(b"\r")
            den.see("not found")
            reader(den, "1:1")
            assert not beta.exists()
            os.mkfifo(beta)
            den.send(b"\r")
            den.see("Not an identifiable regular file")
            reader(den, "1:1")
        finally:
            beta.unlink(missing_ok=True)
            backup.rename(beta)
        den.send(b"\r")
        status(den, "beta.txt", "1:1")
        quit(den)


def picked_identity(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
        status(den, "origin.txt", "1:1")
        grep(den, "needle", "3/3")
        den.send(PIN)
        reader(den, "1:1")
        den.send(b"Q")
        status(den, "origin.txt", "1:1")
        den.send(b":tabnew origin.txt\r")
        status(den, "origin.txt", "1:1")
        grep(den, "needle", "3/3")  # The same coordinates in a different list.
        den.send(PIN)
        reader(den, "1:1")
        den.send(b"Q")
        status(den, "origin.txt", "1:1")
        den.send(b"gT")
        den.see("[1*]")
        den.send(b"sq" + TO_EXACT + bracket(str(root / "alpha.txt")))
        den.see("2/3")
        den.see("Alpha bridge")  # Cold preview, not just captured hit text.
        den.send(DOWN + b"\t" + DOWN)
        den.see("1 marked")
        den.send(PIN)
        den.see("does not pin local files")
        den.send(CANCEL)
        status(den, "origin.txt", "1:1")
        # Remove the row before the selected/marked row from the reader.
        den.send(PIN)
        reader(den, "1:1")
        den.send(b"dd")
        den.see("alpha.txt|4 col 1|")
        absent(den, "alpha.txt|2 col 1|")
        den.send(b"Q")
        status(den, "origin.txt", "1:1")
        den.send(b"sr")
        den.see("1/2")
        den.see("1 marked")
        den.see("Exact · INSERT")
        den.send(b"\rdd:w! rejected.txt\r")
        status(den, "alpha.txt", "4:1")
        den.send(b"gt")
        status(den, "origin.txt", "1:1")
        den.send(b"sr")
        den.see("2/3")
        den.see("Results changed")
        den.send(ESC)
        status(den, "origin.txt", "1:1", mode="Exact · NORMAL")
        den.send(b"dd\r")  # Stale fallback may neither visit nor delete.
        den.see("2/3")
        den.send(DOWN + b"dd")
        den.see("1/2")
        den.send(CANCEL)
        status(den, "origin.txt", "1:1")
        den.send(PIN)
        reader(den)
        den.see("alpha.txt|2 col 1|")
        absent(den, "alpha.txt|4 col 1|")
        den.see("beta.txt|3 col 1|")
        quit(den)


def picked_atomic_batch(binary, root):
    with Pty(binary, root, "alpha.txt", columns=127, rows=32) as den:
        den.send(b"4Gccgone" + ESC)
        status(den, "alpha.txt", "4:4", dirty=True)
        den.send(b":e origin.txt\r")
        status(den, "origin.txt", "1:1")
        den.send(b"j")
        status(den, "origin.txt", "2:1")
        grep(den, "needle", "3/3", disk=True)
        den.send(PIN)
        reader(den, "1:1")
        den.send(b"Q")
        status(den, "origin.txt", "2:1")
        den.send(b"sq\t\t\t")
        den.see("3 marked")
        den.send(b"\rdd:w! rejected.txt\r")
        den.see("no nearby exact match")
        den.see("3 marked")
        den.send(CANCEL)
        status(den, "origin.txt", "2:1")
        den.send(b"s " + TO_EXACT + bracket(str(root / "beta.txt")))
        den.see("0/2")  # Even though the worker read beta, it wasn't enrolled.
        den.send(CANCEL)
        status(den, "origin.txt", "2:1")
        den.send(b":e alpha.txt\r")
        status(den, "alpha.txt", dirty=True)
        den.send(b"u2GOnew unsaved line" + ESC)
        status(den, "alpha.txt", "2:16", dirty=True)
        den.send(b":e origin.txt\r")
        status(den, "origin.txt", "2:1")
        den.send(b"sq\t\t\t")
        den.see("3 marked")
        den.send(b"\x16\x16dd")
        den.see("2 Quickfix lines moved; repeat the visit to confirm")
        den.see("3 marked")
        den.send(b"\x16")
        status(den, "alpha.txt", "3:1", dirty=True)
        den.see("│")
        den.wait(lambda: "beta.txt" in den.screen.display[0], "background beta enrolled")
        den.send(b"2]b")
        status(den, "beta.txt", "1:1")
        den.send(PIN)
        reader(den, "1:1")
        den.see("alpha.txt|3 col 1|")
        den.see("alpha.txt|5 col 1|")
        quit(den)


def picked_cramped_split(binary, root):
    with Pty(binary, root, "origin.txt", columns=127, rows=32) as den:
        status(den, "origin.txt", "1:1")
        den.send(b":split\r:split\r:split\r")
        den.see("────")
        grep(den, "needle", "3/3")
        den.send(PIN)
        reader(den, "1:1")
        den.send(UP)
        status(den, "origin.txt", "1:1")
        den.send(b"sq" + TO_EXACT + bracket(str(root / "beta.txt")))
        den.see("1/3")
        den.resize(127, 11)
        den.see("1/3")
        den.send(b"\x13dd:w! rejected.txt\r")
        den.see("Not enough room for the pane layout")
        den.resize(127, 32)
        den.see("1/3")
        den.send(b"\x13")
        status(den, "beta.txt", "3:1")
        den.send(UP)
        status(den, "origin.txt", "1:1")
        quit(den)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.resolve()
    git, rg = shutil.which("git"), shutil.which("rg")
    if not git or not rg:
        parser.error("Git and ripgrep are required")
    with tempfile.TemporaryDirectory(prefix="den-quickfix-pty-") as temp:
        for case in (inspect_and_isolate, marks_and_tabs, loaded_evidence, additional_sources,
                     changed_disk_offer, failed_visits, picked_identity, picked_atomic_batch, picked_cramped_split):
            parent = Path(temp) / case.__name__
            with fixture.case_environment(parent, git, rg):
                os.environ["DEN_LSP"] = "off"
                root = parent / "checkout"
                before = project(root)
                case(binary, root)
                assert {name: (root / name).read_bytes() for name in before} == before, case.__name__
                assert not (root / "rejected.txt").exists()
    print("Blood Quickfix PTY passed")


if __name__ == "__main__":
    main()
