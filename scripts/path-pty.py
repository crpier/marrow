#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Compose paths through Den's real tty; only a fake Roam peer can receive them."""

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


def absence(den, text, *, seconds=0.25):
    until = time.monotonic() + seconds
    while True:
        assert all(text not in row for row in den.screen.display), den.screen.display
        if time.monotonic() >= until:
            return
        den.read(0.025)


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
        with pi.start(binary, root, str(file), columns=max(150, len(str(work)) + 70), rows=26) as den:
            den.see('open ""')
            den.send(b"$i./sub")
            den.see(FOLDER + "/")
            den.send(b"\t" + "caf".encode())
            den.see(LOCAL)
            den.send(b"\t" + ESC)
            den.see(f'open "./{FOLDER}/{LOCAL}"')
            den.status("NORMAL", dirty=True, buffer="origin.txt")
            assert file.read_bytes() == original
            den.send(b"u")
            den.see('open ""')
            den.status("NORMAL", dirty=False, buffer="origin.txt")

            den.send(b"ohttps://example.test/?p=[" + (str(work) + "/par").encode())
            den.see("https://example.test/?p=[")
            absence(den, "Completion ·")
            den.send(ESC + b"osource/pla")
            den.see("source/pla")
            absence(den, "Completion ·")
            den.send(ESC + b"o./pla")
            den.see("plain-private-0e91.txt")
            assert all("0e91-decoy" not in row for row in den.screen.display)
            den.send(b"\x05i")  # Keep the menu dismissed while refining the same segment.
            den.see("./plai")
            absence(den, "Completion ·")
            den.send(EXPLICIT)
            den.see("plain-private-0e91.txt")
            den.send(ESC + b"o../par")
            den.see("parent-private-615d.txt")
            den.send(b"\t" + ESC)
            den.see("../parent-private-615d.txt")

            den.send(b"o" + (str(work) + "/par").encode())
            den.see("Completion · Tab: accept")
            den.send(b"\t" + ESC)
            den.see(str(work / "parent-private-615d.txt"))
            pi.command(den, "qa!")
            den.finish()
        assert file.read_bytes() == original
        privacy(root, LOCAL, "plain-private-0e91", "parent-private-615d")

        with pi.start(binary, root) as den:
            den.send(b"i./par")
            den.see("parent-private-615d.txt")
            den.send(b"\t" + ESC)
            den.see("./parent-private-615d.txt")
            den.send(b"u")
            den.status("NORMAL", dirty=False)
            # Ex uses the same worker but must not execute a Tab acceptance.
            den.send(b":e par")
            den.see("e parent-private-615d.txt")
            den.send(b"\t")
            den.see(":e parent-private-615d.txt")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False)
            pi.command(den, "qa!")
            den.finish()
        privacy(root, "parent-private-615d")


def document_picker(binary, parent, git, rg):
    with pi.case(parent, "document-path-picker", override=None, node=False) as root, tools(root, git, rg):
        work = root / "work"
        source = work / "origin.txt"
        source.write_bytes(b"()\r\n")
        pick = work / "hidden-contents-private-7f6a.txt"
        pick.write_bytes(b"\x00\xff not a text document")
        for chord in (b"sf", b":files\r", b"sF", b"sgc"):
            with pi.start(binary, root, source.name) as den:
                den.see("()")
                den.send(b"l" + chord + b"hidden-contents")
                den.see(pick.name)
                den.see(PICKER)
                den.send(MARK + CTRL_Y)
                den.see("Clear marks before inserting a path")
                den.send(b"\x1a" + CTRL_Y)
                den.see(f"(./{pick.name})")
                den.status("NORMAL", dirty=True, buffer="origin.txt")
                den.send(b"u")
                den.status("NORMAL", dirty=False, buffer="origin.txt")
                den.send(b"sFhidden-contents")
                den.see(pick.name)
                den.send(b"\x03" + CTRL_Y)
                den.status("NORMAL", dirty=False, buffer="origin.txt")
                pi.command(den, "qa!")
                den.finish()
            assert source.read_bytes() == b"()\r\n"
            assert pick.read_bytes() == b"\x00\xff not a text document"
        privacy(root, pick.name)

        # Recent Files uses already-recorded visits, not a path scan.
        other = work / "other.txt"
        other.write_text("other text\n")
        with pi.start(binary, root, source.name, columns=195) as den:
            den.see("()")
            pi.command(den, f"e {other.name}")
            den.see("other text")
            den.send(b"soorigin.txt")
            den.see("Recent Files")
            den.see("/origin.txt")
            den.send(CTRL_Y)
            den.see("./origin.txtother text")
            den.status("NORMAL", dirty=True, buffer=other.name)
            den.send(b"u")
            den.status("NORMAL", dirty=False, buffer=other.name)
            pi.command(den, "qa!")
            den.finish()

        markdown = work / "readme.md"
        markdown.write_text("# Read-only heading\n\nprivate Markdown line\n")
        with pi.start(binary, root, markdown.name) as den:
            pi.command(den, "render")
            den.see("[Rendered] [-]")
            den.send(b"sfhidden-contents")
            den.see(pick.name)
            den.send(CTRL_Y)
            den.see("Rendered Markdown is read-only")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="[Rendered]")
            pi.command(den, "qa!")
            den.finish()


def attachment(root):
    work = root / "work"
    checkout = root / "effective-checkout"
    (checkout / FOLDER).mkdir(parents=True)
    (checkout / FOLDER / LOCAL).write_text("Pi-only matching path")
    (checkout / TARGET).write_text("wrong duplicate if Den inserted a relative spelling")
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
        with pi.start(binary, root, "--agent", columns=205, rows=34) as den:
            den.see("running @main")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert pi.actions(den, root, 1) == [pi.op(root)]
            den.send(b'iTry "./sub')
            den.see(FOLDER + "/")
            den.send(b"\tcaf")
            den.see(LOCAL)
            assert all("wrong-root-decoy" not in row for row in den.screen.display)
            den.send(b'\t"' + ESC)
            den.see(f'Try "./{FOLDER}/{LOCAL}"')
            den.send(b"u")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")

            den.send(b"iCompare\r" + ESC)
            den.send(b":files\rduplicate-private")
            den.see(TARGET)
            den.see(PICKER)
            den.send(b"\r")
            den.see("without opening the file")
            den.send(MARK + CTRL_Y)
            den.see("Clear marks before inserting a path")
            # The entire burst belongs to the picker, even after it stages
            # insertion. Repeats and Ctrl-g must not send, steer or stop.
            den.send(b"\x1a" + CTRL_Y + CTRL_Y + pi.REPEAT_SEND + b"\x07")
            den.see(str(work / TARGET))
            assert pi.wire(root) == [pi.op(root)]
            den.send(b"u")
            den.wait(lambda: all(TARGET not in row for row in den.screen.display), "insertion undo")
            for chord in (b"sF", b"sgc"):
                den.send(chord + b"duplicate-private")
                den.see(TARGET)
                den.send(b"\x03" + CTRL_Y)
                den.status("NORMAL", dirty=False, buffer="Pi prompt")
                den.see("8 B draft")
                assert pi.wire(root) == [pi.op(root)]

            # Insert the cross-checkout file again, then complete a relative
            # file whose only matching name is in Pi's effective checkout.
            den.send(b"sfduplicate-private")
            den.see(TARGET)
            den.send(CTRL_Y)
            den.see(str(work / TARGET))
            den.send(b'A\rTry "./sub')
            den.see(FOLDER + "/")
            den.send(b"\tcaf")
            den.see(LOCAL)
            den.send(b'\t"' + ESC)
            den.see(f'Try "./{FOLDER}/{LOCAL}"')
            assert pi.wire(root) == [pi.op(root)]
            den.send(CTRL_Y)
            requests = pi.actions(den, root, 2)
            expected = f'Compare\n{work / TARGET}\nTry "./{FOLDER}/{LOCAL}"'
            assert requests[1] == {"type": "send", "id": 1, "text": expected, "whenBusy": "followUp"}, requests
            assert (checkout / TARGET).read_text().startswith("wrong duplicate")
            den.see("Waiting for receipt")
            den.send(b"sf")
            den.see("no pending receipt")
            assert pi.wire(root) == requests
            pi.receipt(root, 1)
            den.see("Accepted by Roam")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            pi.command(den, "files")
            den.see("need a verified Pi checkout")
            assert pi.wire(root) == requests
            pi.command(den, "qa!")
            den.finish()
        pi.reaped(den, root)
        privacy(root, TARGET, LOCAL, FOLDER)


def stale_attachment(binary, parent, git, rg):
    with pi.case(parent, "stale-path-owner") as root, tools(root, git, rg):
        work, _ = attachment(root)
        with pi.start(binary, root, "--agent", columns=205, rows=30) as den:
            den.see("running @main")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"sfduplicate-private")
            den.see(TARGET)
            pid = next(row["pid"] for row in pi.wire(root, meta=True) if row.get("type") == "open")
            os.kill(pid, signal.SIGTERM)
            # Give the bounded poll loop time to observe the child exit while
            # the picker, not the draft, owns input.
            den.see("Pi Roam disconnected")
            den.send(CTRL_Y)
            den.see("attachment changed; reopen the picker")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            absence(den, str(work / TARGET))
            den.send(b"i./sub")
            den.see("./sub")
            absence(den, FOLDER)
            den.send(ESC)
            assert pi.wire(root) == [pi.op(root)]
            pi.command(den, "qa!")
            den.finish()
        pi.reaped(den, root)
        privacy(root, TARGET, LOCAL, FOLDER)


if __name__ == "__main__":
    assert os.environ.get("TMPDIR"), "run with a private TMPDIR"
    binary = str(Path(sys.argv[1]).resolve())
    git, rg = shutil.which("git"), shutil.which("rg")
    assert git and rg, "fixture needs local git and rg"
    tests = ((document_completion, ()), (document_picker, (git, rg)),
             (pi_compose, (git, rg)), (stale_attachment, (git, rg)))
    with tempfile.TemporaryDirectory(prefix="den-compose-pty.") as temporary:
        parent = Path(temporary).resolve()
        for test, tools_for_test in tests:
            test(binary, parent, *tools_for_test)
            print(f"Path PTY: {test.__name__} passed", flush=True)
