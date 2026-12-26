#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Offline project explorer checks against an actual Blood release binary."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("marrow_windows_pty", Path(__file__).with_name("windows-pty.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)
Pty = windows.Pty
ALT = windows.ALT
ESC = b"\x1b"
EXACT = b"\x14\x14"  # Fuzzy → Regex → Exact, including absolute-path filters.
LEFT = b"\x17h"
RIGHT = b"\x17l"


def command(marrow, text):
    marrow.send(b":" + text.encode() + b"\r")


def status(marrow, name, position=None, *, dirty=False, mode="NORMAL"):
    marrow.status(mode, position=position, dirty=dirty, buffer=name)


def listing(marrow, width):
    return [row[:width] for row in marrow.screen.display[1:-1]]


def sees_left(marrow, text, width):
    marrow.wait(lambda: any(text in row for row in listing(marrow, width)), f"{text!r} in the Explorer pane")


def quit_marrow(marrow):
    command(marrow, "qa!")
    marrow.finish()


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, stdout=subprocess.PIPE).stdout


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def init(root):
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Marrow Explorer Fixture")
    git(root, "config", "user.email", "fixture@invalid.example")
    git(root, "config", "core.hooksPath", "/dev/null")
    excludes = root.parent / "global-excludes"
    write(excludes, "glob-hidden.txt\n")
    git(root, "config", "core.excludesFile", str(excludes))
    write(root / ".gitignore", "ignored/\nrule-hidden.txt\n*.tmp\n!notignored.tmp\n")
    write(root / ".gitattributes", "top.txt filter=explorer-spy\n")
    write(root / ".git/info/exclude", "info-hidden.txt\n")
    write(root / "origin.txt", "ORIGIN CONTENT\n")
    write(root / "top.txt", "TOP CONTENT\n")
    write(root / "ignored/kept.txt", "TRACKED EXCEPTION\n")
    write(root / "ignored/tohide.txt", "IGNORED CHILD\n")
    write(root / "a-dir/deep/case.txt", "NESTED CONTENT\n")
    write(root / "a-dir/deep/sibling.txt", "SIBLING CONTENT\n")
    write(root / "a-dir/.gitignore", "inner-hidden.txt\n")
    write(root / "a-dir/inner-hidden.txt", "NESTED IGNORE\n")
    for name in (".hidden", "rule-hidden.txt", "info-hidden.txt", "glob-hidden.txt", "notignored.tmp"):
        write(root / name, "FIXTURE\n")
    git(root, "add", "--", ".")
    git(root, "add", "-f", "--", "ignored/kept.txt")
    git(root, "commit", "-qm", "fixture")
    write(root / "a-dir/deep/case.txt", "NESTED CONTENT STAGED\n")
    git(root, "add", "--", "a-dir/deep/case.txt")
    write(root / "a-dir/deep/case.txt", "NESTED CONTENT WORKING\n")
    write(root / "top.txt", "TOP CONTENT LOCAL\n")
    write(root / "untracked.txt", "UNTRACKED CONTENT\n")
    (root / "alias.txt").symlink_to(root / "origin.txt")
    (root / "escape-dir").symlink_to(root.parent, target_is_directory=True)
    os.mkfifo(root / "fifo.txt")
    write(root / "bad\x1b]52;c;EXPLORER-POISON\x07.txt", "not selectable")
    write(root / "bidi\u202eUNSAFE.txt", "not selectable")
    with open(os.fsencode(root) + b"/byte-\xff.txt", "wb") as handle:
        handle.write(b"not selectable")


def snapshot(root):
    files = {}
    for folder, dirs, names in os.walk(os.fsencode(root)):
        if b".git" in dirs:
            dirs.remove(b".git")
        for name in (*dirs, *names):
            target = Path(os.fsdecode(os.path.join(folder, name)))
            key = target.relative_to(root)
            if target.is_symlink():
                files[key] = ("link", target.readlink())
            elif target.is_file():
                files[key] = ("file", target.read_bytes())
            else:
                files[key] = ("other", target.lstat().st_mode)
    return files, (root / ".git/index").read_bytes()


def browse(binary, root):
    spy = root.parent / "filter-executed"
    git(root, "config", "filter.explorer-spy.clean", f": > {shlex.quote(str(spy))}; exec /bin/cat")
    before = snapshot(root)
    with Pty(binary, root, "origin.txt", columns=120, rows=18) as marrow:
        status(marrow, "origin.txt")
        command(marrow, "split")
        marrow.see("─")
        marrow.send(b" e")
        status(marrow, "Explorer", "1:1")
        width = marrow.screen.display[1].index("│")
        assert 18 <= width <= 36
        assert all(row[width] == "│" for row in marrow.screen.display[1:-1])
        assert sum("ORIGIN CONTENT" in row[width + 1:] for row in marrow.screen.display) == 2
        assert [row.strip() for row in listing(marrow, width) if row.strip()][0].endswith("●")
        assert any("a-dir" in row and "●" in row for row in listing(marrow, width))
        assert any("top.txt" in row and "○" in row for row in listing(marrow, width))
        assert any("untracked.txt" in row and "?" in row for row in listing(marrow, width))
        for absent in ("rule-hidden", "glob-hidden", "info-hidden", "alias.txt", "escape-dir", "fifo.txt", "UNSAFE", "byte-"):
            assert not any(absent in row for row in listing(marrow, width)), marrow.screen.display
        assert b"EXPLORER-POISON" not in marrow.output
        sees_left(marrow, ".hidden", width)
        sees_left(marrow, "notignored.tmp", width)

        marrow.send(b"j\r")
        sees_left(marrow, "kept.txt", width)
        assert not any("tohide" in row for row in listing(marrow, width))
        marrow.send(b"gg\r")
        sees_left(marrow, "deep", width)
        assert not any("inner-hidden" in row for row in listing(marrow, width))
        marrow.send(b"gg2l" + RIGHT)
        status(marrow, "origin.txt", "1:1")
        marrow.send(b" e")
        status(marrow, "Explorer", "1:3")
        assert sum("ORIGIN CONTENT" in row[width + 1:] for row in marrow.screen.display) == 2

        # Open the deeply nested file from a file window, not from Explorer.
        # The visible tree reveals its branch; do not move the editing caret.
        marrow.send(RIGHT)
        status(marrow, "origin.txt")
        command(marrow, "e a-dir/deep/case.txt")
        status(marrow, "case.txt", "1:1")
        sees_left(marrow, "sibling.txt", width)
        marrow.wait(lambda: marrow.screen.cursor.x > width, "typing focus remains in editor")
        line = next(i for i, row in enumerate(marrow.screen.display) if "case.txt" in row[:width] and i > 0)
        name = marrow.screen.display[line].index("case.txt")
        assert marrow.screen.buffer[line][name].bg == "1e2030"
        marrow.send(b"iDIRTY " + ESC)
        status(marrow, "case.txt", dirty=True)
        marrow.send(LEFT)
        status(marrow, "Explorer", "1:3")
        marrow.send(b"gf")
        status(marrow, "Explorer", "3:1")
        marrow.cursor_on("c")
        marrow.send(b"\rdd:w\r")  # The accepting burst must not touch the destination.
        status(marrow, "case.txt", dirty=True)
        marrow.see("DIRTY NESTED CONTENT WORKING")
        marrow.send(b"\x0f")
        status(marrow, "Explorer", "3:1")
        marrow.cursor_on("c")

        # Motion/search/Visual and ordinary registers see exact filename bytes.
        marrow.send(b"/" + EXACT + b"case.txt\r")
        marrow.see("1/1")
        status(marrow, "Explorer", "3:1")
        marrow.cursor_on("c")
        marrow.send(b"0v3ly" + RIGHT)
        status(marrow, "case.txt", dirty=True)
        marrow.send(b"0P")
        marrow.see("caseDIRTY NESTED")
        marrow.send(b"u")
        marrow.wait(lambda: not any("caseDIRTY" in row for row in marrow.screen.display), "undo filename put")
        marrow.send(LEFT)
        status(marrow, "Explorer")
        command(marrow, "w danger.txt")
        marrow.see("Explorer has no backing text file")
        marrow.send(b"iTYPEAHEAD:q!\r")
        status(marrow, "Explorer", mode="INSERT", dirty=True)
        marrow.send(ESC)
        status(marrow, "Explorer", dirty=True)
        marrow.send(b"u")
        status(marrow, "Explorer")
        assert not (root / "danger.txt").exists()
        quit_marrow(marrow)
    assert snapshot(root) == before
    assert not spy.exists(), "refresh must not run a configured clean filter"


def tabs_and_refresh(binary, root):
    plain = root.parent / "plain"
    plain.mkdir()
    write(plain / "ordinary.txt", "PLAIN CONTENT\n")
    write(plain / ".dot", "DOT\n")
    write(plain / "folder/tucked.txt", "TUCKED CONTENT\n")
    with Pty(binary, root, "origin.txt", columns=120, rows=20) as marrow:
        status(marrow, "origin.txt")
        marrow.send(b" E")
        status(marrow, "Explorer", "1:1")
        marrow.send(b"\r")
        marrow.see("deep")
        marrow.send(b"j\r")
        marrow.see("sibling.txt")
        marrow.send(b"j\r")
        status(marrow, "case.txt")
        marrow.send(b"\x0f")
        status(marrow, "Explorer", "3:1")
        marrow.send(ALT)
        status(marrow, "case.txt")
        marrow.send(ALT)
        status(marrow, "Explorer", "3:1")
        marrow.send(b"]b")
        status(marrow, "case.txt")
        marrow.send(b"[b")
        status(marrow, "Explorer", "3:1")
        command(marrow, "buffers")
        marrow.see("Open Buffers")
        marrow.send(EXACT + str(root).encode())
        marrow.see("Exact")
        marrow.see("Explorer")
        marrow.send(b"\r")
        status(marrow, "Explorer", "3:1")

        command(marrow, "tabnew origin.txt")
        status(marrow, "origin.txt")
        marrow.send(b" e")
        status(marrow, "Explorer", "1:1")
        assert all("sibling.txt" not in row for row in marrow.screen.display)
        marrow.send(b"gT")
        status(marrow, "Explorer", "3:1")
        marrow.see("sibling.txt")
        command(marrow, "tabnew " + str(plain / "ordinary.txt"))
        status(marrow, "ordinary.txt")
        marrow.send(b" e")
        status(marrow, "Explorer", "1:1")
        width = marrow.screen.display[1].index("│")
        sees_left(marrow, ".dot", width)
        marrow.send(b"\r")
        sees_left(marrow, "tucked.txt", width)
        write(plain / "fresh.txt", "FRESH\n")
        assert all("fresh.txt" not in row for row in listing(marrow, width))
        command(marrow, "e")
        sees_left(marrow, "fresh.txt", width)
        sees_left(marrow, "tucked.txt", width)

        # A pin overrides the focused file; clearing it lets the original
        # registered Explorer buffer and its expanded position be reused.
        command(marrow, "project " + str(root / "a-dir"))
        marrow.see("Project pinned:")
        marrow.send(b" e")
        sees_left(marrow, "deep", width)
        assert all("tucked.txt" not in row for row in listing(marrow, width))
        marrow.send(RIGHT)
        status(marrow, "ordinary.txt")
        command(marrow, "project!")
        marrow.see("Project scope follows")
        marrow.send(b" e")
        sees_left(marrow, "tucked.txt", width)
        assert marrow.screen.display[1].count("│") == 1
        quit_marrow(marrow)


def refusals(binary, root):
    # The Git process wrapper can hold one status call while Marrow handles Escape
    # or SIGWINCH. The real invocation is offline and uses no system config.
    gate = root.parent / "gate"
    write(root / "race.txt", "ORIGINAL RACE ENTRY\n")
    with patch.dict(os.environ, {"EXPLORER_GATE": str(gate)}):
        with Pty(binary, root, "origin.txt", columns=120, rows=15) as marrow:
            status(marrow, "origin.txt")
            gate.touch()
            marrow.send(b" e")
            marrow.see("Reading Explorer")
            marrow.wait(lambda: gate.with_suffix(".started").exists(), "held git status")
            marrow.send(b"\x03dd:q!\r")  # Escape followed by text can encode Alt.
            marrow.see("Explorer request canceled")
            gate.unlink()
            marrow.wait(lambda: gate.with_suffix(".released").exists(), "old process released")
            command(marrow, "buffers")
            marrow.see("Open Buffers")
            assert all("Explorer " not in row for row in marrow.screen.display[2:-1])
            marrow.send(b"\x03")
            status(marrow, "origin.txt")
            assert all("│" not in row for row in marrow.screen.display)

            gate.with_suffix(".started").unlink()
            gate.touch()
            marrow.send(b" e")
            marrow.wait(lambda: gate.with_suffix(".started").exists(), "second held git status")
            marrow.resize(28, 8)
            marrow.see("Explorer request cance")
            gate.unlink()
            marrow.send(b" e")
            marrow.see("sidebar:")
            status(marrow, "gin.txt", "1:1")
            marrow.resize(120, 15)
            status(marrow, "origin.txt", "1:1")
            marrow.send(b" E")
            status(marrow, "Explorer")
            marrow.send(b"/" + EXACT + b"race.txt\r")
            marrow.see("1/1")
            status(marrow, "Explorer")
            marrow.cursor_on("r")
            (root / "race.txt").rename(root / "race-old.txt")
            (root / "race.txt").symlink_to(root / "origin.txt")
            marrow.send(b"\r")
            marrow.see("path changed or is unsafe")
            status(marrow, "Explorer")
            command(marrow, "buffers")
            marrow.see("Open Buffers")
            marrow.see("2/2")  # The preview still shows the stale listing, not a loaded file.
            assert all("race.txt" not in row[:marrow.screen.columns // 2] for row in marrow.screen.display[2:-2])
            marrow.send(b"\x03")
            status(marrow, "Explorer")
            command(marrow, "e")
            marrow.see("race-old.txt")
            assert all("race.txt" not in row for row in marrow.screen.display)
            quit_marrow(marrow)
    assert (root / "race-old.txt").read_text() == "ORIGINAL RACE ENTRY\n"
    assert (root / "race.txt").is_symlink()


def changes(binary, root):
    before = snapshot(root)
    with Pty(binary, root, "top.txt", columns=152, rows=18) as marrow:
        status(marrow, "top.txt")
        command(marrow, "gitdiffall --here --tree")
        marrow.see("Changes")
        marrow.send(b" e")
        status(marrow, "Space E Explorer", mode="CHANGES")
        marrow.send(b" E")
        status(marrow, "Explorer")
        marrow.see("Changes")
        marrow.send(b" e")
        status(marrow, "Space E Explorer", mode="CHANGES")
        marrow.send(b"\x1b[108;5u")  # Ctrl-l
        status(marrow, "top.txt")
        quit_marrow(marrow)
    assert snapshot(root) == before



REPEAT_ENTER = b"\x1b[13;1:2u"


def clean_git(root, files):
    root.mkdir()
    git(root, "init", "-q")
    for path, data in files.items():
        output = root / path
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    if files:
        git(root, "add", "--", ".")
        return (root / ".git/index").read_bytes()
    return None


def enter_review(marrow, tail=b""):
    marrow.send(b":w\r" + tail)
    marrow.wait(lambda: any("Enter Apply all" in row or "Enter Check plan" in row for row in marrow.screen.display),
             "visible Explorer plan choices")


def keep_open(marrow, frames=3):
    for _ in range(frames):
        marrow.read(0.055)
    assert marrow.child.poll() is None


def normal(marrow, name="Explorer", *, dirty=False):
    status(marrow, name, dirty=dirty)


def rename_plans(binary, root):
    first, second = b"A\r\n\x00\xfforiginal", "B café\n".encode()
    index = clean_git(root, {"old_a.txt": first, "old_b.txt": second})
    pending = {"old_a.txt": ("a.txt", first), "old_b.txt": ("b.txt", second)}
    (root / "old_a.txt").chmod(0o751)
    (root / "old_b.txt").chmod(0o640)
    before = {name: (root / name).stat() for name in pending}
    supported = sys.platform.startswith("linux")
    with Pty(binary, root, "old_b.txt", columns=112, rows=16) as marrow:
        normal(marrow, "old_b.txt")
        marrow.send(b" E")
        normal(marrow)
        marrow.send(b"\x16j3ld")
        normal(marrow, dirty=True)
        marrow.send(b"sk:w")
        marrow.see("Keymaps: Explorer")
        marrow.see("Review pending filesystem changes")
        marrow.send(b"\r")
        marrow.see("Ctrl-c: return to Explorer")
        marrow.send(b"\x03")
        normal(marrow, dirty=True)
        marrow.send(b"\x13\r")
        marrow.see("old_a.txt → a.txt")
        marrow.send(b"q\r")
        marrow.wait(lambda: all("old_a.txt → a.txt" not in row for row in marrow.screen.display),
                    "q dismissed Explorer review")
        normal(marrow, dirty=True)
        assert (root / "old_a.txt").read_bytes() == first and not (root / "a.txt").exists()
        enter_review(marrow)
        marrow.see("old_a.txt → a.txt")
        marrow.see("old_b.txt → b.txt")
        marrow.send(b"j")
        marrow.wait(lambda: "old_b.txt → b.txt" in "\n".join(marrow.screen.display[:8]) and
                 not any("old_a.txt → a.txt" in row for row in marrow.screen.display), "review scrolled to second rename")
        marrow.send(b"g")
        status(marrow, "Explorer", "2:1", dirty=True)
        marrow.send(b"u")
        normal(marrow)
        marrow.see("old_b.txt")
        marrow.send(b"\x12")
        normal(marrow, dirty=True)
        marrow.send(b"u")
        normal(marrow)
        marrow.send(b"ggcwrenamed" + ESC)
        normal(marrow, dirty=True)
        marrow.see("renamed.txt")
        enter_review(marrow)
        marrow.see("old_a.txt → renamed.txt")
        # Introduce a destination after the review was painted. Atomic
        # no-replace is mandatory even on a backend without a rename primitive.
        (root / "renamed.txt").write_bytes(b"not ours")
        marrow.send(b"\r")
        marrow.see("Destination exists")
        assert (root / "renamed.txt").read_bytes() == b"not ours"
        (root / "renamed.txt").unlink()
        if not supported:
            enter_review(marrow)
            marrow.send(b"\r")
            marrow.see("Atomic no-replace rename unavailable")
            normal(marrow, dirty=True)
        command(marrow, "e")
        marrow.see("pending plan")
        marrow.send(b"]b")
        normal(marrow, "old_b.txt")
        command(marrow, "qa")
        marrow.see("s Save · d Discard")
        marrow.send(b"s")
        marrow.see("Explorer plan")
        marrow.see("old_a.txt → renamed.txt")
        assert not (root / "renamed.txt").exists()
        marrow.send(b"\x03")
        normal(marrow, dirty=True)
        normal(marrow, dirty=True)
        command(marrow, "e!")
        normal(marrow)
        marrow.see("old_a.txt")
        if supported:
            marrow.send(b"gg\x16j3ld")
            normal(marrow, dirty=True)
            enter_review(marrow, b"\rdd")  # The review-opening burst cannot approve or add edits.
            marrow.see("old_a.txt → a.txt")
            marrow.see("old_b.txt → b.txt")
            marrow.send(b"\r\x03")  # Cancel an approval before the input is idle.
            normal(marrow, dirty=True)
            for old, (new, data) in pending.items():
                assert (root / old).read_bytes() == data and not (root / new).exists()
            enter_review(marrow)
            marrow.send(b"\rdd")  # A separate approval works, but its tail must not edit the listing.
            marrow.see("Applied 2 Explorer operation(s)")
            normal(marrow)
            marrow.wait(lambda: not any("old_a.txt" in row or "old_b.txt" in row
                                    for row in marrow.screen.display[1:-1]), "published names replace original rows")
            marrow.send(b"G\r")
            normal(marrow, "b.txt")
            marrow.see("B café")
        quit_marrow(marrow)
    names = {".git"}
    for old, (new, data) in pending.items():
        name = new if supported else old
        names.add(name)
        actual = (root / name).stat()
        original = before[old]
        assert (actual.st_dev, actual.st_ino) == (original.st_dev, original.st_ino)
        assert stat.S_IMODE(actual.st_mode) == stat.S_IMODE(original.st_mode)
        assert (root / name).read_bytes() == data
    assert {p.name for p in root.iterdir()} == names
    assert (root / ".git/index").read_bytes() == index


def creation_freshness(binary, root):
    root.mkdir()
    with Pty(binary, root, columns=112, rows=16) as marrow:
        normal(marrow, "[No Name]")
        marrow.send(b" E")
        marrow.see("(empty)")
        marrow.send(b"okeep file" + ESC)
        normal(marrow, dirty=True)
        enter_review(marrow, b"\r\rdd")
        marrow.see("Create file  keep file")
        assert list(root.iterdir()) == []
        marrow.send(REPEAT_ENTER)
        keep_open(marrow)
        assert list(root.iterdir()) == []
        marrow.resize(15, 3)
        marrow.send(b"\r")  # The old visible choice cannot approve at the new size.
        marrow.see("Esc Cancel")
        marrow.send(b"\r")
        keep_open(marrow)
        assert list(root.iterdir()) == []
        marrow.resize(112, 16)
        marrow.see("Enter Apply all")
        assert list(root.iterdir()) == []
        # Focus loss cancels a visible review, including a queued approval.
        marrow.send(b"\x1b[O\r")
        normal(marrow, dirty=True)
        assert list(root.iterdir()) == []
        marrow.send(b"\x1b[I")
        enter_review(marrow)
        marrow.send(b"\r\x03")
        normal(marrow, dirty=True)
        assert list(root.iterdir()) == []
        enter_review(marrow)
        marrow.send(b"\rdd:e!\r")
        marrow.see("Applied 1 Explorer operation")
        normal(marrow)
        assert (root / "keep file").read_bytes() == b""
        marrow.send(b"Onew-dir" + ESC)
        normal(marrow, dirty=True)
        enter_review(marrow)
        marrow.see("Create dir   new-dir/")
        marrow.send(b"\r")
        marrow.see("Applied 1 Explorer operation")
        marrow.send(b"ggoinside.txt" + ESC)
        normal(marrow, dirty=True)
        enter_review(marrow)
        marrow.see("Create file  new-dir/inside.txt")
        assert list((root / "new-dir").iterdir()) == []
        marrow.send(b"\r")
        marrow.see("Applied 1 Explorer operation")
        assert (root / "new-dir/inside.txt").read_bytes() == b""
        outside = root.parent / "outside-target"
        outside.write_bytes(b"not ours")
        target = root / "blocked.txt"
        target.symlink_to(outside)
        marrow.send(b"G0oblocked.txt" + ESC)
        normal(marrow, dirty=True)
        enter_review(marrow)
        marrow.send(b"\r")
        marrow.see("Destination exists")
        assert target.is_symlink() and outside.read_bytes() == b"not ours"
        marrow.send(b"u")
        normal(marrow)
        quit_marrow(marrow)


def preserved_draft(binary, root):
    index = clean_git(root, {"a-dir/old_name.txt": b"SOURCE\r\n", "a-dir/sibling.txt": b"SIBLING", "z.txt": b"Z"})
    sibling = root.parent / "other"
    clean_git(sibling, {"other.txt": b"OTHER"})
    with Pty(binary, root, "z.txt", columns=112, rows=16) as marrow:
        normal(marrow, "z.txt")
        marrow.send(b" e")
        normal(marrow)
        marrow.send(b"gg\r")
        marrow.see("sibling.txt")
        marrow.send(b"j0cwnew" + ESC)
        normal(marrow, dirty=True)
        marrow.send(b"gg\r")
        marrow.wait(lambda: not any("sibling.txt" in line for line in marrow.screen.display), "collapsed clean child")
        marrow.see("new.txt")
        marrow.send(RIGHT)
        normal(marrow, "z.txt")
        command(marrow, "e " + str(sibling / "other.txt"))
        normal(marrow, "other.txt")
        marrow.send(b" e")
        normal(marrow)
        marrow.wait(lambda: not any("new.txt" in line for line in marrow.screen.display), "other root")
        marrow.send(RIGHT)
        command(marrow, "e " + str(root / "a-dir/sibling.txt"))
        normal(marrow, "sibling.txt")
        marrow.send(b" e")
        normal(marrow, dirty=True)
        marrow.see("new.txt")
        assert not any("sibling.txt" in line[:38] for line in marrow.screen.display[:-1])
        command(marrow, "tabnew " + str(sibling / "other.txt"))
        normal(marrow, "other.txt")
        marrow.send(b"gT")
        normal(marrow, dirty=True)
        marrow.send(b"u")
        normal(marrow)
        marrow.send(RIGHT)
        marrow.wait(lambda: any("sibling.txt" in line[:38] for line in marrow.screen.display[:-1]), "deferred reveal after undo")
        quit_marrow(marrow)
    assert (root / "a-dir/old_name.txt").read_bytes() == b"SOURCE\r\n"
    assert (root / ".git/index").read_bytes() == index


def refused_plans(binary, root):
    index = clean_git(root, {"parent/victim.txt": b"ORIGINAL", "z.txt": b"Z"})
    outside = root.parent / "outside"
    outside.mkdir()
    write(outside / "untouched.txt", "outside")
    original = root / "parent/victim.txt"
    alias = root / "alias.txt"
    os.link(original, alias)
    with Pty(binary, root, "z.txt", columns=112, rows=16) as marrow:
        normal(marrow, "z.txt")
        marrow.send(b" E")
        normal(marrow)
        marrow.send(b"gg\r")
        marrow.see("victim.txt")
        marrow.send(b"jdd")
        normal(marrow, dirty=True)
        command(marrow, "tabnew alias.txt")
        normal(marrow, "alias.txt")
        marrow.send(b"i!" + ESC)
        normal(marrow, "alias.txt", dirty=True)
        marrow.send(b"gT")
        normal(marrow, dirty=True)
        enter_review(marrow)
        marrow.see("Trash        parent/victim.txt")
        marrow.send(b"\r")
        marrow.see("Unsaved edits in affected buffer")
        assert original.read_bytes() == b"ORIGINAL"
        marrow.send(b"gtu")
        normal(marrow, "alias.txt")
        marrow.send(b"gT")
        normal(marrow, dirty=True)
        saved = original.stat()
        original.write_bytes(b"CHANGED!")  # Same length and restored mtime.
        os.utime(original, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        enter_review(marrow)
        marrow.send(b"\r")
        marrow.see("Source changed")
        assert original.read_bytes() == b"CHANGED!"
        command(marrow, "e!")
        normal(marrow)
        marrow.send(b"ggoescape.txt" + ESC)
        normal(marrow, dirty=True)
        enter_review(marrow)
        (root / "parent").rename(root / "parent-original")
        (root / "parent").symlink_to(outside, target_is_directory=True)
        marrow.send(b"\r")
        marrow.see("Explorer path changed or is unsafe")
        assert not (outside / "escape.txt").exists()
        # Replacing the whole root must not clear the old draft even with :e!.
        moved = root.with_name("moved-repo")
        root.rename(moved)
        root.mkdir()
        command(marrow, "e!")
        keep_open(marrow)  # Do not mistake the preceding apply toast for the refresh reply.
        marrow.see("Explorer path changed or is unsafe")
        normal(marrow, dirty=True)
        quit_marrow(marrow)
    assert (moved / ".git/index").read_bytes() == index
    assert (outside / "untouched.txt").read_bytes() == b"outside"
    assert (moved / "parent-original/victim.txt").read_bytes() == b"CHANGED!"


def refused_renames(binary, root):
    index = clean_git(root, {"parent/old.txt": b"ORIGINAL", "z.txt": b"Z"})
    source = root / "parent/old.txt"
    target = source.with_name("new.txt")
    os.link(source, root / "alias.txt")
    with Pty(binary, root, "z.txt", columns=112, rows=16) as marrow:
        normal(marrow, "z.txt")
        marrow.send(b" E")
        normal(marrow)
        marrow.send(b"gg\r")
        marrow.see("old.txt")
        marrow.send(b"j0cwnew" + ESC)
        normal(marrow, dirty=True)
        command(marrow, "tabnew alias.txt")
        normal(marrow, "alias.txt")
        marrow.send(b"i!" + ESC)
        normal(marrow, "alias.txt", dirty=True)
        marrow.send(b"gT")
        normal(marrow, dirty=True)
        enter_review(marrow)
        marrow.see("parent/old.txt → parent/new.txt")
        marrow.send(b"\r")
        marrow.see("Unsaved edits in affected buffer")
        assert source.read_bytes() == b"ORIGINAL" and not target.exists()
        marrow.send(b"gtu")
        normal(marrow, "alias.txt")
        marrow.send(b"gT")
        normal(marrow, dirty=True)
        saved = source.stat()
        source.write_bytes(b"CHANGED!")
        os.utime(source, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        enter_review(marrow)
        marrow.send(b"\r")
        marrow.see("Source changed")
        assert source.read_bytes() == b"CHANGED!" and not target.exists()
        still = source.stat()
        assert (still.st_dev, still.st_ino) == (saved.st_dev, saved.st_ino)
        normal(marrow, dirty=True)
        command(marrow, "e!")
        normal(marrow)
        marrow.see("old.txt")
        quit_marrow(marrow)
    assert (root / ".git/index").read_bytes() == index


def fake_gio(tools, root, mode):
    """Explicit argv recorder and private fake Trash, never runs a real gio."""
    fake = tools / "gio"
    log = root.parent / "gio.jsonl"
    gate = root.parent / "gio-gate"
    dropped = root.parent / "fake-trash"
    dropped.mkdir()
    fake.write_text(f"#!{sys.executable}\n" + '''import json, os, sys, time
from pathlib import Path
root, log, gate, dropped = [Path(os.environ[key]) for key in ("GIO_ROOT", "GIO_LOG", "GIO_GATE", "GIO_TRASH")]
args = sys.argv[1:]
with log.open("a", encoding="utf-8") as out:
    out.write(json.dumps(args) + "\\n")
if args == ["help", "trash"]:
    sys.exit(0)
assert len(args) == 3 and args[:2] == ["trash", "--"], args
source = Path(args[2])
assert source.is_absolute() and source.resolve(strict=True).is_relative_to(root)
assert source.is_file() and not source.is_symlink()
if os.environ["GIO_TEST_MODE"] == "fail":
    sys.exit(2)
while gate.exists():
    time.sleep(.01)
os.rename(source, dropped / source.name)
''', encoding="utf-8")
    fake.chmod(0o700)
    env = {"GIO_ROOT": str(root), "GIO_LOG": str(log), "GIO_GATE": str(gate), "GIO_TRASH": str(dropped), "GIO_TEST_MODE": mode}
    return env, log, gate, dropped


def trash_partial(binary, root):
    index = clean_git(root, {"victim.txt": b"KEEP EXACT\r\n", "z.txt": b"Z"})
    with Pty(binary, root, "z.txt", columns=112, rows=16) as marrow:
        normal(marrow, "z.txt")
        marrow.send(b" E")
        normal(marrow)
        marrow.send(b"ggddolocal.txt" + ESC)
        normal(marrow, dirty=True)
        enter_review(marrow)
        marrow.see("Trash        victim.txt")
        marrow.send(b"\r")
        marrow.see("gio not on PATH")
        assert not (root / "local.txt").exists()
        assert (root / "victim.txt").read_bytes() == b"KEEP EXACT\r\n"
        quit_marrow(marrow)
    env, log, _, dropped = fake_gio(Path(os.environ["PATH"]), root, "fail")
    with patch.dict(os.environ, env):
        with Pty(binary, root, "z.txt", columns=112, rows=16) as marrow:
            normal(marrow, "z.txt")
            marrow.send(b" E")
            normal(marrow)
            marrow.send(b"ggddolocal.txt" + ESC)
            normal(marrow, dirty=True)
            enter_review(marrow)
            assert not log.exists()
            marrow.send(b"\r")
            marrow.see("Applied 1; remaining plan kept")
            normal(marrow, dirty=True)
            assert (root / "local.txt").read_bytes() == b""
            assert (root / "victim.txt").read_bytes() == b"KEEP EXACT\r\n"
            assert list(dropped.iterdir()) == []
            enter_review(marrow)
            marrow.see("1 operation(s)")
            marrow.see("Trash        victim.txt")
            marrow.send(ESC)
            normal(marrow, dirty=True)
            assert [json.loads(line) for line in log.read_text().splitlines()] == [["help", "trash"],
                ["trash", "--", str(root / "victim.txt")]]
            quit_marrow(marrow)
    assert (root / ".git/index").read_bytes() == index


def delayed_no_replace(binary, root):
    index = clean_git(root, {"a-dir/- victim.txt": b"TRASH EXACT\x00\r\n", "z.txt": b"Z"})
    env, log, gate, dropped = fake_gio(Path(os.environ["PATH"]), root, "succeed")
    gate.touch()
    with patch.dict(os.environ, env):
        with Pty(binary, root, "z.txt", columns=112, rows=16) as marrow:
            normal(marrow, "z.txt")
            marrow.send(b" E")
            normal(marrow)
            marrow.send(b"gg\r")
            marrow.see("- victim.txt")
            marrow.send(b"jddGolater.txt" + ESC)
            normal(marrow, dirty=True)
            enter_review(marrow)
            marrow.see("Create file  later.txt")
            marrow.send(b"\r")
            marrow.see("Applying Explorer plan")
            marrow.wait(lambda: log.exists() and len(log.read_text().splitlines()) >= 2, "fake gio received explicit argv")
            (root / "later.txt").write_bytes(b"not yours")
            marrow.send(b":e!\rdd:qa!\r")
            keep_open(marrow)
            gate.unlink()
            marrow.see("Applied 1; remaining plan kept")
            normal(marrow, dirty=True)
            assert not (root / "a-dir/- victim.txt").exists()
            assert (dropped / "- victim.txt").read_bytes() == b"TRASH EXACT\x00\r\n"
            assert (root / "later.txt").read_bytes() == b"not yours"
            enter_review(marrow)
            marrow.see("1 operation(s)")
            marrow.see("Create file  later.txt")
            marrow.send(ESC)
            normal(marrow, dirty=True)
            quit_marrow(marrow)
    assert (root / ".git/index").read_bytes() == index


def delayed_rename_collision(binary, root):
    index = clean_git(root, {"a-dir/victim.txt": b"TRASH", "old_later.txt": b"RENAME\x00\r\n"})
    source = root / "old_later.txt"
    target = root / "later.txt"
    expected = source.stat()
    env, log, gate, dropped = fake_gio(Path(os.environ["PATH"]), root, "succeed")
    gate.touch()
    with patch.dict(os.environ, env):
        with Pty(binary, root, columns=112, rows=16) as marrow:
            normal(marrow, "[No Name]")
            marrow.send(b" E")
            normal(marrow)
            marrow.send(b"gg\r")
            marrow.see("victim.txt")
            marrow.send(b"jddG04x")
            normal(marrow, dirty=True)
            enter_review(marrow)
            marrow.see("old_later.txt → later.txt")
            marrow.send(b"\r")
            marrow.wait(lambda: log.exists() and len(log.read_text().splitlines()) >= 2, "Trash after rename preflight")
            target.symlink_to("missing.txt")  # Dangling still means a name is taken.
            gate.unlink()
            marrow.see("Applied 1; remaining plan kept")
            marrow.see("Destination exists")
            normal(marrow, dirty=True)
            assert (dropped / "victim.txt").read_bytes() == b"TRASH"
            assert source.read_bytes() == b"RENAME\x00\r\n"
            assert target.is_symlink() and os.readlink(target) == "missing.txt"
            enter_review(marrow)
            marrow.see("1 operation(s)")
            marrow.see("old_later.txt → later.txt")
            target.unlink()
            marrow.send(b"\r")
            marrow.see("Applied 1 Explorer operation(s)")
            normal(marrow)
            assert not source.exists() and target.read_bytes() == b"RENAME\x00\r\n"
            observed = target.stat()
            assert (observed.st_dev, observed.st_ino) == (expected.st_dev, expected.st_ino)
            assert len(log.read_text().splitlines()) == 2  # Do not retry the successful Trash.
            quit_marrow(marrow)
    assert (root / ".git/index").read_bytes() == index


def trash_timeout(binary, root):
    index = clean_git(root, {"victim.txt": b"no permanent deletion"})
    env, log, gate, dropped = fake_gio(Path(os.environ["PATH"]), root, "succeed")
    gate.touch()
    with patch.dict(os.environ, env):
        with Pty(binary, root, "victim.txt", columns=112, rows=16) as marrow:
            normal(marrow, "victim.txt")
            marrow.send(b" E")
            normal(marrow)
            marrow.send(b"dd")
            normal(marrow, dirty=True)
            enter_review(marrow)
            marrow.send(b"\r")
            marrow.see("timed out")
            normal(marrow, dirty=True)
            assert (root / "victim.txt").read_bytes() == b"no permanent deletion"
            assert list(dropped.iterdir()) == []
            assert len(log.read_text().splitlines()) == 2
            quit_marrow(marrow)
    assert (root / ".git/index").read_bytes() == index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda p: str(Path(p).resolve(strict=True)))
    args = parser.parse_args()
    executable = shutil.which("git")
    if executable is None:
        parser.error("Git is required for Explorer fixtures")
    root = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    with tempfile.TemporaryDirectory(prefix="explorer-", dir=root) as temp:
        private = Path(temp).resolve()
        tools = private / "tools"
        tools.mkdir()
        wrapper = tools / "git"
        wrapper.write_text(
            "#!/bin/sh\nexport GIT_CONFIG_NOSYSTEM=1\n"
            'case " $* " in *" status "*)\n'
            'if [ -n "$EXPLORER_GATE" ] && [ -f "$EXPLORER_GATE" ]; then\n'
            '  : > "${EXPLORER_GATE}.started"\n'
            '  while [ -f "$EXPLORER_GATE" ]; do /bin/sleep .02; done\n'
            '  : > "${EXPLORER_GATE}.released"\n'
            'fi;; esac\n'
            f'exec {shlex.quote(executable)} "$@"\n', encoding="utf-8")
        wrapper.chmod(0o700)
        browse_cases = (browse, tabs_and_refresh, refusals, changes)
        plan_cases = (rename_plans, creation_freshness, preserved_draft, refused_plans)
        if sys.platform.startswith("linux"):
            plan_cases += (refused_renames, trash_partial, delayed_no_replace, delayed_rename_collision, trash_timeout)
        for case in browse_cases + plan_cases:
            (tools / "gio").unlink(missing_ok=True)
            env = {"PATH": str(tools), "LANG": "C.UTF-8", "MARROW_LSP": "off"}
            with patch.dict(os.environ, env, clear=True):
                with windows.pty.isolated_case(private, case.__name__) as fixture:
                    root = fixture / "repo"
                    if case in browse_cases:
                        init(root)
                    case(args.binary, root)
    print("explorer PTY passed")


if __name__ == "__main__":
    main()
