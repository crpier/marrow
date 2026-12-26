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


spec = importlib.util.spec_from_file_location("marrow_windows", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)
clipboard_spec = importlib.util.spec_from_file_location("marrow_clipboard", Path(__file__).with_name("clipboard-pty.py"))
clipboard = importlib.util.module_from_spec(clipboard_spec)
clipboard_spec.loader.exec_module(clipboard)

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
                    "MARROW_LSP": "off", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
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
if [ -f {gate}/link ]; then
    for word do
        if [ "$word" = --full-tree ]; then
            [ "$GIT_ALLOW_PROTOCOL" = '' ] && [ "${{GIT_ALLOW_PROTOCOL+x}}" = x ] &&
                [ "$GIT_NO_LAZY_FETCH" = 1 ] || exit 74
            echo "$$" > {gate}/link-pid
            while [ -f {gate}/link ]; do {pause} 0.02; done
            break
        fi
    done
fi
export GIT_ALLOW_PROTOCOL= GIT_NO_LAZY_FETCH=1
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
        self.git("config", "user.name", "Marrow Git Fixture")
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


def ready(marrow, marked=False):
    changed_cell = ("t", "b7bdf8") if marked else ("┃", "eed49f")
    marrow.wait(lambda: (marrow.screen.buffer[0][2].data, marrow.screen.buffer[0][2].fg) == ("▔", "ed8796")
             and (marrow.screen.buffer[4][2].data, marrow.screen.buffer[4][2].fg) == changed_cell
             and (marrow.screen.buffer[11][2].data, marrow.screen.buffer[11][2].fg) == ("┃", "28aa59"),
             "top deletion, replacement and configured addition color in the existing gutter")


def branches(binary, r):
    original = r.git("branch", "--show-current")
    r.git("branch", "feature/read")
    r.git("commit", "-qam", "Saved rows")
    with r.editor(binary, NAME) as marrow:
        windows.caret(marrow, position="1:1")
        marrow.send(b"Iunsaved " + ESC + b"sgbfeature")
        marrow.see("feature/read")
        marrow.send(b"\r")
        marrow.see("Save or discard unsaved edits")
        marrow.send(b"\x03")
        marrow.see("unsaved row 02")
        extra = r.repo / "untracked"
        extra.write_bytes(b"keep")
        marrow.send(b"usgbfeature")
        marrow.see("feature/read")
        marrow.send(b"\r")
        marrow.see("Worktree has staged")
        assert extra.read_bytes() == b"keep"
        extra.unlink()
        marrow.send(b"sgbfeature")
        marrow.see("feature/read")
        r.git("branch", "-f", "feature/read", "HEAD")
        marrow.send(b"\r")
        marrow.see("Branch changed")
        assert r.git("branch", "--show-current") == original
        r.git("branch", "-f", "feature/read", "HEAD^")
        marrow.send(b"sgbfeature")
        marrow.see("feature/read")
        marrow.send(b"\r")
        marrow.see("On branch feature/read")
        marrow.see("row 01")
        assert r.git("branch", "--show-current") == b"feature/read\n"
        assert r.path.read_bytes() == bytes_of(BASE)
        marrow.send(b":qa!\r")
        marrow.finish()


def project_stage(binary, r):
    extra = r.repo / ":(exclude)*"
    extra.write_bytes(b"literal\n")
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        windows.caret(marrow, position="1:1")
        marrow.send(b"Iunsaved " + ESC + b"gA")
        marrow.see("Unsaved edits NOT included")
        marrow.see("Saved targets (2)")
        marrow.send(b"q")
        marrow.see("Staging canceled")
        assert r.index.read_bytes() == before
        marrow.send(b"gA")
        marrow.see("Saved targets (2)")
        later = r.repo / "added after review"
        later.write_bytes(b"later\n")
        marrow.send(b"s")
        marrow.see("Worktree paths changed")
        assert r.index.read_bytes() == before
        marrow.send(b":project nested space\rgA")
        marrow.see("[outside]")
        marrow.see("Saved targets (3)")
        marrow.send(b"s")
        marrow.see("Staged saved project changes")
        marrow.see("unsaved row 02")
        assert r.staged() == r.path.read_bytes() == bytes_of(SAVED)
        assert r.git("show", ":0::(exclude)*") == extra.read_bytes()
        later.unlink()
        # Clear the earlier identical success notice before waiting for this
        # deletion. Git can update the index before the editor gets its reply.
        marrow.send(b"u:project!\r")
        marrow.see("Project scope follows the focused document")
        marrow.send(b"gA")
        marrow.see("Staged saved project changes")
        marrow.wait(lambda: b"added after review" not in r.git("ls-files", "-z"), "staged deletion")
        marrow.send(b"gA")
        marrow.see("No saved changes to stage")
        marrow.send(b":qa!\r")
        marrow.finish()


def blame(binary, r):
    renamed = "nested space/new name.txt"
    r.path.write_bytes(bytes_of(BASE))
    r.git("--literal-pathspecs", "mv", "--", NAME, renamed)
    path = r.repo / renamed
    path.write_bytes(bytes_of([*BASE[:1], "replaced row\n", *BASE[2:]]))
    r.git("add", "--", renamed)
    r.git("commit", "-qm", "Second subject", "-m", "Extended commit message")
    index = r.index.read_bytes()
    disk = path.read_bytes()
    path.write_bytes(disk + b"extra\n")
    with r.editor(binary, renamed) as marrow:
        marrow.wait(lambda: marrow.screen.buffer[16][2].data == "┃", "ready for blame")
        marrow.send(b"2GgL")
        marrow.see("Extended commit message")
        marrow.see("- row 02")
        marrow.see("+ replaced row")
        marrow.send(b"~")
        marrow.see("Line 2: row 02")
        marrow.see("Initial subject")
        marrow.send(b"~")
        marrow.see("No first parent available")
        marrow.send(b"q")
        windows.caret(marrow, position="2:1")
        for alias in (b"blame", b"gitblame", b"Git blame"):
            marrow.send(b":" + alias + b"\r")
            marrow.see("File blame")
            marrow.see("Marrow Git Fixture")
            marrow.send(b"~")
            marrow.see("Line 2: row 02")
            marrow.send(b"q")
            windows.caret(marrow, position="2:1")
        marrow.send(b"A changed" + ESC)
        marrow.wait(lambda: marrow.screen.buffer[1][2].data == "┃", "live edits ready")
        marrow.send(b":blame\r")
        marrow.see("Uncommitted │ replaced row changed")
        marrow.send(b"~")
        marrow.see("No committed line selected")
        marrow.send(b"q:qa!\r")
        marrow.finish()
    assert r.index.read_bytes() == index and path.read_bytes() == disk + b"extra\n"


def workflow(binary, r):
    theme = r.root / "theme.json"
    theme.write_text('{"git":{"added":"#28aa59","added_background":"#2f5949"}}')
    with r.editor(binary, "--theme", str(theme), NAME) as marrow:
        ready(marrow)
        marrow.send(b"2]c")
        windows.caret(marrow, position="12:1")
        marrow.send(b"]c")
        windows.caret(marrow, position="1:1")
        marrow.send(b"2[c")
        windows.caret(marrow, position="5:1")
        marrow.send(b"mt")
        marrow.wait(lambda: marrow.screen.buffer[4][2].data == "t", "named mark over Git sign")
        marrow.send(b"g/")
        marrow.see("Hunk 2 of 3")
        marrow.see("- row 06")
        marrow.see("+ SAVED FIVE")
        painted = [(y, row.index("+ SAVED FIVE")) for y, row in enumerate(marrow.screen.display) if "+ SAVED FIVE" in row]
        assert painted and marrow.screen.buffer[painted[0][0]][painted[0][1]].bg == "2f5949"
        assert "┌" not in marrow.screen.display[4]
        marrow.cursor_on("S")
        marrow.send(b"g/")
        marrow.cursor_on("-")
        marrow.send(b"j")
        marrow.cursor_on("+")
        marrow.send(ESC)
        marrow.cursor_on("S")
        windows.caret(marrow, position="5:1")
        marrow.send(b"gl")
        marrow.see("Uncommitted line")
        marrow.send(b"2gggl")
        marrow.see("Initial subject")
        marrow.see("Marrow Git Fixture")
        marrow.cursor_on("r")
        marrow.send(b"gl")
        marrow.wait(lambda: marrow.screen.cursor.y != 1, "focused short blame")
        marrow.send(b"q5ggA UNSAVED" + ESC)
        windows.caret(marrow, position="5:18", dirty=True)
        marrow.send(b"g.")
        marrow.see("Save before staging Git hunks")
        assert r.staged() == bytes_of(BASE)
        assert r.path.read_bytes() == bytes_of(SAVED)
        marrow.wait(lambda: marrow.screen.buffer[11][2].data == "┃", "live unsaved comparison")
        marrow.send(b"g/")
        marrow.see("+ SAVED FIVE UNSAVED")
        marrow.send(ESC + b"g,")
        marrow.see("Restored Git hunk in buffer (not saved)")
        marrow.wait(lambda: "row 06" in marrow.screen.display[4] and "UNSAVED" not in marrow.screen.display[4], "only selected hunk restored")
        assert r.path.read_bytes() == bytes_of(SAVED) and r.staged() == bytes_of(BASE)
        marrow.send(b"u")
        marrow.see("SAVED FIVE UNSAVED")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.wait(lambda: marrow.screen.buffer[11][2].data == "┃", "saved comparison restored after undo")

        original_index = r.index.read_bytes()
        lock = r.index.with_suffix(".lock")
        lock.write_bytes(b"not Marrow's lock")
        for chord in (b"g.", b"g>"):
            marrow.send(b"5gg" + chord)
            marrow.see("Cannot acquire Git index lock")
            assert lock.read_bytes() == b"not Marrow's lock" and r.index.read_bytes() == original_index
            assert r.path.read_bytes() == bytes_of(SAVED)
            marrow.wait(lambda: marrow.screen.buffer[11][2].data == "┃", "refresh after lock refusal")
            marrow.send(b"5gg")
            marrow.wait(lambda: not any("Cannot acquire Git index lock" in row for row in marrow.screen.display),
                     "first lock refusal dismissed before sending another command")
        lock.unlink()
        marrow.send(b"g.")
        marrow.see("Staged Git hunk")
        assert r.staged() == bytes_of(ONE_STAGED) and r.path.read_bytes() == bytes_of(SAVED)
        marrow.wait(lambda: marrow.screen.buffer[11][2].data == "┃", "remaining additions after stage")
        marrow.send(b"g>")
        marrow.see("Staged all saved hunks")
        assert r.staged() == bytes_of(SAVED) and r.path.read_bytes() == bytes_of(SAVED)
        marrow.wait(lambda: marrow.screen.buffer[0][2].data == " ", "clean index-relative gutter")

        r.git("--literal-pathspecs", "reset", "-q", "HEAD", "--", NAME)
        ready(marrow, marked=True)
        marrow.send(b"5ggg/")
        marrow.see("Hunk 2 of 3")
        marrow.send(b"g/")
        marrow.cursor_on("-")
        r.git("--literal-pathspecs", "add", "--", NAME)
        marrow.see("Hunk 2 of 3 · snapshot")
        marrow.send(b"j")
        marrow.cursor_on("+")
        marrow.send(ESC)
        marrow.cursor_on("S")
        r.git("--literal-pathspecs", "reset", "-q", "HEAD", "--", NAME)
        ready(marrow, marked=True)
        marrow.send(b"9gg2l" + W + b"vgg")
        windows.caret(marrow, position="1:1", side="right")
        before = r.index.read_bytes()
        marrow.send(b"g<")
        marrow.see("Restored all Git hunks in buffer (not saved)")
        marrow.send(W + b"h")
        windows.caret(marrow, position="10:3", dirty=True, side="left")
        marrow.send(b"u")
        windows.caret(marrow, position="1:1", dirty=False, side="left")
        windows.see_in_half(marrow, "INSERTED", 0)
        windows.see_in_half(marrow, "INSERTED", 1)
        assert r.index.read_bytes() == before and r.staged() == bytes_of(BASE)
        assert r.path.read_bytes() == bytes_of(SAVED)
        marrow.send(b":qa\r")
        marrow.finish()


def refusals(binary, r):
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.wait(lambda: marrow.screen.buffer[4][2].data == "┃", "tracked replacement")
        r.path.write_bytes(bytes_of(SAVED) + b"external\n")
        marrow.send(b"5ggg.")
        marrow.see("File changed on disk")
        assert r.index.read_bytes() == before and r.path.read_bytes() == bytes_of(SAVED) + b"external\n"
        r.path.write_bytes(bytes_of(SAVED))
        marrow.wait(lambda: marrow.screen.buffer[4][2].data == "┃", "refresh after stale disk refusal")
        r.arm()
        try:
            marrow.send(b"g,")
            marrow.wait(lambda: (r.gate / "entered").exists(), "off-thread reset reached Git")
            # Switch a split and edit while reset is in flight. Its result has
            # neither the same pane, revision, nor input epoch when published.
            marrow.send(W + b"vA LOCAL" + ESC)
            windows.caret(marrow, position="5:16", dirty=True, side="right")
        finally:
            r.release()
        marrow.wait(lambda: any("SAVED FIVE LOCAL" in row for row in marrow.screen.display), "new edit survives stale reset")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.wait(lambda: marrow.screen.display[4].count("┃SAVED FIVE") == 2, "matching source after stale reset")
        r.arm()
        try:
            marrow.send(b"g>")
            marrow.wait(lambda: (r.gate / "entered").exists(), "off-thread stage reached Git")
            r.git("--literal-pathspecs", "add", "--", NAME)
            external = r.index.read_bytes()
        finally:
            r.release()
        marrow.see("Git index changed")
        assert r.index.read_bytes() == external and r.staged() == bytes_of(SAVED)
        assert r.path.read_bytes() == bytes_of(SAVED)
        marrow.send(b":qa\r")
        marrow.finish()


def hunk_objects(binary, r):
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.wait(lambda: marrow.screen.buffer[0][2].data == "▔", "deletion-only marker")
        marrow.send(b"dih")
        marrow.see("No added or modified Git hunk lines here")
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"5ggvih")
        marrow.status("VISUAL LINE", dirty=False)
        marrow.send(ESC + b"yihp")
        marrow.wait(lambda: all("SAVED FIVE" in marrow.screen.display[i] for i in (4, 5)), "linewise yank then put")
        marrow.send(b"u5gg")
        marrow.wait(lambda: marrow.screen.buffer[4][2].data == "┃", "fresh hunk after yank/undo")
        marrow.send(b"dih")
        marrow.wait(lambda: "row 07" in marrow.screen.display[4], "linewise deletion")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"u5gg")
        marrow.wait(lambda: marrow.screen.buffer[4][2].data == "┃", "fresh hunk after delete/undo")
        marrow.send(b"cihLOCAL" + ESC)
        marrow.wait(lambda: "LOCAL" in marrow.screen.display[4] and "row 07" in marrow.screen.display[5], "linewise change retains separator")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.see("SAVED FIVE")
        marrow.send(b":qa\r")
        marrow.finish()
    assert r.index.read_bytes() == before and r.path.read_bytes() == bytes_of(SAVED)


def control_safe_preview(binary, r):
    body = bytes_of(SAVED).replace(b"SAVED FIVE", b"NEW\x1b]52;c;MARROW-PREVIEW-CONTROL\x07 TEXT")
    r.path.write_bytes(body)
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.wait(lambda: marrow.screen.buffer[4][2].data == "┃", "tracked change containing terminal controls")
        marrow.send(b"5ggg/")
        marrow.see("Hunk 2 of 3")
        marrow.see("+ NEW")
        assert b"\x1b]52;c;MARROW-PREVIEW-CONTROL" not in marrow.output
        marrow.send(ESC + b":qa\r")
        marrow.finish()
    assert r.index.read_bytes() == before and r.path.read_bytes() == body


def first_frame_and_shutdown(binary, r):
    before = r.index.read_bytes()
    r.arm()
    with r.editor(binary, NAME) as marrow:
        try:
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.wait(lambda: (r.gate / "entered").exists(), "worker entered delayed discovery")
            marrow.send(b"j")
            windows.caret(marrow, position="2:1")
            marrow.send(b":qa\r")
            # Shutdown closes the worker's bounded mailbox; the one running
            # child may still need to exit before terminal cleanup completes.
        finally:
            r.release()
        marrow.finish()
    assert r.index.read_bytes() == before and r.path.read_bytes() == bytes_of(SAVED)


LINK_TEXT = "one original\r\nα界 keep\r\nthird row\r\nfourth".encode()
LINK_BRANCH = "review/topic"
LINK_REF = f"refs/remotes/fork/{LINK_BRANCH}"
LINK = b"https://github.com/team/marrow/blob/review/topic/nested%20space/%5Btracked%5D.txt"


def link_setup(r):
    r.path.write_bytes(LINK_TEXT)
    r.git("--literal-pathspecs", "add", "--", NAME)
    r.git("commit", "-qm", "Published fixture")
    r.git("remote", "add", "fork", "git@github.com:team/marrow.git")
    r.git("update-ref", LINK_REF, "HEAD")
    r.git("branch", "--set-upstream-to=fork/" + LINK_BRANCH)


def copylink(binary, r):
    link_setup(r)
    before = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b"yiw:copyli")
        marrow.see("copylink")
        clipboard.expect_copy(marrow, b"\t\r", LINK)
        marrow.send(b"jV:copyli")
        marrow.see("'<,'>copylink")
        clipboard.expect_copy(marrow, b"\t\r", LINK + b"#L2")
        marrow.status("VISUAL LINE", dirty=False, position="2:1")
        clipboard.expect_copy(marrow, ESC + b"Gvkk:copylink\r", LINK + b"#L2-L4")
        marrow.status("VISUAL", dirty=False)
        clipboard.expect_copy(marrow, ESC + b"3G\x16kl:copylink\r", LINK + b"#L2-L3")
        marrow.status("VISUAL BLOCK", dirty=False, position="2:2")
        clipboard.expect_copy(marrow, ESC + b"@:", LINK)  # Recall has no Visual addresses.
        marrow.send(b"ggIUNSAVED " + ESC + b"V:copylink\r")
        marrow.see("Selected lines do not match upstream")
        marrow.status("VISUAL LINE", dirty=True)
        clipboard.expect_copy(marrow, ESC + b"jV:copylink\r", LINK + b"#L2")
        marrow.status("VISUAL LINE", dirty=True)
        marrow.send(ESC + b":copylink PRIVATE_OPERAND\r")
        marrow.see(":copylink takes no arguments")
        marrow.send(b"\x03")
        clipboard.expect_copy(marrow, b":copy\r", b"one")  # The register never became a URL.
        r.git("remote", "set-url", "fork", "https://SECRET_AUTH@github.com/team/marrow")
        marrow.send(b":copylink\r")
        marrow.see("Upstream remote is not a trusted github.com URL")
        marrow.send(b":messages\r")
        marrow.see("Selected lines do not match upstream")
        assert all("SECRET_AUTH" not in row and "PRIVATE_OPERAND" not in row and "https://" not in row
                   for row in marrow.screen.display), marrow.screen.display
        marrow.send(b"q")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b":qa\r")
        marrow.see("Esc Cancel")  # No implicit save or surrender of the dirty close guard.
        marrow.send(ESC)
        marrow.status("NORMAL", dirty=True)
        clipboard.finish(marrow)
        clipboard.copies(marrow, [LINK, LINK + b"#L2", LINK + b"#L2-L4", LINK + b"#L2-L3", LINK, LINK + b"#L2", b"one"])
    assert r.path.read_bytes() == LINK_TEXT and r.index.read_bytes() == before
    history = (Path(r.env["XDG_STATE_HOME"]) / "marrow/prompt-blood-v1/commands").read_bytes()
    assert b"copylink" in history
    assert all(value not in history for value in (b"PRIVATE_OPERAND", b"SECRET_AUTH", LINK, b"'<,'>copylink")), history
    counts_path = Path(r.env["XDG_STATE_HOME"]) / "marrow/usage-blood-v1/counts"
    counts = windows.pty.usage_counts(counts_path)
    assert counts[":copylink"] == 7 and all("OPERAND" not in label and "https://" not in label for label in counts), counts


def copylink_stale_and_canceled(binary, r):
    link_setup(r)
    pinned = r.git("rev-parse", "HEAD").strip().decode()
    before = r.index.read_bytes()
    gate = r.gate / "link"
    marker = r.gate / "link-pid"

    def start(marrow, keys):
        marker.unlink(missing_ok=True)
        gate.touch()
        marrow.send(keys)
        marrow.wait(lambda: marker.is_file() and marker.stat().st_size != 0, "cancellable Git link worker")
        return int(marker.read_text())

    def dead(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    with r.editor(binary, NAME) as marrow:
        try:
            marrow.status("NORMAL", dirty=False, position="1:1")
            child = start(marrow, b"jV:copylink\r")
            marrow.send(ESC + b"j")
            marrow.status("NORMAL", dirty=False, position="3:1")
            marrow.wait(lambda: dead(child), "canceled link subprocess reaped without opening its gate")
            gate.unlink()
            assert clipboard.OSC not in marrow.output

            start(marrow, b"V:copylink\r")
            r.git("update-ref", LINK_REF, "HEAD^")
            gate.unlink()
            marrow.see("GitHub link target changed; try again")
            marrow.status("VISUAL LINE", dirty=False, position="3:1")
            assert clipboard.OSC not in marrow.output
            marrow.send(ESC + b":copylink\rj")  # Input queued with Enter cancels the link.
            marrow.status("NORMAL", dirty=False, position="4:1")
            r.git("update-ref", LINK_REF, pinned)
            clipboard.expect_copy(marrow, b":copylink\r", LINK)
            # The prior cancellation moved the caret and dismissed the upstream
            # error. Only a new refusal can satisfy this check.
            assert all("GitHub link target changed" not in row for row in marrow.screen.display)
            start(marrow, b":copylink\r")
            replacement = r.root / "replacement"
            replacement.write_bytes(LINK_TEXT)
            replacement.replace(r.path)  # Same bytes, different backing file.
            gate.unlink()
            marrow.see("GitHub link target changed; try again")
            child = start(marrow, b":copylink\r")
            marrow.send(b":qa!\r")
            marrow.finish()
            assert dead(child)
        finally:
            gate.unlink(missing_ok=True)
        clipboard.copies(marrow, [LINK])
    assert r.path.read_bytes() == LINK_TEXT and r.index.read_bytes() == before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda p: str(Path(p).resolve(strict=True)))
    cases = (workflow, blame, project_stage, branches, refusals, hunk_objects, control_safe_preview, first_frame_and_shutdown, copylink, copylink_stale_and_canceled)
    parser.add_argument("--case", action="append", choices=[case.__name__ for case in cases])
    args = parser.parse_args()
    git = shutil.which("git")
    if not git:
        parser.error("real Git is required on the isolated PATH")
    git = str(Path(git).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="marrow-git-pty-") as temp:
        for case in cases:
            if args.case and case.__name__ not in args.case:
                continue
            root = Path(temp) / case.__name__
            root.mkdir(mode=0o700)
            case(args.binary, Repo(root, git))
            print(case.__name__ + ": ok")


if __name__ == "__main__":
    main()
