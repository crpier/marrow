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


spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty_module)
Pty = pty_module.Pty

ESC = b"\x1b"
ESC_KEY = b"\x1b[27u"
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
    env.update(PATH=f"{root / 'bin'}{os.pathsep}{os.defpath}", LANG="C.UTF-8", MARROW_LSP="off",
               XDG_CONFIG_DIRS=env["XDG_CONFIG_HOME"], XDG_DATA_DIRS=env["XDG_DATA_HOME"])
    # Marrow strips inherited GIT_* overrides. Reapply these for fixture commands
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


def status(marrow, mode, path, position=None):
    marrow.status(mode, dirty=False, buffer=path, position=position)


def quit(marrow):
    marrow.send(b":qa\r")
    marrow.finish()


def git_and_modal(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"jl:files\r")
        marrow.see("Git Files")
        marrow.see("5/5")  # Tracked and untracked paths, never the ignored hit.
        assert not any("ignored.txt" in row[:66] for row in marrow.screen.display)
        marrow.send(bracket("alpha.txt"))
        marrow.see("ALPHA PREVIEW")
        marrow.see("1/5")
        assert "Fuzzy · INSERT" in marrow.screen.display[-1]
        marrow.send(b"\x14alpha.*txt")
        marrow.wait(lambda: "Regex · INSERT" in marrow.screen.display[-1], "Regex insert mode")
        marrow.send(b"\x14beta.txt")
        marrow.see("BETA PREVIEW")
        marrow.send(b"\x14")
        marrow.see("ALPHA PREVIEW")
        marrow.send(ESC)
        marrow.wait(lambda: "Fuzzy · NORMAL" in marrow.screen.display[-1], "picker normal mode")
        marrow.send(ESC)
        status(marrow, "NORMAL", "origin.txt", "2:2")
        marrow.send(b"sr")
        marrow.see("ALPHA PREVIEW")
        marrow.see("1/5")
        marrow.resize(78, 26)
        marrow.wait(lambda: marrow.screen.columns == 78 and len(marrow.screen.display) == 26 and
                 any("ALPHA PREVIEW" in row for row in marrow.screen.display), "stacked preview")
        # Destructive same-burst tail must not edit either file or quit.
        marrow.send(b"\rdd:wq\r" + b"x" * 10_000)
        status(marrow, "NORMAL", "alpha.txt", "1:1")
        assert (root / "alpha.txt").read_text().startswith("ALPHA PREVIEW")
        marrow.send(b"sf" + bracket("beta.txt"))
        marrow.see("BETA PREVIEW")
        marrow.send(b"\x19")
        marrow.status("NORMAL", dirty=True, buffer="alpha.txt")
        marrow.see("./beta.txtALPHA PREVIEW")
        assert (root / "alpha.txt").read_text().startswith("ALPHA PREVIEW")
        marrow.send(b"u")
        status(marrow, "NORMAL", "alpha.txt", "1:1")
        quit(marrow)


def marks_and_split(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sf" + bracket("alpha.txt"))
        marrow.see("ALPHA PREVIEW")
        marrow.send(b"\t\x15" + bracket("beta.txt"))
        marrow.see("1 marked · 1 hidden")
        marrow.see("BETA PREVIEW")
        marrow.send(b"\t")
        marrow.see("2 marked")
        # Removing one mark's target must fail the ENTIRE batch, including alpha.
        renamed = root / "beta.away"
        (root / "beta.txt").rename(renamed)
        try:
            marrow.send(b"\x16dd")
            marrow.see("Picker file:")
            marrow.see("2 marked")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"s ")
            marrow.see("Open Buffers")
            marrow.see("1/1")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
        finally:
            renamed.rename(root / "beta.txt")
        marrow.send(b"sf" + bracket("alpha.txt"))
        marrow.see("ALPHA PREVIEW")
        marrow.send(b"\t\x15" + bracket("beta.txt") + b"\t\x16")
        status(marrow, "NORMAL", "alpha.txt", "1:1")
        assert any("ORIGIN STAYS" in row and "│" in row for row in marrow.screen.display)
        marrow.send(b"]b")
        status(marrow, "NORMAL", "beta.txt", "1:1")
        quit(marrow)


def add_bookmark(marrow, slot):
    marrow.send(b"mm")
    marrow.see(f"Bookmarked in slot {slot}")


def bookmark_projects(binary, root):
    outside = root.parent / "loose"
    outside.mkdir()
    (outside / "outside.txt").write_text("Outside checkout\n")
    (outside / "peer.txt").write_text("Same fallback directory\n")
    nested = root / "nested"
    nested.mkdir()
    (nested / "nested.txt").write_text("Nested note\n")
    inner = root / "inner-checkout"
    inner.mkdir()
    subprocess.run(["git", "init", "--template=", "-q", inner], check=True, timeout=5)
    (inner / "inner.txt").write_text("Independent checkout\n")
    (root / "alias.txt").symlink_to("alpha.txt")
    (root / "readme.md").write_text("# Rendered text\n")
    alpha = (root / "alpha.txt").read_bytes()
    state = Path(os.environ["XDG_STATE_HOME"]) / "marrow/bookmarks-blood-v1/state.bin"

    with Pty(binary, root, "alpha.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "alpha.txt", "1:1")
        marrow.send(b"jllmtG$")
        status(marrow, "NORMAL", "alpha.txt", "4:1")
        add_bookmark(marrow, 1)
        marrow.send(b":e alias.txt\rmm")
        marrow.see("Already bookmarked in slot 1")
        assert not state.exists(), "bookmarks were written before orderly exit"
        marrow.send(b":e beta.txt\r")
        status(marrow, "NORMAL", "beta.txt", "1:1")
        add_bookmark(marrow, 2)
        marrow.send(b":e origin.txt\r")
        status(marrow, "NORMAL", "origin.txt", "1:1")
        add_bookmark(marrow, 3)
        marrow.send(b":e needles.txt\r")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        add_bookmark(marrow, 4)
        marrow.send(b"md")
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"mf")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        marrow.send(b"`t")
        status(marrow, "NORMAL", "alpha.txt", "2:3")
        marrow.send(b"iUNSAVED" + ESC_KEY + b"G0:vsplit beta.txt\r")
        status(marrow, "NORMAL", "beta.txt", "1:1")
        marrow.send(b"madd:q!\r")  # The accepted slot owns the burst; nothing is saved or quit.
        marrow.status("NORMAL", dirty=True, buffer="alpha.txt", position="4:1")
        assert sum(row.count("UNSAVED") for row in marrow.screen.display[:-1]) == 2
        marrow.send(b"\x0f")
        status(marrow, "NORMAL", "beta.txt", "1:1")
        path = root / "alpha.txt"
        original = path.with_suffix(".away")
        path.rename(original)
        try:
            path.write_text("Replacement inode\n")
            marrow.send(b"ma")
            marrow.see("Open bookmark buffer no longer matches the file")
            status(marrow, "NORMAL", "beta.txt", "1:1")
            assert any("UNSAVED" in row for row in marrow.screen.display)
        finally:
            original.replace(path)
        marrow.send(b":qa!\r")
        marrow.finish()

    assert (root / "alpha.txt").read_bytes() == alpha
    assert state.stat().st_mode & 0o777 == 0o600
    assert state.parent.stat().st_mode & 0o777 == 0o700
    assert b"UNSAVED" not in state.read_bytes()
    with Pty(binary, root, "nested/nested.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "nested.txt", "1:1")
        marrow.send(b"ma")
        status(marrow, "NORMAL", "alpha.txt", "4:1")
        marrow.send(b":project nested\r")
        marrow.see("Project pinned:")
        marrow.send(b"mm")
        marrow.see("Bookmark a file inside the project")
        marrow.send(b"ma")
        marrow.see("No project bookmark in slot 1")
        marrow.send(b":e nested/nested.txt\r")
        status(marrow, "NORMAL", "nested.txt", "1:1")
        add_bookmark(marrow, 1)
        marrow.send(b":project!\rma")
        status(marrow, "NORMAL", "alpha.txt", "4:1")
        marrow.send(b":e inner-checkout/inner.txt\rma")
        marrow.see("No project bookmark in slot 1")
        status(marrow, "NORMAL", "inner.txt", "1:1")
        add_bookmark(marrow, 1)
        marrow.send(f":e {outside / 'outside.txt'}\rma".encode())
        marrow.see("No project bookmark in slot 1")
        status(marrow, "NORMAL", "outside.txt", "1:1")
        add_bookmark(marrow, 1)
        marrow.send(b":e unborn.txt\rmm")
        marrow.see("Bookmark an existing named file")
        assert not (root / "unborn.txt").exists()
        marrow.send(b":e readme.md\rgm")
        status(marrow, "NORMAL", "[Rendered]", "1:1")
        marrow.send(b"mm")
        marrow.see("Bookmarks need a local document window")
        quit(marrow)

    with Pty(binary, outside, "peer.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "peer.txt", "1:1")
        marrow.send(b"ma")
        status(marrow, "NORMAL", "outside.txt", "1:1")
        marrow.send(b"mq")
        marrow.see("1/1")
        marrow.see("Project bookmarks")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "outside.txt", "1:1")
        quit(marrow)


def bookmark_picker(binary, root):
    with Pty(binary, root, "alpha.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "alpha.txt", "1:1")
        add_bookmark(marrow, 1)
        marrow.send(b":e beta.txt\r")
        status(marrow, "NORMAL", "beta.txt", "1:1")
        add_bookmark(marrow, 2)
        marrow.send(b":e needles.txt\r")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        add_bookmark(marrow, 3)
        quit(marrow)

    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"mq" + bracket("alpha"))
        marrow.see("1/3")
        marrow.see("ALPHA PREVIEW")
        marrow.send(b"\t" + ESC_KEY + b"0dw")
        marrow.see("3/3")
        marrow.send(b"u")
        marrow.see("1/3")
        marrow.see("1 marked")
        marrow.send(b"J")
        marrow.wait(lambda: not any("1 marked" in row for row in marrow.screen.display), "reorder cleared marks")
        marrow.see("ALPHA PREVIEW")
        marrow.resize(34, 2)
        marrow.wait(lambda: "\uf105" in marrow.screen.display[0] and "Fuzzy · NORMAL" in marrow.screen.display[-1],
                   "tiny picker painted without result rows")
        marrow.send(b"KJdd")  # No result is visible, including the previously selected row.
        marrow.see("Resize to view results")
        marrow.resize(132, 32)
        marrow.see("1/3")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"ma" + CANCEL + b"dd:q!\r")
        marrow.see("Bookmark canceled")
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"ma")
        status(marrow, "NORMAL", "beta.txt", "1:1")
        marrow.send(b"sr")
        marrow.see("1/3")
        marrow.see("ALPHA PREVIEW")
        marrow.send(b"\t\x15" + bracket("needles") + b"\t")
        marrow.see("2 marked")
        missing = root / "needles.txt"
        saved = missing.with_suffix(".away")
        missing.rename(saved)
        try:
            missing.symlink_to(root.parent / "foreign.txt")
            (root.parent / "foreign.txt").write_text("MUST NOT OPEN\n")
            marrow.send(b"\x16dd:q!\r")
            marrow.see("Bookmark path was redirected")
            marrow.see("2 marked")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "beta.txt", "1:1")
            marrow.send(b"sr")
            marrow.see("Results changed")
            marrow.see("1 marked")
            marrow.send(b"\r")  # Reopened stale results cannot accept before review.
            marrow.see("Project bookmarks")
        finally:
            missing.unlink()
            saved.rename(missing)
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "beta.txt", "1:1")
        marrow.send(b"mq" + bracket("needles"))
        marrow.see("1/3")
        marrow.send(b"\t\x15" + bracket("alpha") + b"\t\x16")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        assert any("BETA PREVIEW" in row and "│" in row for row in marrow.screen.display)
        marrow.send(b"mq" + bracket("alpha"))
        marrow.see("1/3")
        marrow.send(b"\t\x11")  # Ctrl-q pins only the marked file, not all saved bookmarks.
        marrow.see("Pinned 1 Quickfix entries")
        alpha = root / "alpha.txt"
        saved_alpha = alpha.with_suffix(".away")
        alpha.rename(saved_alpha)
        try:
            alpha.symlink_to(root.parent / "foreign.txt")
            marrow.send(b"\r")
            marrow.see("Bookmark path was redirected")
        finally:
            alpha.unlink()
            saved_alpha.rename(alpha)
        marrow.send(b"q")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        marrow.send(b"mq" + bracket("alpha"))
        marrow.see("1/3")
        marrow.send(ESC_KEY)
        marrow.wait(lambda: "Fuzzy · NORMAL" in marrow.screen.display[-1], "bookmark management Normal mode")
        marrow.send(b"dd")
        marrow.see("0/2")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "needles.txt", "1:1")
        quit(marrow)

    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        missing = root / "needles.txt"
        saved = missing.with_suffix(".away")
        missing.rename(saved)
        try:
            marrow.send(b"ms")
            marrow.see("File reference not found")
            status(marrow, "NORMAL", "origin.txt", "1:1")
            assert not missing.exists()
        finally:
            saved.rename(missing)
        marrow.send(b"ms")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        marrow.send(b"md")
        marrow.see("No project bookmark in slot 3")
        quit(marrow)


def make_checkout(path, name, text, *, git_dir=None):
    path.mkdir(parents=True)
    options = [] if git_dir is None else [f"--separate-git-dir={git_dir}"]
    subprocess.run(["git", "init", "--template=", "-q", *options, path], check=True, timeout=5)
    (path / name).write_text(text)
    return path


def focus_scopes(binary, root):
    shared = make_checkout(root.parent / "shared", "pipeline.txt", "SHARED CONFIG\n")
    launch = root.parent / "launch"
    launch.mkdir()
    with Pty(binary, launch, root / "origin.txt", columns=145, rows=32) as marrow:
        def files(path, preview):
            marrow.send(b"sf" + bracket(path))
            marrow.see("Git Files")
            marrow.see(preview)
            marrow.send(CANCEL)

        status(marrow, "NORMAL", "origin.txt")
        marrow.send(b":exploreleft\r")
        status(marrow, "NORMAL", "Explorer")
        marrow.send(b"\x17l:vsplit ../shared/pipeline.txt\r")
        status(marrow, "NORMAL", "pipeline.txt")
        (shared / "shared-only.txt").write_text("ONLY IN PIPELINE REPO\n")
        files("shared-only", "ONLY IN PIPELINE REPO")
        status(marrow, "NORMAL", "pipeline.txt")
        marrow.send(b"\x17h")
        status(marrow, "NORMAL", "origin.txt")
        files("alpha.txt", "ALPHA PREVIEW")
        status(marrow, "NORMAL", "origin.txt")
        marrow.send(b":tabnew ../shared/pipeline.txt\r")
        marrow.see("[2*]")
        files("shared-only", "ONLY IN PIPELINE REPO")
        status(marrow, "NORMAL", "pipeline.txt")
        marrow.send(b":project ../repo\r")
        marrow.see("Project pinned:")
        files("alpha.txt", "ALPHA PREVIEW")
        status(marrow, "NORMAL", "pipeline.txt")
        marrow.send(b":project!\r")
        marrow.see("Project scope follows")
        files("shared-only", "ONLY IN PIPELINE REPO")
        status(marrow, "NORMAL", "pipeline.txt")
        marrow.send(b"[b")  # Other documents cycle across tabs; the Explorer doesn't.
        status(marrow, "NORMAL", "origin.txt")
        assert "[2*]" in marrow.screen.display[0]
        marrow.send(b"\x1e")
        status(marrow, "NORMAL", "pipeline.txt")
        quit(marrow)


def project_defaults(binary, root):
    home = Path(os.environ["HOME"])
    for path in ("Projects/default-alpha", ".config/nvim", ".dotfiles", "vault"):
        make_checkout(home / path, "default-entry.txt", f"Fixture for {path}\n")
    launch = root / "subdir"
    launch.mkdir()
    live = make_checkout(root.parent / "live-current", "current.txt", "CURRENT UNSAVED ORIGIN\n")
    with Pty(binary, launch, live / "current.txt", columns=145, rows=32) as marrow:
        status(marrow, "NORMAL", "current.txt", "1:1")
        marrow.send(b"iDIRTY " + ESC_KEY + b"0sp")
        marrow.see("Projects")
        marrow.see("6/6")  # Launch checkout, live visit and all four defaults.
        for name in ("live-current", "default-alpha", "/nvim", ".dotfiles", "vault"):
            marrow.see(name)
        marrow.send(b"\x14\x14" + bracket("/vault"))
        marrow.see("1/6")
        marrow.see("default-entry.txt")  # Directory preview, not file contents.
        assert not any("Fixture for vault" in row for row in marrow.screen.display)
        marrow.send(b"\t\x11")
        marrow.see("This picker does not pin local files")
        assert not any("1 marked" in row for row in marrow.screen.display)
        marrow.send(b"\rdd:q!\r" + b"x" * 10_000)
        marrow.see("Git Files")
        marrow.see("Fixture for vault")
        marrow.see("1/1")
        marrow.send(CANCEL)
        marrow.status("NORMAL", dirty=True, buffer="current.txt", position="1:1")
        (home / "vault" / "new-untracked.txt").write_text("NEW UNTRACKED\n")
        marrow.send(b"sr" + bracket("new-untracked"))
        marrow.see("1/2")
        marrow.see("NEW UNTRACKED")
        marrow.send(b"\r")
        status(marrow, "NORMAL", "new-untracked.txt", "1:1")
        cwd = Path(f"/proc/{marrow.child.pid}/cwd")
        if cwd.is_symlink():
            assert cwd.resolve() == launch
        marrow.send(b"sf")
        marrow.see("2/2")  # Without a pin, sf now follows the visited file.
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "new-untracked.txt", "1:1")
        marrow.send(b"\x0f")
        marrow.status("NORMAL", dirty=True, buffer="current.txt", position="1:1")
        assert (live / "current.txt").read_text() == "CURRENT UNSAVED ORIGIN\n"
        marrow.send(b":qa!\r")
        marrow.finish()


def project_override(binary, root):
    home = Path(os.environ["HOME"])
    make_checkout(home / "Projects/default-excluded", "excluded.txt", "OUT OF SCOPE\n")
    bases = root.parent / "override"
    first = make_checkout(bases / "a" / "twin", "first-entry.txt", "FIRST CHECKOUT\n")
    second = make_checkout(bases / "b" / "twin", "second-entry.txt", "SECOND CHECKOUT\n",
                           git_dir=root.parent / "separate-git")
    assert (second / ".git").is_file()
    alias = root.parent / "alias"
    alias.symlink_to(second, target_is_directory=True)
    departed = make_checkout(root.parent / "departed", "departed.txt", "DEPARTED CHECKOUT\n")
    pin = root / "pinned"
    pin.mkdir()
    (pin / "pin-only.txt").write_text("PINNED SCOPE\n")
    (pin / "pin-plan.py").write_text("# PIN SIGNS\n")
    with patch.dict(os.environ, MARROW_PROJECT_DIRS=f":../{home.name}/Projects:{bases}:{alias}:"):
        with Pty(binary, root, departed / "departed.txt", columns=145, rows=32) as marrow:
            status(marrow, "NORMAL", "departed.txt", "1:1")
            marrow.send(f":e {root / 'origin.txt'}\r".encode())
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b":bp\r")
            status(marrow, "NORMAL", "departed.txt", "1:1")
            marrow.send(b":bd\r")
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b":project pinned\r")
            marrow.see("Project pinned:")
            marrow.send(b"sp")
            marrow.see("4/4")  # Launch, closed visit and two distinct twin roots; no alias row.
            marrow.see("departed")
            assert not any("default-excluded" in row for row in marrow.screen.display)
            marrow.send(b"\x14\x14" + bracket("/twin"))
            marrow.see("2/4")
            marrow.see("/a/twin")
            marrow.see("/b/twin")
            marrow.see("first-entry.txt")
            marrow.send(b"\x1b[B")
            marrow.see("second-entry.txt")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            new = make_checkout(bases / "0" / "twin", "new-entry.txt", "NEW CHECKOUT\n")
            marrow.send(b"sr")
            marrow.see("3/5")
            marrow.see("second-entry.txt")  # sr preserved the checkout, not the row ordinal.
            marrow.send(b"\r")
            marrow.see("Git Files")
            marrow.see("SECOND CHECKOUT")
            marrow.send(b"\r")
            status(marrow, "NORMAL", "second-entry.txt", "1:1")
            marrow.send(b"sf" + bracket("pin-only"))
            marrow.see("PINNED SCOPE")
            marrow.see("1/2")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "second-entry.txt", "1:1")
            for keys, title, preview in ((b"stp", "Git Files", "pin-plan.py"),
                                         (b"sgc", "Changed Files", "pin-plan.py"),
                                         (b"so", "Recent Files", "departed.txt")):
                marrow.send(keys)
                marrow.see(title)
                marrow.see(preview)
                marrow.send(CANCEL)
                status(marrow, "NORMAL", "second-entry.txt", "1:1")
            marrow.send(b"\x0f")
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sp\x14\x14" + bracket("/twin"))
            marrow.see("3/5")
            marrow.see("second-entry.txt")  # Now first by recent visit.
            marrow.send(b"\x1b[B")
            marrow.see("new-entry.txt")
            # Replace the selected directory with an alias to another valid
            # checkout. Enter must neither visit the replacement nor close.
            new.rename(root.parent / "moved-checkout")
            new.symlink_to(first, target_is_directory=True)
            marrow.send(b"\rddQ:q!\r")
            marrow.see("Project directory is no longer available")
            marrow.see("Projects")
            marrow.see("3/5")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sr")
            marrow.see("Results changed; check project selection")
            marrow.see("2/4")
            marrow.send(b"\r")  # Do not silently accept the new first row.
            marrow.see("Results changed")
            assert not any("Git Files" in row for row in marrow.screen.display)
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)
    with patch.dict(os.environ, MARROW_PROJECT_DIRS=""):
        with Pty(binary, root.parent / "tmp", columns=145, rows=32) as marrow:
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.send(b"sp\x14\x14" + bracket("/departed"))
            marrow.see("departed.txt")  # The only source for this checkout is the persisted visit.
            marrow.send(CANCEL)
            marrow.status("NORMAL", dirty=False, position="1:1")
            quit(marrow)
    # With fresh state and a non-Git launch, an explicitly empty override
    # yields no projects even when a default base contains a checkout.
    with patch.dict(os.environ, MARROW_PROJECT_DIRS="", XDG_STATE_HOME=str(root.parent / "empty-state")):
        with Pty(binary, root.parent / "tmp", columns=145, rows=32) as marrow:
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.send(b"sp")
            marrow.see("No Git projects found")
            marrow.send(CANCEL)
            marrow.status("NORMAL", dirty=False, position="1:1")
            quit(marrow)


def project_cancel(binary, root):
    other = make_checkout(root.parent / "choices" / "checkout", "target.txt", "VISIT TARGET\n")
    with patch.dict(os.environ, MARROW_PROJECT_DIRS=str(other)), blocked_tool(root, "git", "ls-files") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=145, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sp\x14\x14" + bracket("/checkout"))
            marrow.see("target.txt")
            assert not started.exists(), "directory discovery executed Git file listing"
            marrow.send(b"\r" + ESC_KEY + b"ddQ:wq\r")
            marrow.see("Open canceled")
            marrow.see("1/2")
            assert not started.exists(), "cancellation during handoff still ran Git"
            marrow.send(b"\r")
            marrow.wait(started.exists, "held project Git listing")
            marrow.send(CANCEL + b"ddQ:wq\r")
            marrow.see("Open canceled")
            marrow.see("Projects")
            gate.touch()
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            assert (root / "origin.txt").read_text().startswith("needle start\n")
            marrow.send(b"sr")
            marrow.see("1/2")
            marrow.see("target.txt")
            marrow.send(b"\r")
            marrow.see("Git Files")
            marrow.see("VISIT TARGET")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            # The captured Git-files scope also refuses to widen/retarget on sr.
            (other / ".git").rename(other / "git-away")
            marrow.send(b"sr")
            marrow.see("Project directory is no longer available")
            assert not any("Ctrl-f filesystem" in row for row in marrow.screen.display)
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)


def invalid_name_atomic(binary, root):
    raw_name = os.fsencode(root) + b"/bad-\xff.txt"
    with open(raw_name, "wb") as raw:
        raw.write(b"RAW PATH PREVIEW\n")
    # A symlink can be previewed, but must not be used for a raw write.
    # Fail after staging the first valid file and verify rollback.
    link = os.fsencode(root) + b"/link-\xfe.txt"
    os.symlink(raw_name, link)
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sf" + bracket("alpha.txt"))
        marrow.see("ALPHA PREVIEW")
        marrow.send(b"\t\x15" + bracket("link-"))
        marrow.see("RAW PATH PREVIEW")
        marrow.send(b"\t\r")
        marrow.see("Not a regular file")
        marrow.see("2 marked")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"s ")
        marrow.see("1/1")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sf" + bracket("bad-"))
        marrow.see("RAW PATH PREVIEW")
        marrow.send(b"\r")
        status(marrow, "NORMAL", "bad-", "1:1")
        twin = root / r"bad-\xff.txt"
        twin.write_text("literal escape\n")
        marrow.send(b"A edited" + ESC_KEY + b":w\r")
        marrow.see("Wrote ")
        with open(raw_name, "rb") as raw:
            assert raw.read() == b"RAW PATH PREVIEW edited\n"
        assert twin.read_text() == "literal escape\n"
        twin.unlink()
        marrow.send(b"A dirty" + ESC_KEY)
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"sF" + bracket("bad-"))
        marrow.see("Filesystem")
        marrow.wait(lambda: any("RAW PATH PREVIEW edited dirty" in line[65:]
                                for line in marrow.screen.display), "raw path preview reuses unsaved text")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer="bad-")
        with open(raw_name, "wb") as raw:
            raw.write(b"external contents\n")
        marrow.send(b":w\r")
        marrow.see("Disk changed; save refused")
        marrow.send(b":e!\r")
        marrow.see("external contents")
        status(marrow, "NORMAL", "bad-")
        quit(marrow)


def grep_and_tabs(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"s?" + bracket("needle") + b"\r")
        marrow.see("3/3")
        marrow.send(bracket("beta.txt"))
        marrow.see("1/3")
        marrow.send(b"\x13")
        status(marrow, "NORMAL", "beta.txt", "3:1")
        marrow.send(b"s/" + bracket("eed"))
        marrow.see("needle")
        marrow.send(b"\x1b[B\t\r")
        marrow.see("4/4")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "beta.txt", "3:1")
        marrow.send(b":tabnew alpha.txt\r")
        status(marrow, "NORMAL", "alpha.txt", "1:1")
        marrow.send(b":buffers\r" + bracket("beta.txt"))
        marrow.see("1/3")
        marrow.send(b"\x0f")
        status(marrow, "NORMAL", "beta.txt", "3:1")
        assert "[2]" in marrow.screen.display[0] or "[1]" in marrow.screen.display[0]
        marrow.send(b"sl" + bracket("need.e"))
        marrow.see("Live Grep · Regex")
        marrow.see("Smart · 5")  # The suffix line and uppercase match are also eligible.
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "beta.txt", "3:1")
        marrow.send(b"sW" + bracket("need.e"))
        marrow.see("Live Grep · Whole Word")
        marrow.see("Smart · 4")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "beta.txt", "3:1")
        marrow.send(b"sr")
        marrow.see("Live Grep · Whole Word")
        marrow.see("Smart · 4")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "beta.txt", "3:1")
        marrow.send(b"s/" + bracket("needle_suffix") + b"\r")
        marrow.see("1/1")
        marrow.see("needle_suffix")
        marrow.send(b"\r")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        # Whole-word at the caret finds only the suffix word, not substrings.
        marrow.send(b"sw")
        marrow.see("1/1")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "needles.txt", "1:1")
        marrow.send(b"ciwLIVE_OVERLAY\x1b")
        marrow.status("NORMAL", dirty=True, buffer="needles.txt")
        marrow.send(b"s/" + bracket("LIVE_OVERLAY") + b"\r")
        marrow.see("1/1")
        marrow.see("LIVE_OVERLAY")
        marrow.send(b"\x04")  # Disk-only re-run cannot see the unsaved line.
        marrow.see("0/0")
        marrow.send(CANCEL)
        marrow.status("NORMAL", dirty=True, buffer="needles.txt")
        marrow.send(b"u")
        status(marrow, "NORMAL", "needles.txt", "1:1")
        assert (root / "needles.txt").read_text().startswith("needle_suffix")
        quit(marrow)


def todo_motion(binary, root):
    source = root / "motion.rs"
    original = 'const S: &str = "TODO";\r\n// TODO first\r\n/* XXX and FIXME */\r\n// TODOING FIXME_LATER éNOTE TODO世界\r\n'
    source.write_bytes(original.encode())
    with Pty(binary, root, source.name, columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", source.name, "1:1")
        marrow.send(b"]t")
        status(marrow, "NORMAL", source.name, "2:4")
        marrow.send(b"2]t")
        status(marrow, "NORMAL", source.name, "3:12")
        marrow.send(b"]t")
        marrow.see("No next TODO comment")
        status(marrow, "NORMAL", source.name, "3:12")
        marrow.send(b"2[t")
        status(marrow, "NORMAL", source.name, "2:4")
        marrow.send(b"[t")
        marrow.see("No previous TODO comment")
        status(marrow, "NORMAL", source.name, "2:4")
        marrow.send(b"\x0f")
        status(marrow, "NORMAL", source.name, "3:12")
        marrow.send(b"\x0f")
        status(marrow, "NORMAL", source.name, "2:4")
        marrow.send(b"\x0f")
        status(marrow, "NORMAL", source.name, "1:1")

        # Escape from the bracket prefix does not own the following chord.
        # Edit and jump in one burst: the renderer need not refresh first.
        marrow.send(b"]" + CANCEL + b"i" + bracket("// NOTE newly typed\n") + CANCEL + b"gg0]t")
        marrow.status("NORMAL", dirty=True, buffer=source.name, position="1:4")
        marrow.send(b"0cc" + bracket('const N: &str = "NOTE";') + CANCEL + b"gg0]t")
        marrow.status("NORMAL", dirty=True, buffer=source.name, position="3:4")
        assert source.read_bytes() == original.encode()
        marrow.send(b":qa!\r")
        marrow.finish()


def todo_picker(binary, root):
    hidden = root / ".hidden.rs"
    hidden.write_text("// BUG disk token\n")
    text = root / "text.txt"
    original = 'PREVIEW SECOND TODO_LATER PREFIXTODO TODO世界 éTODO fixme\nplain "TODO" textual first FIXME\n'
    text.write_text(original)
    (root / "ignored.txt").write_text("TODO ignored token\n")
    (root / ".git/private").write_text("HACK metadata token\n")
    (root / "src.py").write_text("PY SOURCE PRESET\n")
    (root / "tests").mkdir()
    (root / "tests/test.py").write_text("PY TEST PRESET\n")
    (root / "init.lua").write_text("LUA PRESET\n")
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        for suffix, preview in [(b"p", "PY SOURCE PRESET"), (b"P", "PY TEST PRESET"), (b"l", "LUA PRESET")]:
            marrow.send(b"st" + suffix)
            marrow.see("Git Files")
            marrow.see(preview)
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b":e .hidden.rs\r")
        status(marrow, "NORMAL", hidden.name, "1:1")
        marrow.send(b"cc// NOTE live token" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=hidden.name)
        marrow.send(b":e origin.txt\r")
        status(marrow, "NORMAL", "origin.txt", "1:1")

        marrow.send(b"sto" + bracket("live token"))
        marrow.see("TODOs · Filter")
        marrow.see("1/2")  # hidden dirty hit plus a textual hit, never lookalikes, ignored or Git metadata
        marrow.see("NOTE live token")
        marrow.send(b"\x04")
        marrow.see("0/2")
        marrow.send(b"\x15" + bracket("disk token"))
        marrow.see("1/2")
        marrow.send(b"\r")
        marrow.see("Location changed; refresh the results")  # never jump into stale disk coordinates in a dirty buffer
        marrow.send(b"\x04")
        marrow.see("0/2")
        marrow.send(b"\x15" + bracket("textual first"))
        marrow.see("1/2")
        text.write_text(original.replace("textual first", "changed outside"))
        marrow.send(b"\r")
        marrow.see("Location changed; refresh the results")
        text.write_text(original)
        marrow.send(b"\x13dd:wq\r")
        status(marrow, "NORMAL", text.name, "2:8")  # first tag on that row, not FIXME
        assert any("ORIGIN STAYS" in row for row in marrow.screen.display)
        marrow.send(b"sr")
        marrow.see("1/2")
        marrow.see("PREVIEW SECOND")  # split-open records the filter and selection
        marrow.send(CANCEL)
        status(marrow, "NORMAL", text.name, "2:8")

        marrow.send(b"sto")
        marrow.see("2/2")
        marrow.send(b"\t")  # mark the hidden dirty row; advance selection to text.txt
        marrow.see("1 marked")
        marrow.see("PREVIEW SECOND")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", text.name, "2:8")
        (root / "added.txt").write_text("HACK reorders the list\n")
        marrow.send(b"sr")
        marrow.see("3/3")
        marrow.see("1 marked")
        marrow.see("PREVIEW SECOND")  # selection identity still points to text.txt, not added.txt
        marrow.send(b"\x11")
        status(marrow, "NORMAL", "[Quickfix List] [-]")
        marrow.see(".hidden.rs|1 col 4|")
        assert not any("text.txt|" in row or "added.txt|" in row for row in marrow.screen.display)
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer=hidden.name, position="1:4")
        assert hidden.read_text() == "// BUG disk token\n" and text.read_text() == original
        marrow.send(b":qa!\r")
        marrow.finish()


def live_grep_marks(binary, root):
    hits = "markword first\nmarkwords not a whole word\nmarkword target\nmarkword last\n"
    (root / "hits.txt").write_text(hits)
    review, pin, clear = b"\x07", b"\x11", b"\x1a"
    down = b"\x1b[106;5u"
    guard = "Ctrl-q pin or Ctrl-z clear marks to edit"
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sl" + bracket("markword"))
        marrow.see("Smart · 4")
        # Mark the first and last of four results, not the current selection.
        marrow.send(b"\t" + down * 2 + b"\t")
        marrow.see("Smart · 4 · 2 marked")
        marrow.see("Enter: 1 files · Ctrl-q: 2 pins")
        marrow.send(b"s" + bracket("nope") + b"\x7f\x19\x04")
        marrow.see(guard)
        marrow.send(ESC)
        marrow.see("Grep Regex · NORMAL")
        marrow.send(b"u")
        marrow.see(guard)
        marrow.send(review)
        marrow.see("Marked results")
        marrow.see("Smart · 2 · 2 marked")
        marrow.send(pin + b"dd:wq\r")
        marrow.status("NORMAL", dirty=False, buffer="[Quickfix List] [-]")
        marrow.see("hits.txt|4 col 1|")
        pinned_rows = [row[row.index("hits.txt|"):].strip() for row in marrow.screen.display if "hits.txt|" in row]
        assert pinned_rows == ["hits.txt|1 col 1| markword first", "hits.txt|4 col 1| markword last"], pinned_rows
        marrow.send(b"Q")
        status(marrow, "NORMAL", "origin.txt", "1:1")

        marrow.send(b"sW" + bracket("markword"))
        marrow.see("Live Grep · Whole Word")
        marrow.see("Smart · 3")
        marrow.send(b"\t\t" + review)
        marrow.see("Marked results")
        marrow.see("Smart · 2 · 2 marked")
        marrow.send(b"\t")  # Unmark one from the review, leaving one protected hit.
        marrow.see("Smart · 1 · 1 marked")
        marrow.send(review + bracket(" rejected"))
        marrow.see(guard)
        marrow.see("Smart · 3 · 1 marked")
        marrow.send(clear + bracket(" target"))
        marrow.wait(lambda: any("markword target" in row and "Smart · 1" in row and "marked" not in row
                                for row in marrow.screen.display), "a fresh, unmarked whole-word search")
        marrow.send(b"\r")
        status(marrow, "NORMAL", "hits.txt", "3:1")
        assert (root / "hits.txt").read_text() == hits
        quit(marrow)


def fallback_and_root(binary, root):
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "outside.txt").write_text("OUTSIDE\n")
    (outside / ".hidden.txt").write_text("FALLBACK PREVIEW\n")
    with Pty(binary, outside, "outside.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "outside.txt", "1:1")
        marrow.send(b"sf")
        marrow.see("Ctrl-f filesystem")
        marrow.see("No Git worktree")
        assert not any(".hidden.txt" in row for row in marrow.screen.display)
        marrow.send(bracket(".hidden") + b"\x06")
        marrow.see("Filesystem")
        marrow.see("FALLBACK PREVIEW")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "outside.txt", "1:1")
        # Running from a different directory must follow the now-focused file.
        marrow.send(f":e {root / 'origin.txt'}\r".encode())
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sf" + bracket("beta.txt"))
        marrow.see("BETA PREVIEW")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(f":project {outside}\r".encode())
        marrow.see("[pin:")
        marrow.send(b"sF" + bracket(".hidden"))
        marrow.see("FALLBACK PREVIEW")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b":project!\r")
        marrow.see("Project scope follows")
        quit(marrow)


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


def todo_cancel(binary, root):
    (root / "first.txt").write_text("TODO abandoned target\n")
    (root / "second.txt").write_text("XXX current target\n")
    with blocked_tool(root, "rg", "--word-regexp") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sto" + bracket("abandoned") + b"\r")
            marrow.wait(started.exists, "held TODO discovery")
            marrow.see("Opening when ready")
            marrow.send(CANCEL + b"dd:wq\r")
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sto" + bracket("current"))
            marrow.see("TODOs · Filter")
            gate.touch()
            marrow.see("1/2")
            marrow.see("current target")
            marrow.send(b"\r")
            status(marrow, "NORMAL", "second.txt", "1:1")
            assert (root / "origin.txt").read_text().startswith("needle start\n")
            quit(marrow)


def discovered_after_resize(binary, root):
    with blocked_tool(root, "git", "ls-files") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sf" + bracket("alpha.txt") + b"\x13")
            marrow.wait(started.exists, "held Git discovery")
            marrow.see("Opening when ready")
            # Resize before releasing the real git command. Rows still fit, a
            # new below split (with an extra buffer row) does not.
            marrow.resize(78, 4)
            marrow.wait(lambda: "Fuzzy" in marrow.screen.display[-1], "picker after resize")
            gate.touch()
            marrow.see("Not enough room")
            marrow.resize(132, 32)
            marrow.see("ALPHA PREVIEW")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"s ")
            marrow.see("1/1")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            gate.unlink()
            started.unlink()
            marrow.send(b"sf" + bracket("beta.txt"))
            marrow.wait(started.exists, "second held Git discovery")
            # Escape/Ctrl-c must not wait for Git or let its late reply reopen UI.
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            gate.touch()
            marrow.send(b"s ")
            marrow.see("Open Buffers")
            marrow.see("1/1")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)


def see_bounded(marrow, text):
    deadline = time.monotonic() + TOOL_WAIT
    while not any(text in row for row in marrow.screen.display):
        assert marrow.child.poll() is None and time.monotonic() < deadline, (
            f"no {text!r} before deadline: {marrow.screen.display!r}", marrow.output[-512:])
        marrow.read()


def assert_reaped(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f"picker child {pid} was not reaped")


def scope_rejected(binary, root):
    with blocked_tool(root, "git", "rev-parse", output=b"not-an-absolute-root\n") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sf\rdd:wq\r")
            marrow.wait(started.exists, "held Git root discovery")
            marrow.see("Resolving project")
            gate.touch()
            marrow.see("Malformed Git root output")
            status(marrow, "NORMAL", "origin.txt", "1:1")
            assert (root / "origin.txt").read_text().startswith("needle start\n")
            marrow.send(b"s ")
            marrow.see("Open Buffers")
            marrow.see("1/1")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sf" + bracket("alpha.txt"))
            marrow.see("ALPHA PREVIEW")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)


def scope_timeout(binary, root):
    with blocked_tool(root, "git", "rev-parse") as (_, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sf\r")
            marrow.wait(started.exists, "held Git root discovery")
            pid = int(started.read_text())
            see_bounded(marrow, "git: Operation timed out")
            assert_reaped(pid)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)


def discovery_timeout(binary, root):
    with blocked_tool(root, "rg", "--files") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sF" + bracket("alpha.txt") + b"\r")
            marrow.wait(started.exists, "held ripgrep discovery")
            pid = int(started.read_text())
            marrow.see("Opening when ready")
            see_bounded(marrow, "rg: Operation timed out")
            assert_reaped(pid)
            assert not any("Opening when ready" in row for row in marrow.screen.display)
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            # A fresh source can recover; no pending open from the timeout.
            gate.touch()
            marrow.send(b"sF" + bracket("alpha.txt"))
            marrow.see("ALPHA PREVIEW")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)


def report_after_picker_failure(binary, root):
    fake = root.parent / "picker-error"
    fake.mkdir()
    executable(fake / "rg", "#!/bin/sh\nprintf PRIVATE_TOOL_STDERR_7 >&2\nexit 2\n")
    with patch.dict(os.environ, PATH=f"{fake}{os.pathsep}{os.environ['PATH']}"), \
            blocked_tool(root, "rg", "--files") as (gate, started), \
            Pty(binary, root, "origin.txt", columns=132, rows=20) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sF")
        marrow.wait(started.exists, "held filesystem listing")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        # The picker owns the worker, not input. Cancel a pending health
        # report and replace it before the worker is free to answer.
        marrow.send(b":health rg\r")
        pty_module.report_mode(marrow, "HEALTH")
        marrow.see("Checking executable paths")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b":health ty\r")
        pty_module.report_mode(marrow, "HEALTH")
        gate.touch()
        marrow.see("Missing ty")
        marrow.absent_for("Found rg", "PRIVATE_TOOL_STDERR_7")
        marrow.send(b"q")
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b":messages\r")
        pty_module.report_mode(marrow, "MESSAGES")
        marrow.see("No messages yet")  # The first picker failure was stale.
        marrow.send(b"q")
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b"sF")
        marrow.see("PRIVATE_TOOL_STDERR_7")  # Actual error in the live picker.
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        marrow.send(b":messages\r")
        pty_module.report_mode(marrow, "MESSAGES")
        marrow.see("Filesystem picker failed · :health rg")
        marrow.absent_for("PRIVATE_TOOL_STDERR_7", "Opening when ready", "needle start")
        marrow.send(b"qdd:wq\r")  # The report's close cannot edit or save the source.
        status(marrow, "NORMAL", "origin.txt", "1:1")
        assert (root / "origin.txt").read_text() == "needle start\nORIGIN STAYS\nlast original\n"
        quit(marrow)


def shutdown_with_child(binary, root):
    for tool, arg, key in (("git", "rev-parse", b"sf"), ("rg", "--files", b"sF")):
        # Exercise both a process holding its output pipes open and one
        # that closes them early but still has not exited.
        with blocked_tool(root, tool, arg, close_output=(tool == "rg")) as (_, started):
            with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
                status(marrow, "NORMAL", "origin.txt", "1:1")
                marrow.send(key)
                marrow.wait(started.exists, f"held {tool} child before shutdown")
                pid = int(started.read_text())
                marrow.send(CANCEL)
                status(marrow, "NORMAL", "origin.txt", "1:1")
                # Never release the child. Quit must join the worker and
                # restore the tty even if the command has to be timed out.
                marrow.send(b":qa\r")
                marrow.child.wait(timeout=TOOL_WAIT)
                marrow.finish()
                assert_reaped(pid)


def contextual_keymaps(binary, root):
    with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "origin.txt", "1:1")
        # Insert receives literal text. The help chord must not edit the file.
        marrow.send(b"isk" + ESC_KEY)
        marrow.wait(lambda: "NORMAL" in marrow.screen.display[-1] and "skneedle start" in marrow.screen.display[0],
                    "literal Insert sk")
        marrow.send(b"sk" + bracket("save"))
        marrow.see("Keymaps: File buffer")
        marrow.see("Alias for")
        assert any(":w " in row and "Save current file" in row for row in marrow.screen.display)
        assert not any("Preview" in row for row in marrow.screen.display)
        # Gracefully lose result rows on shrink. No invisible example toggle
        # and no completion can run the selected :w or any other binding.
        marrow.resize(29, 2)
        marrow.see("save")
        marrow.send(b"\r")
        marrow.resize(132, 32)
        marrow.see("Keymaps: File buffer")
        assert not any("Example:" in row for row in marrow.screen.display)
        marrow.send(b"\r")
        marrow.see("Example: Normal · :w")
        marrow.see("Ctrl-c: return to File buffer")
        marrow.send(b"\r\x15" + bracket("Down Arrow") + b"\x07")
        marrow.see("Keymaps: All contexts")
        marrow.see("Down Arrow")
        marrow.see("Ctrl-j")  # picker alias, not a document display-row alias
        assert any("Alias for" in row and "Context" in row for row in marrow.screen.display)
        assert not any("Example:" in row for row in marrow.screen.display)
        marrow.send(CANCEL)
        marrow.status("NORMAL", dirty=True, buffer="origin.txt")
        assert (root / "origin.txt").read_text().startswith("needle start\n")
        marrow.send(b"sr")
        marrow.see("Keymaps: All contexts")
        marrow.see("Down Arrow")
        marrow.send(CANCEL)
        marrow.status("NORMAL", dirty=True, buffer="origin.txt")
        marrow.send(b"u")
        status(marrow, "NORMAL", "origin.txt", "1:1")

        marrow.send(b"/" + bracket("ORIGIN STAYS"))
        marrow.see("ORIGIN STAYS")
        marrow.send(ESC_KEY + b"sk")
        marrow.see("Keymaps: Local search")
        marrow.see("Fuzzy · INSERT")
        marrow.send(bracket("Ctrl-t"))
        marrow.see("Cycle Exact, Fuzzy")
        marrow.send(b"\r")
        marrow.see("Ctrl-c: return to Local search")
        marrow.send(CANCEL + b"\r")  # drain the tail rather than submitting the search
        marrow.wait(lambda: "SEARCH · NORMAL" in marrow.screen.display[-1] and
                    any("/ORIGIN STAYS" in row for row in marrow.screen.display), "original search draft in Normal")
        marrow.read(0.1)  # let the closing burst finish draining
        marrow.send(b"\x1b[99;5:2us")  # delayed repeat of the closing Ctrl-c
        marrow.wait(lambda: "SEARCH · NORMAL" in marrow.screen.display[-1] and
                    marrow.screen.display[-1].endswith(" s 2:1"), "search survives held closing key")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")

        # Enter in help over a valid quit command must not submit or mutate it.
        marrow.send(b":qa" + ESC_KEY + b"sk")
        marrow.see("Keymaps: Command prompt")
        marrow.send(b"\r")
        marrow.see("Ctrl-c: return to Command prompt")
        marrow.send(CANCEL + b"\r")
        marrow.wait(lambda: "COMMAND · NORMAL" in marrow.screen.display[-1] and
                    any(":qa" in row for row in marrow.screen.display), "original command draft in Normal")
        marrow.send(CANCEL)
        status(marrow, "NORMAL", "origin.txt", "1:1")
        quit(marrow)
        assert (root / "origin.txt").read_text() == "needle start\nORIGIN STAYS\nlast original\n"


def structural_keymaps(binary, root):
    source = b"fn run(x: usize) { call(x); }\n"
    (root / "runner.rs").write_bytes(source)
    with Pty(binary, root, "runner.rs", columns=132, rows=32) as marrow:
        status(marrow, "NORMAL", "runner.rs", "1:1")
        for key, description in (("if", "Inside function body"), ("af", "Around whole function"),
                                 ("ia", "Inside argument or parameter"), ("aa", "Around argument or parameter")):
            marrow.send(b"sk" + bracket(key))
            marrow.wait(lambda: any(row.split()[:2] == ["│ov", key] and description in row
                                    for row in marrow.screen.display), f"{key} structural text object")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "runner.rs", "1:1")
        quit(marrow)
    assert (root / "runner.rs").read_bytes() == source


def contextual_keymaps_picker(binary, root):
    # Keep a result producer in flight while help owns the TTY. Deliver its
    # last reply under help, then check the original query/mode on return.
    with blocked_tool(root, "rg", "--files") as (gate, started):
        with Pty(binary, root, "origin.txt", columns=132, rows=32) as marrow:
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sF")
            marrow.wait(started.exists, "held Filesystem discovery")
            query = "^(alpha|beta)[.]txt$"
            marrow.send(b"\x14" + bracket(query) + ESC_KEY + b"sk")
            marrow.see("Keymaps: Filesystem")
            marrow.see("Open selection in a horizontal split")
            gate.touch()
            pid = int(started.read_text())

            def discovery_reaped():
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return True
                return False

            marrow.wait(discovery_reaped, "discovery reaped while help still owns input")
            marrow.send(CANCEL + b"\r")
            marrow.see("Regex · NORMAL")
            marrow.see("ALPHA PREVIEW")
            marrow.cursor_on("$")
            assert any(query in row for row in marrow.screen.display)
            # Mark alpha, select another result, and verify both still belong
            # to Filesystem after a second, independently filtered help.
            marrow.send(b"\t")
            marrow.see("1 marked")
            marrow.send(b"sk" + bracket("Ctrl-q"))
            marrow.see("Pin marked or filtered locations")
            marrow.send(b"\r")
            marrow.see("Ctrl-c: return to Filesystem")
            marrow.send(CANCEL)
            marrow.see("1 marked")
            marrow.see("BETA PREVIEW")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            marrow.send(b"sr")
            marrow.see("Filesystem")
            marrow.see("1 marked")
            marrow.see("BETA PREVIEW")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")

            marrow.send(b"sp" + ESC_KEY + b"sk" + bracket("Enter"))
            marrow.see("Keymaps: Projects")
            marrow.see("Visit project and open its Git Files")
            marrow.send(b"\x15" + bracket("Ctrl-q"))
            marrow.see("No results")
            marrow.send(CANCEL)
            marrow.see("Projects")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")

            marrow.send(b"sl" + bracket("needle"))
            marrow.see("Grep Regex · INSERT")
            marrow.send(ESC_KEY + b"sk" + bracket("Ctrl-y"))
            marrow.see("Keymaps: Live grep")
            marrow.see("Cycle live regex case")
            marrow.send(CANCEL)
            marrow.see("Grep Regex · NORMAL")
            marrow.see("needle start")
            marrow.send(CANCEL)
            status(marrow, "NORMAL", "origin.txt", "1:1")
            quit(marrow)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    git, rg = (shutil.which(tool) for tool in ("git", "rg"))
    for tool, path in (("git", git), ("rg (ripgrep)", rg)):
        if path is None:
            parser.error(f"required executable not found on PATH: {tool}")
    git, rg = os.path.abspath(git), os.path.abspath(rg)
    with tempfile.TemporaryDirectory(prefix="marrow-picker-pty-") as temp:
        parent = Path(temp).resolve()
        for case in (git_and_modal, marks_and_split, invalid_name_atomic, grep_and_tabs,
                     bookmark_projects, bookmark_picker, focus_scopes, project_defaults, project_override, project_cancel,
                     todo_motion, todo_picker, todo_cancel,
                     live_grep_marks, fallback_and_root, contextual_keymaps, structural_keymaps, contextual_keymaps_picker,
                     discovered_after_resize, scope_rejected, scope_timeout, discovery_timeout,
                     report_after_picker_failure, shutdown_with_child):
            root = parent / case.__name__
            with case_environment(root, git, rg):
                project = root / "repo"
                init(project)
                case(args.binary, project)
    print("Blood Marrow picker PTY checks passed")


if __name__ == "__main__":
    main()
