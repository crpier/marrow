#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Compose paths through Marrow's real tty; only a fake Roam peer can receive them."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("pi_fixture", Path(__file__).with_name("pi-pty.py"))
pi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi)

ESC = b"\x1b[27u"
EXPLICIT = b"\x1b[32;5u"
CTRL_Y = b"\x19"
MARK = b"\t"
FOLDER = "subdir-private-11ee"
LOCAL = "café secret-6a89.txt"
TARGET = "duplicate-private-40fa.txt"
PICKER = "Insert path · Ctrl-y"


def absence(marrow, text, *, seconds=0.25):
    until = time.monotonic() + seconds
    while True:
        assert all(text not in row for row in marrow.screen.display), marrow.screen.display
        if time.monotonic() >= until:
            return
        marrow.read(0.025)


def tools(root, git, rg):
    for name, executable in (("git", git), ("rg", rg)):
        (root / "bin" / name).symlink_to(executable)
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_CEILING_DIRECTORIES=str(root))
    subprocess.run([git, "-c", "init.templateDir=", "init", "-q"],
                   cwd=root / "work", env=env, check=True)
    return patch.dict(os.environ, env, clear=True)


def privacy(root, *needles):
    for name in ("home", "config", "state", "cache", "data", "runtime", "tmp"):
        for path in (root / name).rglob("*"):
            if path.is_file():
                content = path.read_bytes()
                for needle in needles:
                    assert needle.encode() not in content, (path, needle)


def document_completion(binary, parent):
    with pi.case(parent, "document-paths", override=None, node=False) as root:
        work = root / "work"
        source = work / "source"
        folder = source / FOLDER
        folder.mkdir(parents=True)
        (folder / LOCAL).write_text("not document contents")
        (source / "plain-private-0e91.txt").write_bytes(b"plain")
        (work / "parent-private-615d.txt").write_bytes(b"parent")
        (work / "plain-private-0e91-decoy.txt").write_bytes(b"wrong root")
        original = b'open ""\r\n'
        file = source / "origin.txt"
        file.write_bytes(original)
        with pi.start(binary, root, str(file), columns=max(150, len(str(work)) + 70), rows=26) as marrow:
            marrow.see('open ""')
            marrow.send(b"$i./sub")
            marrow.see(FOLDER + "/")
            marrow.send(b"\t" + "caf".encode())
            marrow.see(LOCAL)
            marrow.send(b"\t" + ESC)
            marrow.see(f'open "./{FOLDER}/{LOCAL}"')
            marrow.status("NORMAL", dirty=True, buffer="origin.txt")
            assert file.read_bytes() == original
            marrow.send(b"u")
            marrow.see('open ""')
            marrow.status("NORMAL", dirty=False, buffer="origin.txt")

            marrow.send(b"ohttps://example.test/?p=[" + (str(work) + "/par").encode())
            marrow.see("https://example.test/?p=[")
            absence(marrow, "Completion ·")
            marrow.send(ESC + b"osource/pla")
            marrow.see("source/pla")
            absence(marrow, "Completion ·")
            marrow.send(ESC + b"o./pla")
            marrow.see("plain-private-0e91.txt")
            assert all("0e91-decoy" not in row for row in marrow.screen.display)
            marrow.send(b"\x05i")  # Keep the menu dismissed while refining the same segment.
            marrow.see("./plai")
            absence(marrow, "Completion ·")
            marrow.send(EXPLICIT)
            marrow.see("plain-private-0e91.txt")
            marrow.send(ESC + b"o../par")
            marrow.see("parent-private-615d.txt")
            marrow.send(b"\t" + ESC)
            marrow.see("../parent-private-615d.txt")

            marrow.send(b"o" + (str(work) + "/par").encode())
            marrow.see("Completion · Tab: accept")
            marrow.send(b"\t" + ESC)
            marrow.see(str(work / "parent-private-615d.txt"))
            pi.command(marrow, "qa!")
            marrow.finish()
        assert file.read_bytes() == original
        privacy(root, LOCAL, "plain-private-0e91", "parent-private-615d")

        with pi.start(binary, root) as marrow:
            marrow.send(b"i./par")
            marrow.see("parent-private-615d.txt")
            marrow.send(b"\t" + ESC)
            marrow.see("./parent-private-615d.txt")
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False)
            # Ex uses the same worker but must not execute a Tab acceptance.
            marrow.send(b":e par")
            marrow.see("e parent-private-615d.txt")
            marrow.send(b"\t")
            marrow.see(":e parent-private-615d.txt")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False)
            pi.command(marrow, "qa!")
            marrow.finish()
        privacy(root, "parent-private-615d")


def document_picker(binary, parent, git, rg):
    with pi.case(parent, "document-path-picker", override=None, node=False) as root, tools(root, git, rg):
        work = root / "work"
        source = work / "origin.txt"
        source.write_bytes(b"()\r\n")
        pick = work / "hidden-contents-private-7f6a.txt"
        pick.write_bytes(b"\x00\xff not a text document")
        for chord in (b"sf", b":files\r", b"sF", b"sgc"):
            with pi.start(binary, root, source.name) as marrow:
                marrow.see("()")
                marrow.send(b"l" + chord + b"hidden-contents")
                marrow.see(pick.name)
                marrow.see(PICKER)
                marrow.send(MARK + CTRL_Y)
                marrow.see("Clear marks before inserting a path")
                marrow.send(b"\x1a" + CTRL_Y)
                marrow.see(f"(./{pick.name})")
                marrow.status("NORMAL", dirty=True, buffer="origin.txt")
                marrow.send(b"u")
                marrow.status("NORMAL", dirty=False, buffer="origin.txt")
                marrow.send(b"sFhidden-contents")
                marrow.see(pick.name)
                marrow.send(b"\x03" + CTRL_Y)
                marrow.status("NORMAL", dirty=False, buffer="origin.txt")
                pi.command(marrow, "qa!")
                marrow.finish()
            assert source.read_bytes() == b"()\r\n"
            assert pick.read_bytes() == b"\x00\xff not a text document"
        privacy(root, pick.name)

        # Recent Files uses already-recorded visits, not a path scan.
        other = work / "other.txt"
        other.write_text("other text\n")
        with pi.start(binary, root, source.name, columns=195) as marrow:
            marrow.see("()")
            pi.command(marrow, f"e {other.name}")
            marrow.see("other text")
            marrow.send(b"soorigin.txt")
            marrow.see("Recent Files")
            marrow.see("/origin.txt")
            marrow.send(CTRL_Y)
            marrow.see("./origin.txtother text")
            marrow.status("NORMAL", dirty=True, buffer=other.name)
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False, buffer=other.name)
            pi.command(marrow, "qa!")
            marrow.finish()

        markdown = work / "readme.md"
        markdown.write_text("# Read-only heading\n\nprivate Markdown line\n")
        with pi.start(binary, root, markdown.name) as marrow:
            pi.command(marrow, "render")
            marrow.see("[Rendered] [-]")
            marrow.send(b"sfhidden-contents")
            marrow.see(pick.name)
            marrow.send(CTRL_Y)
            marrow.see("Rendered Markdown is read-only")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
            pi.command(marrow, "qa!")
            marrow.finish()


def attachment(root):
    work = root / "work"
    checkout = root / "effective-checkout"
    (checkout / FOLDER).mkdir(parents=True)
    (checkout / FOLDER / LOCAL).write_text("Pi-only matching path")
    (checkout / TARGET).write_text("wrong duplicate if Marrow inserted a relative spelling")
    (work / TARGET).write_bytes(b"\x00\xff contents not an agent draft")
    (work / FOLDER).mkdir()
    (work / FOLDER / "café wrong-root-decoy.txt").write_text("wrong completion root")
    (root / "list.json").write_text(json.dumps([
        {"id": pi.TICKET, "name": "Private fixture", "directory": str(checkout)},
    ]))
    return work, checkout


def pi_compose(binary, parent, git, rg):
    with pi.case(parent, "pi-compose") as root, tools(root, git, rg):
        work, checkout = attachment(root)
        with pi.start(binary, root, "--agent", columns=205, rows=34) as marrow:
            marrow.see("running @main")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert pi.actions(marrow, root, 1) == [pi.op(root)]
            marrow.send(b'iTry "./sub')
            marrow.see(FOLDER + "/")
            marrow.send(b"\tcaf")
            marrow.see(LOCAL)
            assert all("wrong-root-decoy" not in row for row in marrow.screen.display)
            marrow.send(b'\t"' + ESC)
            marrow.see(f'Try "./{FOLDER}/{LOCAL}"')
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")

            marrow.send(b"iCompare\r" + ESC)
            marrow.send(b":files\rduplicate-private")
            marrow.see(TARGET)
            marrow.see(PICKER)
            marrow.send(b"\r")
            marrow.see("without opening the file")
            marrow.send(MARK + CTRL_Y)
            marrow.see("Clear marks before inserting a path")
            # The entire burst belongs to the picker, even after it stages
            # insertion. Repeats and Ctrl-g must not send, steer or stop.
            marrow.send(b"\x1a" + CTRL_Y + CTRL_Y + pi.REPEAT_SEND + b"\x07")
            marrow.see(str(work / TARGET))
            assert pi.wire(root) == [pi.op(root)]
            marrow.send(b"u")
            marrow.wait(lambda: all(TARGET not in row for row in marrow.screen.display), "insertion undo")
            for chord in (b"sF", b"sgc"):
                marrow.send(chord + b"duplicate-private")
                marrow.see(TARGET)
                marrow.send(b"\x03" + CTRL_Y)
                marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
                marrow.see("8 B draft")
                assert pi.wire(root) == [pi.op(root)]

            # Insert the cross-checkout file again, then complete a relative
            # file whose only matching name is in Pi's effective checkout.
            marrow.send(b"sfduplicate-private")
            marrow.see(TARGET)
            marrow.send(CTRL_Y)
            marrow.see(str(work / TARGET))
            marrow.send(b'A\rTry "./sub')
            marrow.see(FOLDER + "/")
            marrow.send(b"\tcaf")
            marrow.see(LOCAL)
            marrow.send(b'\t"' + ESC)
            marrow.see(f'Try "./{FOLDER}/{LOCAL}"')
            assert pi.wire(root) == [pi.op(root)]
            marrow.send(CTRL_Y)
            requests = pi.actions(marrow, root, 2)
            expected = f'Compare\n{work / TARGET}\nTry "./{FOLDER}/{LOCAL}"'
            assert requests[1] == {"type": "send", "id": 1, "text": expected, "whenBusy": "followUp"}, requests
            assert (checkout / TARGET).read_text().startswith("wrong duplicate")
            marrow.see("Waiting for receipt")
            marrow.send(b"sf")
            marrow.see("no pending receipt")
            assert pi.wire(root) == requests
            pi.receipt(root, 1)
            marrow.see("Accepted by Roam")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            pi.command(marrow, "files")
            marrow.see("need a verified Pi checkout")
            assert pi.wire(root) == requests
            pi.command(marrow, "qa!")
            marrow.finish()
        pi.reaped(marrow, root)
        privacy(root, TARGET, LOCAL, FOLDER)


def stale_attachment(binary, parent, git, rg):
    with pi.case(parent, "stale-path-owner") as root, tools(root, git, rg):
        work, _ = attachment(root)
        with pi.start(binary, root, "--agent", columns=205, rows=30) as marrow:
            marrow.see("running @main")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"sfduplicate-private")
            marrow.see(TARGET)
            pid = next(row["pid"] for row in pi.wire(root, meta=True) if row.get("type") == "open")
            os.kill(pid, signal.SIGTERM)
            # Give the bounded poll loop time to observe the child exit while
            # the picker, not the draft, owns input.
            marrow.see("Pi Roam disconnected")
            marrow.send(CTRL_Y)
            marrow.see("attachment changed; reopen the picker")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            absence(marrow, str(work / TARGET))
            marrow.send(b"i./sub")
            marrow.see("./sub")
            absence(marrow, FOLDER)
            marrow.send(ESC)
            assert pi.wire(root) == [pi.op(root)]
            pi.command(marrow, "qa!")
            marrow.finish()
        pi.reaped(marrow, root)
        privacy(root, TARGET, LOCAL, FOLDER)


if __name__ == "__main__":
    assert os.environ.get("TMPDIR"), "run with a private TMPDIR"
    binary = str(Path(sys.argv[1]).resolve())
    git, rg = shutil.which("git"), shutil.which("rg")
    assert git and rg, "fixture needs local git and rg"
    tests = ((document_completion, ()), (document_picker, (git, rg)),
             (pi_compose, (git, rg)), (stale_attachment, (git, rg)))
    with tempfile.TemporaryDirectory(prefix="marrow-compose-pty.") as temporary:
        parent = Path(temporary).resolve()
        for test, tools_for_test in tests:
            test(binary, parent, *tools_for_test)
            print(f"Path PTY: {test.__name__} passed", flush=True)
