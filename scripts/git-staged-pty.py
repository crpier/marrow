#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""HEAD → index review against real Git in isolated, disposable worktrees."""

import argparse
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile


spec = importlib.util.spec_from_file_location("marrow_diff", Path(__file__).with_name("git-diff-pty.py"))
diff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diff)
Repo, NAME, ESC = diff.git_pty.Repo, diff.NAME, diff.ESC
HEADER = "HEAD → Index (read-only)"


def screen(marrow):
    return "\n".join(marrow.screen.display)


def unchanged(r, expected, index):
    assert r.index.read_bytes() == index
    assert not r.index.with_suffix(".lock").exists()
    for name, data in expected.items():
        path = r.repo / name
        if data is None:
            assert not path.exists() and not path.is_symlink(), name
        else:
            assert path.read_bytes() == data, name


def mixed(binary, r):
    # Commit exact removed lines including CRLF, a tab, and an unterminated
    # tail. Configure hostile diff/clean drivers only AFTER fixture writes.
    attack = b"\x1b]52;c;MARROW-STAGED-WIRE\x07"
    old = b"shared context\nremoved_exact\r\n\tBASE " + attack + b"\nend_without_lf"
    staged = b"shared context\nadded_index\r\nstaged final\n"
    working = b"working disk only\n"
    names = ("a-gone.txt", "b-old-name.txt", "c-unstaged.txt", "z-conflict.txt", "binary.txt")
    for name in names:
        (r.repo / name).write_bytes(b"old name contents\n")
    (r.repo / ".gitattributes").write_text("*.txt diff=spy filter=spy\n")
    r.path.write_bytes(old)
    r.git("add", ".")
    r.git("commit", "-qm", "Exact removals")
    (r.repo / names[0]).unlink()
    (r.repo / names[1]).rename(r.repo / "y-new-name.txt")
    r.path.write_bytes(staged)
    (r.repo / "z-add.txt").write_bytes(b"index only addition\n")
    (r.repo / "binary.txt").write_bytes(b"not\0text\n")
    r.git("add", "-A", "--", NAME, names[0], names[1], "y-new-name.txt", "z-add.txt", "binary.txt")
    r.path.write_bytes(working)
    (r.repo / names[2]).write_bytes(b"disk not staged\n")
    (r.repo / "z-intent.txt").write_bytes(b"intent only\n")
    r.git("add", "-N", "z-intent.txt")
    base_oid = r.git("rev-parse", f"HEAD:{names[3]}").strip()
    zero = b"0" * len(base_oid)
    conflict = b"0 " + zero + b"\t" + names[3].encode() + b"\n"
    for stage in (b"1", b"2", b"3"):
        conflict += b"100644 " + base_oid + b" " + stage + b"\t" + names[3].encode() + b"\n"
    subprocess.run([r.real_git, "update-index", "--index-info"], input=conflict, check=True,
                   timeout=5, cwd=r.repo, env=r.env, capture_output=True)
    spy = r.root / "external-ran"
    script = r.root / "spy"
    script.write_text(f"#!/bin/sh\n: > {shlex.quote(str(spy))}\nexit 1\n")
    script.chmod(0o700)
    for key in ("diff.external", "diff.spy.textconv", "filter.spy.clean"):
        r.git("config", key, str(script))
    disk = {NAME: working, names[0]: None, names[1]: None, names[2]: b"disk not staged\n",
            "y-new-name.txt": b"old name contents\n", "z-add.txt": b"index only addition\n"}
    index = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.see("working disk only")
        marrow.send(b"qaA MACRO" + ESC + b"quA UNSAVED" + ESC)
        marrow.see("working disk only UNSAVED")
        marrow.send(b":gitdiffall --staged\r")
        marrow.see(HEADER)
        marrow.see("Staged changes")
        marrow.see("added_index")
        for name in (names[0], names[1], "y-new-name.txt", "z-add.txt"):
            marrow.see(name)
        for missing in ("working disk", "UNSAVED", names[2], names[3], "binary.txt", "z-intent.txt"):
            assert missing not in screen(marrow), (missing, screen(marrow))
        y, x = diff.row_with(marrow, "removed_exact")
        assert diff.cell_at(marrow, y, x).bg == "48384b"
        y, x = diff.row_with(marrow, "added_index")
        assert diff.cell_at(marrow, y, x).bg == "3b474a"
        assert attack not in marrow.output and not spy.exists()
        marrow.send(b"gg]c")
        marrow.cursor_on("r")
        marrow.send(b"/removed_exact\r")
        marrow.cursor_on("r")
        marrow.send(b"0v12ly")
        marrow.status("NORMAL", dirty=False, position="2:1")
        marrow.send(b"ciw:qa!\r@a" + ESC + b"@axg.g,pu\x12")
        marrow.see(HEADER)
        marrow.send(b":w forbidden.txt\r")
        marrow.see("is read-only")
        marrow.send(b":wa\r")
        marrow.see("is read-only")
        marrow.send(b":%s/removed_exact/FAIL/\r")
        marrow.see("is read-only")
        marrow.send(b"\x17v")
        marrow.see("Git diff requires its own window")
        assert not (r.repo / "forbidden.txt").exists()
        unchanged(r, disk, index)
        marrow.send(b"gf")
        marrow.see("working disk only UNSAVED")
        marrow.see("[3*]")
        marrow.send(b"0P")
        marrow.see("removed_exactworking disk only UNSAVED")
        marrow.send(b"u:q\r")
        marrow.see(HEADER)
        marrow.send(b"gT:buffers\r")
        marrow.see("Open Buffers")
        marrow.send(b"Git diff")
        marrow.see("removed_exact")
        marrow.send(b"\x16")
        marrow.see("requires its own window")
        marrow.send(b"\t")
        diff.wait_absent(marrow, "requires its own window")
        marrow.send(b"\r")
        marrow.see("requires its own window")
        marrow.send(b"\x1a\r")
        marrow.see(HEADER)
        marrow.send(b"99[f")
        marrow.see("old name contents")
        marrow.send(b"gf")
        marrow.see("No safe existing working file")
        assert not (r.repo / names[0]).exists()
        marrow.send(b"2]f")
        marrow.see("added_index")
        # A symlink does not become an editable alias even for a loaded path.
        outside = r.root / "outside"
        outside.write_bytes(b"private outside\n")
        r.path.unlink()
        r.path.symlink_to(outside)
        marrow.send(b"gf")
        marrow.see("No safe existing working file")
        assert outside.read_bytes() == b"private outside\n" and r.path.is_symlink()
        r.path.unlink()
        r.path.write_bytes(working)
        marrow.send(b":q\r")
        marrow.see("working disk only")
        diff.wait_absent(marrow, HEADER)
        marrow.send(b":buffers\r")
        marrow.see("Open Buffers")
        assert "Git diff ·" not in screen(marrow)
        marrow.send(b"\x03")
        marrow.status("NORMAL", dirty=True)
        marrow.send(b"u:qa\r")
        marrow.finish()
    unchanged(r, disk, index)
    assert r.staged() == staged and not spy.exists()


def unborn(binary, r):
    shutil.rmtree(r.repo / ".git")
    r.git("init", "--template=", "-q")
    working = b"unborn working fixture\n"
    r.path.write_bytes(working)
    extra = r.repo / "a-added.txt"
    extra.write_bytes(b"unborn staged first\n")
    r.git("add", "--", extra.name)
    index = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.see("unborn working fixture")
        marrow.send(b"0lll:gitdiffall --staged --here --no-tree --side-by-side\r")
        marrow.see(HEADER)
        marrow.see("unborn staged first")
        marrow.see("╱╱")
        marrow.cursor_on("u")
        assert marrow.screen.cursor.x > marrow.screen.columns // 2
        assert "Staged changes" not in screen(marrow)
        # A working file not already in the Store is also opened in a real tab.
        marrow.send(b"gf")
        marrow.see("[2*]")
        marrow.status("NORMAL", buffer=extra.name, dirty=False)
        marrow.send(b":q\r")
        marrow.see(HEADER)
        marrow.send(b":close\r")
        marrow.status("NORMAL", buffer="[tracked].txt", position="1:4", dirty=False)
        marrow.send(b":gitdiff --staged\r")
        marrow.see("Unsupported Git diff option")
        marrow.send(b"\x03:qa\r")
        marrow.finish()
    unchanged(r, {NAME: working, extra.name: b"unborn staged first\n"}, index)


def stale_refresh(binary, r):
    r.git("add", "--", NAME)
    stable = r.path.read_bytes()
    # Stop in a real Git worker after it has captured HEAD/index metadata.
    shim = r.tools / "git"
    gate = shlex.quote(str(r.gate))
    pause = shlex.quote(shutil.which("sleep", path=os.defpath) or "/bin/sleep")
    shim.write_text(f'''#!/bin/sh
if [ -f {gate}/arm ]; then
    for word do
        if [ "$word" = diff ]; then
            : > {gate}/entered
            while [ -f {gate}/arm ]; do {pause} 0.02; done
            break
        fi
    done
fi
exec {shlex.quote(r.real_git)} "$@"
''')
    extra = r.repo / "z-stale.txt"
    extra.write_bytes(b"initial staged other\n")
    r.git("add", "--", extra.name)
    initial = r.index.read_bytes()
    with r.editor(binary, NAME) as marrow:
        marrow.status("NORMAL", dirty=False)
        r.arm()
        try:
            marrow.send(b":gitdiffall --staged\r")
            marrow.wait(lambda: (r.gate / "entered").exists(), "worker entered staged scan")
            marrow.send(b"iignored" + ESC + b"iCANCEL TAIL")
            marrow.see("Git diff canceled")
        finally:
            r.release()
        marrow.send(b":gitdiffall --staged\r")
        marrow.see(HEADER)
        diff.wait_absent(marrow, "CANCEL TAIL")
        unchanged(r, {NAME: stable, extra.name: b"initial staged other\n"}, initial)
        marrow.send(diff.CTRL_H + b"j")
        marrow.wait(lambda: extra.name in marrow.screen.display[marrow.screen.cursor.y], "selected second path")
        r.arm()
        try:
            marrow.send(b":gitdiffrefresh\r")
            marrow.wait(lambda: (r.gate / "entered").exists(), "worker entered scan before index update")
            extra.write_bytes(b"refreshed staged second\n")
            r.git("add", "--", extra.name)
        finally:
            r.release()
        marrow.see("HEAD or index changed")
        marrow.send(b":gitdiffrefresh\r")
        marrow.see("Refreshed Staged changes")
        marrow.wait(lambda: extra.name in marrow.screen.display[marrow.screen.cursor.y], "refresh retains sidebar selection")
        marrow.send(b"\r")
        marrow.see("refreshed staged second")
        marrow.send(b"[f")
        marrow.see("SAVED FIVE")
        marrow.send(diff.CTRL_H + b"j")
        marrow.wait(lambda: extra.name in marrow.screen.display[marrow.screen.cursor.y], "reselected second path")
        tree = r.git("write-tree").strip().decode()
        initial = r.index.read_bytes()
        r.arm()
        try:
            marrow.send(b":gitdiffrefresh\r")
            marrow.wait(lambda: (r.gate / "entered").exists(), "worker entered staged refresh")
            # Update HEAD without changing the index or the working files.
            head = r.git("rev-parse", "HEAD").strip().decode()
            commit = r.git("commit-tree", tree, "-p", head, "-m", "Fixture HEAD advance").strip().decode()
            r.git("update-ref", "HEAD", commit, head)
            assert r.index.read_bytes() == initial
        finally:
            r.release()
        marrow.see("HEAD or index changed")
        marrow.see("SAVED FIVE")
        marrow.send(b"j")
        diff.wait_absent(marrow, "HEAD or index changed")
        marrow.send(b"\r")
        marrow.see("HEAD or index changed")
        marrow.send(b":gitdiffrefresh\r")
        marrow.see("Current file is no longer in Staged changes")
        marrow.see("SAVED FIVE")
        marrow.send(diff.CTRL_L + b":q\r")
        diff.wait_absent(marrow, HEADER)
        marrow.send(b":qa\r")
        marrow.finish()
    unchanged(r, {NAME: stable, extra.name: b"refreshed staged second\n"}, initial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = args.binary.absolute()  # Preserve the verify launcher symlink and its argv[0].
    git = shutil.which("git")
    if not git:
        parser.error("real Git is required on the isolated PATH")
    git = str(Path(git).resolve(strict=True))
    for test in (mixed, unborn, stale_refresh):
        with tempfile.TemporaryDirectory(prefix="marrow-staged-pty.") as root:
            test(str(binary), Repo(Path(root).resolve(), git))
    print("Blood staged Git PTY passed")


if __name__ == "__main__":
    main()
