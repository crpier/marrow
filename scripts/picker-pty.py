#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise the Blood picker through the real terminal input/parser and PTY."""

import argparse
from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
pty_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty_module)
Pty = pty_module.Pty

ESC = b"\x1b"
CANCEL = b"\x03"
TOOL_WAIT = 8  # Project children have a five-second budget, plus PTY/CI slack.


def executable(path, text):
    path.write_text(text)
    path.chmod(0o700)


@contextmanager
def case_environment(root, git, rg):
    root.mkdir(mode=0o700)
    dirs = {"HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_STATE_HOME": "state",
            "XDG_DATA_HOME": "data", "XDG_CACHE_HOME": "cache", "XDG_RUNTIME_DIR": "runtime",
            "TMPDIR": "tmp"}
    for directory in [*dirs.values(), "bin"]:
        (root / directory).mkdir(mode=0o700)
    env = {key: str(root / directory) for key, directory in dirs.items()}
    env.update(PATH=f"{root / 'bin'}{os.pathsep}{os.defpath}", LANG="C.UTF-8",
               XDG_CONFIG_DIRS=env["XDG_CONFIG_HOME"], XDG_DATA_DIRS=env["XDG_DATA_HOME"])
    # Den strips inherited GIT_* overrides. Reapply these for fixture commands
    # at the exec boundary so even the real Git sees no host config/transports.
    executable(root / "bin/git", "#!/bin/sh\n"
               "export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ALLOW_PROTOCOL=''\n"
               f"export GIT_CEILING_DIRECTORIES={shlex.quote(str(root))}\n"
               f'exec {shlex.quote(git)} "$@"\n')
    (root / "bin/rg").symlink_to(rg)
    with patch.dict(os.environ, env, clear=True):
        yield


def init(root):
    root.mkdir()
    subprocess.run(["git", "init", "--template=", "-q", root], check=True, timeout=5)
    (root / "origin.txt").write_text("needle start\nORIGIN STAYS\nlast original\n")
    (root / "alpha.txt").write_text("ALPHA PREVIEW\nneedle alpha\nthird alpha\n")
    (root / "beta.txt").write_text("BETA PREVIEW\nother\nneedle beta\n")
    (root / "needles.txt").write_text("needle_suffix\nNEEDLE\n")
    (root / ".gitignore").write_text("ignored.txt\n")
    (root / "ignored.txt").write_text("should never appear: needle\n")
    subprocess.run(["git", "-C", root, "add", "--", "origin.txt", "alpha.txt"], check=True, timeout=5)


def bracket(text):
    return b"\x1b[200~" + text.encode() + b"\x1b[201~"


def status(den, mode, path, position=None):
    den.status(mode, dirty=False, buffer=path, position=position)


def quit(den):
    den.send(b":qa\r")
    den.finish()


def git_and_modal(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b"jl:files\r")
        den.see("Git Files")
        den.see("5/5")  # Tracked and untracked paths, never the ignored hit.
        assert not any("ignored.txt" in row[:66] for row in den.screen.display)
        den.send(bracket("alpha.txt"))
        den.see("ALPHA PREVIEW")
        den.see("1/5")
        assert "Fuzzy · INSERT" in den.screen.display[-1]
        den.send(b"\x14alpha.*txt")
        den.wait(lambda: "Regex · INSERT" in den.screen.display[-1], "Regex insert mode")
        den.send(b"\x14beta.txt")
        den.see("BETA PREVIEW")
        den.send(b"\x14")
        den.see("ALPHA PREVIEW")
        den.send(ESC)
        den.wait(lambda: "Fuzzy · NORMAL" in den.screen.display[-1], "picker normal mode")
        den.send(ESC)
        status(den, "NORMAL", "origin.txt", "2:2")
        den.send(b"sr")
        den.see("ALPHA PREVIEW")
        den.see("1/5")
        den.resize(78, 26)
        den.wait(lambda: den.screen.columns == 78 and len(den.screen.display) == 26 and
                 any("ALPHA PREVIEW" in row for row in den.screen.display), "stacked preview")
        # Destructive same-burst tail must not edit either file or quit.
        den.send(b"\rdd:wq\r" + b"x" * 10_000)
        status(den, "NORMAL", "alpha.txt", "1:1")
        assert (root / "alpha.txt").read_text().startswith("ALPHA PREVIEW")
        den.send(b"sf" + bracket("beta.txt"))
        den.see("BETA PREVIEW")
        den.send(b"\x19")
        den.status("NORMAL", dirty=True, buffer="alpha.txt")
        den.see("./beta.txtALPHA PREVIEW")
        assert (root / "alpha.txt").read_text().startswith("ALPHA PREVIEW")
        den.send(b"u")
        status(den, "NORMAL", "alpha.txt", "1:1")
        quit(den)


def marks_and_split(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b"sf" + bracket("alpha.txt"))
        den.see("ALPHA PREVIEW")
        den.send(b"\t\x15" + bracket("beta.txt"))
        den.see("1 marked · 1 hidden")
        den.see("BETA PREVIEW")
        den.send(b"\t")
        den.see("2 marked")
        # Removing one mark's target must fail the ENTIRE batch, including alpha.
        renamed = root / "beta.away"
        (root / "beta.txt").rename(renamed)
        try:
            den.send(b"\x16dd")
            den.see("Picker file:")
            den.see("2 marked")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"s ")
            den.see("Open Buffers")
            den.see("1/1")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
        finally:
            renamed.rename(root / "beta.txt")
        den.send(b"sf" + bracket("alpha.txt"))
        den.see("ALPHA PREVIEW")
        den.send(b"\t\x15" + bracket("beta.txt") + b"\t\x16")
        status(den, "NORMAL", "alpha.txt", "1:1")
        assert any("ORIGIN STAYS" in row and "│" in row for row in den.screen.display)
        den.send(b"]b")
        status(den, "NORMAL", "beta.txt", "1:1")
        quit(den)


def invalid_name_atomic(binary, root):
    # The raw path is a valid Git candidate and bounded preview, but Den's
    # current Store only opens UTF-8 paths. This failure occurs after staging
    # the different, valid first file, not just during read preflight.
    raw_name = os.fsencode(root) + b"/bad-\xff.txt"
    with open(raw_name, "wb") as raw:
        raw.write(b"RAW PATH PREVIEW\n")
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b"sf" + bracket("alpha.txt"))
        den.see("ALPHA PREVIEW")
        den.send(b"\t\x15" + bracket("bad-"))
        den.see("RAW PATH PREVIEW")
        den.send(b"\t\r")
        den.see("File names must be UTF-8")
        den.see("2 marked")
        den.send(CANCEL)
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b"s ")
        den.see("1/1")
        den.send(CANCEL)
        status(den, "NORMAL", "origin.txt", "1:1")
        quit(den)


def grep_and_tabs(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b"s?" + bracket("needle") + b"\r")
        den.see("3/3")
        den.send(bracket("beta.txt"))
        den.see("1/3")
        den.send(b"\x13")
        status(den, "NORMAL", "beta.txt", "3:1")
        den.send(b":tabnew alpha.txt\r")
        status(den, "NORMAL", "alpha.txt", "1:1")
        den.send(b":buffers\r" + bracket("beta.txt"))
        den.see("1/3")
        den.send(b"\x0f")
        status(den, "NORMAL", "beta.txt", "3:1")
        assert "[2]" in den.screen.display[0] or "[1]" in den.screen.display[0]
        den.send(b"sl" + bracket("need.e"))
        den.see("Live Grep · Regex")
        den.see("Smart · 5")  # The suffix line and uppercase match are also eligible.
        den.send(CANCEL)
        status(den, "NORMAL", "beta.txt", "3:1")
        den.send(b"sW" + bracket("need.e"))
        den.see("Live Grep · Whole Word")
        den.see("Smart · 4")
        den.send(CANCEL)
        status(den, "NORMAL", "beta.txt", "3:1")
        den.send(b"sr")
        den.see("Live Grep · Whole Word")
        den.see("Smart · 4")
        den.send(CANCEL)
        status(den, "NORMAL", "beta.txt", "3:1")
        den.send(b"s/" + bracket("needle_suffix") + b"\r")
        den.see("1/1")
        den.see("needle_suffix")
        den.send(b"\r")
        status(den, "NORMAL", "needles.txt", "1:1")
        # Whole-word at the caret finds only the suffix word, not substrings.
        den.send(b"sw")
        den.see("1/1")
        den.send(CANCEL)
        status(den, "NORMAL", "needles.txt", "1:1")
        den.send(b"ciwLIVE_OVERLAY\x1b")
        den.status("NORMAL", dirty=True, buffer="needles.txt")
        den.send(b"s/" + bracket("LIVE_OVERLAY") + b"\r")
        den.see("1/1")
        den.see("LIVE_OVERLAY")
        den.send(b"\x04")  # Disk-only re-run cannot see the unsaved line.
        den.see("0/0")
        den.send(CANCEL)
        den.status("NORMAL", dirty=True, buffer="needles.txt")
        den.send(b"u")
        status(den, "NORMAL", "needles.txt", "1:1")
        assert (root / "needles.txt").read_text().startswith("needle_suffix")
        quit(den)


def fallback_and_root(binary, root):
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "outside.txt").write_text("OUTSIDE\n")
    (outside / ".hidden.txt").write_text("FALLBACK PREVIEW\n")
    with Pty(binary, outside, "outside.txt", columns=132, rows=32) as den:
        status(den, "NORMAL", "outside.txt", "1:1")
        den.send(b"sf")
        den.see("Ctrl-f filesystem")
        den.see("No Git worktree")
        assert not any(".hidden.txt" in row for row in den.screen.display)
        den.send(bracket(".hidden") + b"\x06")
        den.see("Filesystem")
        den.see("FALLBACK PREVIEW")
        den.send(CANCEL)
        status(den, "NORMAL", "outside.txt", "1:1")
        # Running from a different directory must follow the now-focused file.
        den.send(f":e {root / 'origin.txt'}\r".encode())
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b"sf" + bracket("beta.txt"))
        den.see("BETA PREVIEW")
        den.send(CANCEL)
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(f":project {outside}\r".encode())
        den.see("[pin:")
        den.send(b"sF" + bracket(".hidden"))
        den.see("FALLBACK PREVIEW")
        den.send(CANCEL)
        status(den, "NORMAL", "origin.txt", "1:1")
        den.send(b":project!\r")
        den.see("Project scope follows")
        quit(den)


@contextmanager
def blocked_tool(root, tool, arg, *, output=None, close_output=False):
    real_tool = shutil.which(tool)
    assert real_tool is not None
    helpers = root.parent / f"held-{tool}"
    helpers.mkdir()
    gate = helpers / "release"
    started = helpers / "pid"
    script = helpers / "hold.py"
    one_shot = " and not started.exists()" if output is not None else ""
    close = "    os.close(1)\n    os.close(2)\n" if close_output else ""
    answer = "" if output is None else f"    sys.stdout.buffer.write({output!r})\n    sys.exit(0)\n"
    script.write_text("import os, sys, time\nfrom pathlib import Path\n"
                      f"started = Path({str(started)!r})\n"
                      f"if {arg!r} in sys.argv[1:]{one_shot}:\n"
                      f"{close}    tmp = started.with_suffix('.tmp')\n"
                      "    tmp.write_text(str(os.getpid()))\n"
                      "    tmp.replace(started)\n"
                      "    until = time.monotonic() + 20\n"
                      f"    while not Path({str(gate)!r}).exists():\n"
                      "        if time.monotonic() >= until: sys.exit(71)\n"
                      "        time.sleep(0.01)\n"
                      f"{answer}os.execv({real_tool!r}, [{real_tool!r}, *sys.argv[1:]])\n")
    executable(helpers / tool, "#!/bin/sh\n"
               f'exec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n')
    with patch.dict(os.environ, PATH=f"{helpers}{os.pathsep}{os.environ['PATH']}"):
        try:
            yield gate, started
        finally:
            gate.touch()  # No orphaned fixture waiting for release after an assertion.


def discovered_after_resize(binary, root):
    with blocked_tool(root, "git", "ls-files") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"sf" + bracket("alpha.txt") + b"\x13")
            den.wait(started.exists, "held Git discovery")
            den.see("Opening when ready")
            # Resize before releasing the real git command. Rows still fit, a
            # new below split (with an extra buffer row) does not.
            den.resize(78, 4)
            den.wait(lambda: "Fuzzy" in den.screen.display[-1], "picker after resize")
            gate.touch()
            den.see("Not enough room")
            den.resize(132, 32)
            den.see("ALPHA PREVIEW")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"s ")
            den.see("1/1")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            gate.unlink()
            started.unlink()
            den.send(b"sf" + bracket("beta.txt"))
            den.wait(started.exists, "second held Git discovery")
            # Escape/Ctrl-c must not wait for Git or let its late reply reopen UI.
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            gate.touch()
            den.send(b"s ")
            den.see("Open Buffers")
            den.see("1/1")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            quit(den)


def see_bounded(den, text):
    deadline = time.monotonic() + TOOL_WAIT
    while not any(text in row for row in den.screen.display):
        assert den.child.poll() is None and time.monotonic() < deadline, (
            f"no {text!r} before deadline: {den.screen.display!r}", den.output[-512:])
        den.read()


def assert_reaped(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f"picker child {pid} was not reaped")


def scope_rejected(binary, root):
    with blocked_tool(root, "git", "rev-parse", output=b"not-an-absolute-root\n") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"sf\rdd:wq\r")
            den.wait(started.exists, "held Git root discovery")
            den.see("Resolving project")
            gate.touch()
            den.see("Malformed Git root output")
            status(den, "NORMAL", "origin.txt", "1:1")
            assert (root / "origin.txt").read_text().startswith("needle start\n")
            den.send(b"s ")
            den.see("Open Buffers")
            den.see("1/1")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"sf" + bracket("alpha.txt"))
            den.see("ALPHA PREVIEW")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            quit(den)


def scope_timeout(binary, root):
    with blocked_tool(root, "git", "rev-parse") as (_, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"sf\r")
            den.wait(started.exists, "held Git root discovery")
            pid = int(started.read_text())
            see_bounded(den, "git: Operation timed out")
            assert_reaped(pid)
            status(den, "NORMAL", "origin.txt", "1:1")
            quit(den)


def discovery_timeout(binary, root):
    with blocked_tool(root, "rg", "--files") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
            status(den, "NORMAL", "origin.txt", "1:1")
            den.send(b"sF" + bracket("alpha.txt") + b"\r")
            den.wait(started.exists, "held ripgrep discovery")
            pid = int(started.read_text())
            den.see("Opening when ready")
            see_bounded(den, "rg: Operation timed out")
            assert_reaped(pid)
            assert not any("Opening when ready" in row for row in den.screen.display)
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            # A fresh source can recover; no pending open from the timeout.
            gate.touch()
            den.send(b"sF" + bracket("alpha.txt"))
            den.see("ALPHA PREVIEW")
            den.send(CANCEL)
            status(den, "NORMAL", "origin.txt", "1:1")
            quit(den)


def shutdown_with_child(binary, root):
    for tool, arg, key in (("git", "rev-parse", b"sf"), ("rg", "--files", b"sF")):
        # Exercise both a process holding its output pipes open and one
        # that closes them early but still has not exited.
        with blocked_tool(root, tool, arg, close_output=(tool == "rg")) as (_, started):
            with Pty(binary, root, "origin.txt", columns=132, rows=32) as den:
                status(den, "NORMAL", "origin.txt", "1:1")
                den.send(key)
                den.wait(started.exists, f"held {tool} child before shutdown")
                pid = int(started.read_text())
                den.send(CANCEL)
                status(den, "NORMAL", "origin.txt", "1:1")
                # Never release the child. Quit must join the worker and
                # restore the tty even if the command has to be timed out.
                den.send(b":qa\r")
                den.child.wait(timeout=TOOL_WAIT)
                den.finish()
                assert_reaped(pid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    git, rg = (shutil.which(tool) for tool in ("git", "rg"))
    for tool, path in (("git", git), ("rg (ripgrep)", rg)):
        if path is None:
            parser.error(f"required executable not found on PATH: {tool}")
    git, rg = os.path.abspath(git), os.path.abspath(rg)
    with tempfile.TemporaryDirectory(prefix="den-picker-pty-") as temp:
        parent = Path(temp).resolve()
        for case in (git_and_modal, marks_and_split, invalid_name_atomic, grep_and_tabs,
                     fallback_and_root, discovered_after_resize, scope_rejected, scope_timeout,
                     discovery_timeout, shutdown_with_child):
            root = parent / case.__name__
            with case_environment(root, git, rg):
                project = root / "repo"
                init(project)
                case(args.binary, project)
    print("Blood Den picker PTY checks passed")


if __name__ == "__main__":
    main()
