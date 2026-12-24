#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise the editor against real Git in a private, local-only worktree."""

import argparse
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("den_windows", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)

ESC = b"\x1b[27u"
W = b"\x17"
NAME = "nested space/[tracked].txt"
BASE = [f"row {n:02d}\n" for n in range(1, 17)]
SAVED = [*BASE[1:5], "SAVED FIVE\n", *BASE[6:12], "INSERTED\n", *BASE[12:]]
ONE_STAGED = [*BASE[:5], "SAVED FIVE\n", *BASE[6:]]


def bytes_of(lines):
    return "".join(lines).encode()


class Repo:
    def __init__(self, root, git):
        self.root = root
        self.real_git = git
        self.gate = root / "gate"
        self.repo = root / "repo"
        self.repo.mkdir(mode=0o700)
        self.path = self.repo / NAME
        self.path.parent.mkdir()
        self.tools = root / "tools"
        self.tools.mkdir(mode=0o700)
        self.env = {"PATH": str(self.tools), "LANG": "C.UTF-8", "TERM": "xterm-256color",
                    "DEN_LSP": "off", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_CEILING_DIRECTORIES": str(root), "GIT_ALLOW_PROTOCOL": ""}
        for name in ("HOME", "XDG_CONFIG_HOME", "XDG_CONFIG_DIRS", "XDG_STATE_HOME", "XDG_DATA_HOME",
                     "XDG_DATA_DIRS", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "TMPDIR"):
            directory = root / name.lower()
            directory.mkdir(mode=0o700)
            self.env[name] = str(directory)
        # A local synchronization gate for timing-independent stale-reply tests.
        # All Git requests still execute the actual Git binary with their argv.
        # No fetched commands, shell search, or settings from the user's HOME.
        wrapper = self.tools / "git"
        gate = shlex.quote(str(self.gate))
        pause = shlex.quote(shutil.which("sleep", path=os.defpath) or "/bin/sleep")
        wrapper.write_text(f"""#!/bin/sh
if [ -f {gate}/arm ]; then
    for word do
        if [ "$word" = --show-toplevel ]; then
            : > {gate}/entered
            while [ -f {gate}/arm ]; do {pause} 0.02; done
            break
        fi
    done
fi
exec {shlex.quote(git)} "$@"
""")
        wrapper.chmod(0o700)
        self.gate.mkdir(mode=0o700)
        self.git("init", "--template=", "-q")
        self.git("config", "user.name", "Den Git Fixture")
        self.git("config", "user.email", "fixture@invalid.test")
        self.path.write_bytes(bytes_of(BASE))
        self.git("--literal-pathspecs", "add", "--", NAME)
        self.git("commit", "-qm", "Initial subject")
        self.path.write_bytes(bytes_of(SAVED))
        self.index = self.repo / ".git/index"

    def git(self, *args):
        return subprocess.run([self.real_git, *args], cwd=self.repo, env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=5).stdout

    def staged(self):
        return self.git("show", f":{NAME}")

    def arm(self):
        (self.gate / "entered").unlink(missing_ok=True)
        (self.gate / "arm").touch()

    def release(self):
        (self.gate / "arm").unlink(missing_ok=True)

    def editor(self, binary, *args):
        assert Path(binary).is_absolute()
        with patch.dict(os.environ, self.env, clear=True):
            return windows.Pty(binary, self.repo, *args, columns=150, rows=23)


def ready(den, marked=False):
    changed_cell = ("t", "b7bdf8") if marked else ("┃", "eed49f")
    den.wait(lambda: (den.screen.buffer[0][2].data, den.screen.buffer[0][2].fg) == ("▔", "ed8796")
             and (den.screen.buffer[4][2].data, den.screen.buffer[4][2].fg) == changed_cell
             and (den.screen.buffer[11][2].data, den.screen.buffer[11][2].fg) == ("┃", "28aa59"),
             "top deletion, replacement and configured addition color in the existing gutter")


def workflow(binary, r):
    theme = r.root / "theme.json"
    theme.write_text('{"git":{"added":"#28aa59","added_background":"#2f5949"}}')
    with r.editor(binary, "--theme", str(theme), NAME) as den:
        ready(den)
        den.send(b"2]c")
        windows.caret(den, position="12:1")
        den.send(b"]c")
        windows.caret(den, position="1:1")
        den.send(b"2[c")
        windows.caret(den, position="5:1")
        den.send(b"mt")
        den.wait(lambda: den.screen.buffer[4][2].data == "t", "named mark over Git sign")
        den.send(b"g/")
        den.see("Hunk 2 of 3")
        den.see("- row 06")
        den.see("+ SAVED FIVE")
        painted = [(y, row.index("+ SAVED FIVE")) for y, row in enumerate(den.screen.display) if "+ SAVED FIVE" in row]
        assert painted and den.screen.buffer[painted[0][0]][painted[0][1]].bg == "2f5949"
        assert "┌" not in den.screen.display[4]
        den.cursor_on("S")
        den.send(b"g/")
        den.cursor_on("-")
        den.send(b"j")
        den.cursor_on("+")
        den.send(ESC)
        den.cursor_on("S")
        windows.caret(den, position="5:1")
        den.send(b"gl")
        den.see("Uncommitted line")
        den.send(b"2gggl")
        den.see("Initial subject")
        den.see("Den Git Fixture")
        den.cursor_on("r")
        den.send(b"gl")
        den.wait(lambda: den.screen.cursor.y != 1, "focused short blame")
        den.send(b"q5ggA UNSAVED" + ESC)
        windows.caret(den, position="5:18", dirty=True)
        den.send(b"g.")
        den.see("Save before staging Git hunks")
        assert r.staged() == bytes_of(BASE)
        assert r.path.read_bytes() == bytes_of(SAVED)
        den.wait(lambda: den.screen.buffer[11][2].data == "┃", "live unsaved comparison")
        den.send(b"g/")
        den.see("+ SAVED FIVE UNSAVED")
        den.send(ESC + b"g,")
        den.see("Restored Git hunk in buffer (not saved)")
        den.wait(lambda: "row 06" in den.screen.display[4] and "UNSAVED" not in den.screen.display[4], "only selected hunk restored")
        assert r.path.read_bytes() == bytes_of(SAVED) and r.staged() == bytes_of(BASE)
        den.send(b"u")
        den.see("SAVED FIVE UNSAVED")
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        den.wait(lambda: den.screen.buffer[11][2].data == "┃", "saved comparison restored after undo")

        original_index = r.index.read_bytes()
        lock = r.index.with_suffix(".lock")
        lock.write_bytes(b"not Den's lock")
        for chord in (b"g.", b"g>"):
            den.send(b"5gg" + chord)
            den.see("Cannot acquire Git index lock")
            assert lock.read_bytes() == b"not Den's lock" and r.index.read_bytes() == original_index
            assert r.path.read_bytes() == bytes_of(SAVED)
            den.wait(lambda: den.screen.buffer[11][2].data == "┃", "refresh after lock refusal")
            den.send(b"5gg")
            den.wait(lambda: not any("Cannot acquire Git index lock" in row for row in den.screen.display),
                     "first lock refusal dismissed before sending another command")
        lock.unlink()
        den.send(b"g.")
        den.see("Staged Git hunk")
        assert r.staged() == bytes_of(ONE_STAGED) and r.path.read_bytes() == bytes_of(SAVED)
        den.wait(lambda: den.screen.buffer[11][2].data == "┃", "remaining additions after stage")
        den.send(b"g>")
        den.see("Staged all saved hunks")
        assert r.staged() == bytes_of(SAVED) and r.path.read_bytes() == bytes_of(SAVED)
        den.wait(lambda: den.screen.buffer[0][2].data == " ", "clean index-relative gutter")

        r.git("--literal-pathspecs", "reset", "-q", "HEAD", "--", NAME)
        ready(den, marked=True)
        den.send(b"5ggg/")
        den.see("Hunk 2 of 3")
        den.send(b"g/")
        den.cursor_on("-")
        r.git("--literal-pathspecs", "add", "--", NAME)
        den.see("Hunk 2 of 3 · snapshot")
        den.send(b"j")
        den.cursor_on("+")
        den.send(ESC)
        den.cursor_on("S")
        r.git("--literal-pathspecs", "reset", "-q", "HEAD", "--", NAME)
        ready(den, marked=True)
        den.send(b"9gg2l" + W + b"vgg")
        windows.caret(den, position="1:1", side="right")
        before = r.index.read_bytes()
        den.send(b"g<")
        den.see("Restored all Git hunks in buffer (not saved)")
        den.send(W + b"h")
        windows.caret(den, position="10:3", dirty=True, side="left")
        den.send(b"u")
        windows.caret(den, position="1:1", dirty=False, side="left")
        windows.see_in_half(den, "INSERTED", 0)
        windows.see_in_half(den, "INSERTED", 1)
        assert r.index.read_bytes() == before and r.staged() == bytes_of(BASE)
        assert r.path.read_bytes() == bytes_of(SAVED)
        den.send(b":qa\r")
        den.finish()


def refusals(binary, r):
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as den:
        den.wait(lambda: den.screen.buffer[4][2].data == "┃", "tracked replacement")
        r.path.write_bytes(bytes_of(SAVED) + b"external\n")
        den.send(b"5ggg.")
        den.see("File changed on disk")
        assert r.index.read_bytes() == before and r.path.read_bytes() == bytes_of(SAVED) + b"external\n"
        r.path.write_bytes(bytes_of(SAVED))
        den.wait(lambda: den.screen.buffer[4][2].data == "┃", "refresh after stale disk refusal")
        r.arm()
        try:
            den.send(b"g,")
            den.wait(lambda: (r.gate / "entered").exists(), "off-thread reset reached Git")
            # Switch a split and edit while reset is in flight. Its result has
            # neither the same pane, revision, nor input epoch when published.
            den.send(W + b"vA LOCAL" + ESC)
            windows.caret(den, position="5:16", dirty=True, side="right")
        finally:
            r.release()
        den.wait(lambda: any("SAVED FIVE LOCAL" in row for row in den.screen.display), "new edit survives stale reset")
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        den.wait(lambda: den.screen.display[4].count("┃SAVED FIVE") == 2, "matching source after stale reset")
        r.arm()
        try:
            den.send(b"g>")
            den.wait(lambda: (r.gate / "entered").exists(), "off-thread stage reached Git")
            r.git("--literal-pathspecs", "add", "--", NAME)
            external = r.index.read_bytes()
        finally:
            r.release()
        den.see("Git index changed")
        assert r.index.read_bytes() == external and r.staged() == bytes_of(SAVED)
        assert r.path.read_bytes() == bytes_of(SAVED)
        den.send(b":qa\r")
        den.finish()


def hunk_objects(binary, r):
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as den:
        den.wait(lambda: den.screen.buffer[0][2].data == "▔", "deletion-only marker")
        den.send(b"dih")
        den.see("No added or modified Git hunk lines here")
        den.status("NORMAL", dirty=False, position="1:1")
        den.send(b"5ggvih")
        den.status("VISUAL LINE", dirty=False)
        den.send(ESC + b"yihp")
        den.wait(lambda: all("SAVED FIVE" in den.screen.display[i] for i in (4, 5)), "linewise yank then put")
        den.send(b"u5gg")
        den.wait(lambda: den.screen.buffer[4][2].data == "┃", "fresh hunk after yank/undo")
        den.send(b"dih")
        den.wait(lambda: "row 07" in den.screen.display[4], "linewise deletion")
        den.status("NORMAL", dirty=True)
        den.send(b"u5gg")
        den.wait(lambda: den.screen.buffer[4][2].data == "┃", "fresh hunk after delete/undo")
        den.send(b"cihLOCAL" + ESC)
        den.wait(lambda: "LOCAL" in den.screen.display[4] and "row 07" in den.screen.display[5], "linewise change retains separator")
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        den.see("SAVED FIVE")
        den.send(b":qa\r")
        den.finish()
    assert r.index.read_bytes() == before and r.path.read_bytes() == bytes_of(SAVED)


def control_safe_preview(binary, r):
    body = bytes_of(SAVED).replace(b"SAVED FIVE", b"NEW\x1b]52;c;DEN-PREVIEW-CONTROL\x07 TEXT")
    r.path.write_bytes(body)
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as den:
        den.wait(lambda: den.screen.buffer[4][2].data == "┃", "tracked change containing terminal controls")
        den.send(b"5ggg/")
        den.see("Hunk 2 of 3")
        den.see("+ NEW")
        assert b"\x1b]52;c;DEN-PREVIEW-CONTROL" not in den.output
        den.send(ESC + b":qa\r")
        den.finish()
    assert r.index.read_bytes() == before and r.path.read_bytes() == body


def first_frame_and_shutdown(binary, r):
    before = r.index.read_bytes()
    r.arm()
    with r.editor(binary, NAME) as den:
        try:
            den.status("NORMAL", dirty=False, position="1:1")
            den.wait(lambda: (r.gate / "entered").exists(), "worker entered delayed discovery")
            den.send(b"j")
            windows.caret(den, position="2:1")
            den.send(b":qa\r")
            # Shutdown closes the worker's bounded mailbox; the one running
            # child may still need to exit before terminal cleanup completes.
        finally:
            r.release()
        den.finish()
    assert r.index.read_bytes() == before and r.path.read_bytes() == bytes_of(SAVED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda p: str(Path(p).resolve(strict=True)))
    args = parser.parse_args()
    git = shutil.which("git")
    if not git:
        parser.error("real Git is required on the isolated PATH")
    git = str(Path(git).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="den-git-pty-") as temp:
        for case in (workflow, refusals, hunk_objects, control_safe_preview, first_frame_and_shutdown):
            root = Path(temp) / case.__name__
            root.mkdir(mode=0o700)
            case(args.binary, Repo(root, git))
            print(case.__name__ + ": ok")


if __name__ == "__main__":
    main()
