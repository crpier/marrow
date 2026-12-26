#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise live index → buffer comparisons in private worktrees using real Git."""

import argparse
import importlib.util
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile


spec = importlib.util.spec_from_file_location("marrow_git", Path(__file__).with_name("git-pty.py"))
git_pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(git_pty)

ESC = git_pty.ESC
NAME = git_pty.NAME
BASE = git_pty.bytes_of(git_pty.BASE)
SAVED = git_pty.bytes_of(git_pty.SAVED)
CTRL_H = b"\x1b[104;5u"
CTRL_L = b"\x1b[108;5u"


def wait_absent(marrow, text):
    marrow.wait(lambda: all(text not in row for row in marrow.screen.display), f"{text!r} absent")


def row_with(marrow, text):
    marrow.see(text)
    return next((y, row.index(text)) for y, row in enumerate(marrow.screen.display) if text in row)


def cell_at(marrow, y, x):
    return marrow.screen.buffer[y][x]


def shared_review(binary, r):
    index = r.index.read_bytes()
    edited = SAVED.replace(b"SAVED FIVE", b"SAVED FIVE LIVE")
    with r.editor(binary, NAME) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"5ggA LIVE" + ESC + b":gitdiff --unified\r")
        marrow.see("Git diff · Index → Working")
        marrow.see("[2*]")
        y, x = row_with(marrow, "row 06")
        assert cell_at(marrow, y, x).bg == "48384b" and "6−" in marrow.screen.display[y]
        y, x = row_with(marrow, "SAVED FIVE LIVE")
        assert cell_at(marrow, y, x).bg == "3b474a" and "5" in marrow.screen.display[y][:x]
        marrow.status("NORMAL", dirty=True, position="5:15")
        assert r.path.read_bytes() == SAVED and r.index.read_bytes() == index and r.staged() == BASE

        # Gaps/removed lines are not working rows. Their index line number is
        # not used by j, the real terminal caret or the document status.
        marrow.send(b"H")
        marrow.status("NORMAL", dirty=True, position="1:1")
        marrow.cursor_on("r")
        marrow.send(b"5gg0kj")
        marrow.status("NORMAL", dirty=True, position="5:1")
        marrow.cursor_on("S")
        marrow.send(b"g/")
        marrow.see("+ SAVED FIVE LIVE")
        marrow.send(ESC + b"g.")
        marrow.see("Save before staging Git hunks")
        marrow.send(b"gT")
        marrow.see("[1*]")
        wait_absent(marrow, "Git diff ·")
        marrow.see("SAVED FIVE LIVE")
        marrow.send(b"u5gg")
        marrow.status("NORMAL", dirty=False, position="5:1")
        wait_absent(marrow, "SAVED FIVE LIVE")
        # Let the ordinary tab receive the settled hunk map before reentering
        # the comparison; the projection must also update off-tab.
        marrow.wait(lambda: any("┃SAVED FIVE" in row for row in marrow.screen.display), "settled ordinary Git map")
        assert r.path.read_bytes() == SAVED and r.index.read_bytes() == index
        marrow.send(b"gt")
        marrow.see("Git diff · Index → Working")
        marrow.see("SAVED FIVE")
        wait_absent(marrow, "SAVED FIVE LIVE")
        marrow.send(b"5ggA LIVE" + ESC)
        marrow.wait(lambda: any("SAVED FIVE LIVE" in row for row in marrow.screen.display), "live patch refreshed after edit")
        marrow.send(b":w\r")
        marrow.see("Wrote")
        assert r.path.read_bytes() == edited and r.index.read_bytes() == index and r.staged() == BASE
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        wait_absent(marrow, "SAVED FIVE LIVE")
        assert r.path.read_bytes() == edited and r.index.read_bytes() == index
        marrow.send(b":q\r")
        marrow.see("SAVED FIVE")
        wait_absent(marrow, "Git diff ·")
        wait_absent(marrow, "[2")
        marrow.status("NORMAL", dirty=True, position="5:1")
        marrow.send(b":qa!\r")
        marrow.finish()


def in_place_and_resize(binary, r):
    # The original index includes an actual ESC/OSC, a C1 control, tab, wide
    # grapheme, CRLF and an unterminated tail. None may execute or turn into
    # fake working bytes. Keep opposite changes to exercise alignment gaps.
    attack = b"\x1b]52;c;MARROW-DIFF-WIRE\x07"
    old = b"INDEX top\r\n\t" + "界".encode() + attack + b"\xc2\x9b only\r\nkept\r\nold EOF"
    saved = b"WORK top\r\nkept\r\nadded\r\nnew EOF"
    r.path.write_bytes(old)
    r.git("--literal-pathspecs", "add", "--", NAME)
    index = r.index.read_bytes()
    r.path.write_bytes(saved)
    with r.editor(binary, NAME) as marrow:
        marrow.send(b"2gg2l:gitdiff --here --side-by-side\r")
        marrow.see("Git diff · Index")
        marrow.see("Working buffer")
        marrow.see("INDEX top")
        marrow.see("old EOF ∅")
        marrow.see("╱╱")
        git_pty.windows.caret(marrow, position="2:3", side="right")
        assert attack not in marrow.output and b"\xc2\x9b only" not in marrow.output
        marrow.resize(28, 8)
        marrow.see("Git diff · Index → Working")
        marrow.status("NORMAL", dirty=False, position="2:3")
        marrow.cursor_on("p")
        marrow.send(b"jA!" + ESC)
        marrow.status("NORMAL", dirty=True, position="3:6")
        marrow.see("added!")
        assert r.path.read_bytes() == saved and r.index.read_bytes() == index
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.resize(150, 23)
        marrow.see("Working buffer")
        marrow.send(b"ggOPREPENDED" + ESC)
        marrow.see("PREPENDED")
        marrow.send(b":close\r")
        wait_absent(marrow, "Git diff ·")
        marrow.status("NORMAL", dirty=True, position="3:3")
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False)
        wait_absent(marrow, "PREPENDED")
        assert r.path.read_bytes() == saved and r.index.read_bytes() == index and r.staged() == old
        marrow.send(b":qa\r")
        marrow.finish()


def changes(binary, r):
    clean = r.repo / "staged-only.txt"
    live = r.repo / "z-live.txt"
    disk = r.repo / "zz-disk.txt"
    gone = r.repo / "a-deleted.txt"
    appeared = r.repo / "y-appeared.txt"
    raw_attr = r.repo / ".gitattributes"
    spy = r.root / "filter-ran"
    raw_attr.write_text("*.txt filter=diff-fixture\n")
    for path in (clean, live, disk, gone, appeared):
        path.write_text("BASELINE\n")
    r.git("add", "--", clean.name, live.name, disk.name, gone.name, appeared.name, raw_attr.name)
    disk.write_text("DISK changes\n")
    gone.unlink()
    (r.repo / "untracked.txt").write_text("untracked\n")
    (r.repo / ".git/info").mkdir(exist_ok=True)
    (r.repo / ".git/info/exclude").write_text("ignored.txt\n")
    (r.repo / "ignored.txt").write_text("ignored\n")
    (r.repo / "binary.txt").write_bytes(b"binary\x00data")
    (r.repo / "link.txt").symlink_to("untracked.txt")
    # Neither scanning nor comparing raw tracked text runs configured filters.
    r.git("config", "filter.diff-fixture.clean", f": > {shlex.quote(str(spy))}; exec /bin/cat")
    index = r.index.read_bytes()
    with r.editor(binary, live.name) as marrow:
        marrow.see("BASELINE")
        marrow.send(b"A UNSAVED" + ESC + b"gD")
        marrow.see("Changes")
        marrow.see("z-live.txt")
        marrow.see("zz-disk.txt")
        marrow.see("BASELINE UNSAVED")
        marrow.send(b"skg.")
        marrow.see("Keymaps: Working diff")
        marrow.see("Stage the current saved hunk")
        marrow.send(b"\r")
        marrow.see("Example: Normal · g.")
        marrow.send(b"\x03")
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        marrow.see("+untracked.txt")
        for name, counts in (("untracked.txt", "+1 −0"), (live.name, "+1 −1"), (disk.name, "+1 −1")):
            assert any(name in row and counts in row for row in marrow.screen.display)
        marrow.see("-a-deleted.txt")
        for name in (clean.name, "ignored.txt", "binary.txt", "link.txt"):
            assert all(name not in row for row in marrow.screen.display)
        assert live.read_bytes() == b"BASELINE\n" and r.index.read_bytes() == index and not spy.exists()
        marrow.send(b"[f")
        marrow.status("NORMAL", buffer="untracked.txt", dirty=False)
        marrow.send(b"A fresh\rsecond line" + ESC)
        marrow.see("untracked fresh")
        marrow.see("+2 −0")
        marrow.send(b"u]f")
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        assert (r.repo / "untracked.txt").read_text() == "untracked\n" and not spy.exists()
        marrow.send(b"99]f")
        marrow.see("DISK changes")
        marrow.status("NORMAL", buffer=disk.name, dirty=False)
        marrow.send(b"[f")
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        marrow.see("BASELINE UNSAVED")
        marrow.send(b"99[f")
        marrow.see("Deleted · Index (read-only)")
        marrow.see("BASELINE")
        marrow.send(b"g/g/")
        marrow.see("Hunk 1/1 · read-only ·")
        marrow.send(b"q")
        marrow.see("Deleted · Index (read-only)")
        marrow.send(b":w\r")
        marrow.see("is read-only")
        marrow.send(b":gitdiffrefresh\r")
        marrow.see("Refreshed Git Changes")
        marrow.send(b"99]f")
        marrow.status("NORMAL", buffer=disk.name, dirty=False)
        marrow.send(b"[f")
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        marrow.see("BASELINE UNSAVED")
        marrow.send(CTRL_H + b"j")
        marrow.wait(lambda: marrow.screen.display[-1].startswith(" CHANGES ") and
                 disk.name in marrow.screen.display[marrow.screen.cursor.y], "selected disk path without moving comparison")
        marrow.send(b"skEnter")
        marrow.see("Keymaps: Changes list")
        marrow.see("Show the selected comparison")
        marrow.send(b"\x03")
        marrow.wait(lambda: marrow.screen.display[-1].startswith(" CHANGES ") and
                    disk.name in marrow.screen.display[marrow.screen.cursor.y], "help retained Changes selection")
        marrow.resize(34, 8)
        marrow.wait(lambda: marrow.screen.display[1].startswith(" Git diff ·") and
                 marrow.screen.display[-1].startswith(" CHANGES "), "narrow sidebar retains input ownership")
        marrow.send(b"iSHOULD NOT EDIT\r")
        marrow.see("Resize to see Changes")
        marrow.resize(150, 23)
        wait_absent(marrow, "SHOULD NOT EDIT")
        appeared.write_bytes(b"new disk-only change\n")
        marrow.send(b":gitdiffrefresh\r")
        marrow.see("Refreshed Git Changes")
        marrow.see(appeared.name)
        marrow.wait(lambda: disk.name in marrow.screen.display[marrow.screen.cursor.y], "refresh retains sidebar selection")
        marrow.send(b":w\r")
        marrow.see("Changes is read-only")
        assert live.read_bytes() == b"BASELINE\n" and r.index.read_bytes() == index and not spy.exists()
        marrow.send(CTRL_L)
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        marrow.send(b" e\r")
        marrow.status("NORMAL", buffer=disk.name, dirty=False)
        marrow.send(b":q\r")
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        marrow.see("BASELINE UNSAVED")
        wait_absent(marrow, "Git diff ·")
        marrow.send(b"u:qa\r")
        marrow.finish()
    assert live.read_bytes() == b"BASELINE\n" and disk.read_bytes() == b"DISK changes\n"
    assert r.index.read_bytes() == index and not spy.exists() and not gone.exists()


def tree(binary, r):
    swapped = r.repo / "swap"
    swapped.write_text("removed file contents\n")
    r.git("add", "--", swapped.name)
    swapped.unlink()
    swapped.mkdir()
    (swapped / "nested.txt").write_text("new nested file\n")
    child = r.repo / "z-dir" / "inside.txt"
    child.parent.mkdir()
    child.write_text("hidden file contents\n")
    with r.editor(binary, NAME) as marrow:
        marrow.see("SAVED FIVE")
        marrow.send(b":gitdiff --tree --here --unified\r")
        marrow.see("▾ nested space")
        marrow.see("▸ z-dir")
        marrow.see("[tracked].txt")
        assert all(child.name not in row for row in marrow.screen.display)
        marrow.send(CTRL_H + b"gg\r")
        marrow.see("▸ nested space")
        marrow.see("-swap")
        marrow.see("▸ swap")
        marrow.send(b"/swap\rn\r")
        marrow.see("nested.txt")
        marrow.send(b":e\r")
        marrow.see("Refreshed Git Changes")
        marrow.wait(lambda: "▾ swap" in marrow.screen.display[marrow.screen.cursor.y][:34],
                    "refresh retains the directory highlight")
        marrow.send(b"gf")
        marrow.see("▾ nested space")
        marrow.wait(lambda: "[tracked].txt" in marrow.screen.display[marrow.screen.cursor.y][:34],
                    "gf expands the compared path")
        marrow.send(CTRL_L + b"]f")
        marrow.see("Deleted · Index (read-only)")
        marrow.see("removed file contents")
        marrow.send(b"2]f")
        marrow.see("hidden file contents")
        marrow.see("▾ z-dir")
        marrow.send(b":gitdiff --no-tree\r")
        wait_absent(marrow, "▾ z-dir")
        marrow.send(b":gitdiff --tree\r")
        marrow.see("▾ z-dir")
        marrow.send(b":q\r")
        marrow.see("SAVED FIVE")
        marrow.send(b":qa!\r")
        marrow.finish()


def hunk_reader(binary, r):
    source = r.repo / "hunk.txt"
    source.write_text("first\n" + "".join(f"removed_{i:04}\n" for i in range(1000)) +
                      "x" * 5000 + "long-row-tail界\nlast\n")
    r.git("add", "--", source.name)
    source.write_bytes(b"first\nlast\n")
    index = r.index.read_bytes()
    with r.editor(binary, source.name) as marrow:
        marrow.see("first")
        marrow.send(b":gitdiffall --here --unified\r")
        marrow.see("Git diff · Index")
        marrow.send(b"g/")
        marrow.see("Hunk 1/1 · read-only")
        marrow.see("removed_0000")
        marrow.send(b"g/")
        marrow.see("Hunk 1/1 · read-only ·")
        marrow.see("Changes")
        marrow.send(b"G$")
        marrow.see("long-row-tail界")
        marrow.send(b"0k")
        marrow.wait(lambda: "removed_0999" in marrow.screen.display[marrow.screen.cursor.y], "last short deletion")
        marrow.resize(75, 15)
        marrow.wait(lambda: marrow.screen.cursor.y < 15 and "removed_0999" in
                    marrow.screen.display[marrow.screen.cursor.y], "hunk caret after resize")
        marrow.send(b"gg")
        marrow.wait(lambda: "removed_0000" in marrow.screen.display[marrow.screen.cursor.y], "first deletion")
        marrow.send(b"\x04")
        marrow.wait(lambda: "removed_0006" in marrow.screen.display[marrow.screen.cursor.y], "half page in hunk")
        marrow.resize(150, 23)
        source.write_bytes(b"external replacement\nlast\n")
        marrow.send(b"\x1b[O\x1b[I")
        marrow.see("read-only snapshot")
        marrow.send(b"dd:w\r")
        marrow.see("removed_0006")
        marrow.send(b"q")
        marrow.see("external replacement")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert r.index.read_bytes() == index and source.read_bytes() == b"external replacement\nlast\n"


def path_reader(binary, r):
    for i in range(32):
        (r.repo / f"note-{i:02}.txt").write_text(f"document {i}\n")
    with r.editor(binary, "note-00.txt") as marrow:
        marrow.see("document 0")
        marrow.send(b"gD")
        marrow.see("+note-00.txt")
        marrow.send(CTRL_H)

        def at(name, column=None):
            marrow.wait(lambda: marrow.screen.display[-1].startswith(" CHANGES ") and
                        name in marrow.screen.display[marrow.screen.cursor.y][:34] and
                        (column is None or marrow.screen.cursor.x == column), f"selected {name} at {column}")

        at("note-00.txt")
        marrow.send(b"/note-2")
        marrow.see("Changes · Exact")
        marrow.send(b"\r")
        at("note-20.txt", 2)
        marrow.send(b"2n")
        at("note-22.txt")
        marrow.send(b"N")
        at("note-21.txt")
        marrow.send(b"?note-1\r")
        at("note-19.txt")
        marrow.send(b"gf")
        at("note-00.txt")
        marrow.send(b"5G")
        at("note-03.txt")
        marrow.send(b"\x06")
        marrow.wait(lambda: "note-03.txt" not in marrow.screen.display[marrow.screen.cursor.y], "page forward")
        marrow.send(b"gg")
        at(NAME)
        marrow.send(b"j05l")
        at("note-00.txt", 7)
        marrow.send(b"v")
        marrow.see("CHANGES VISUAL")
        marrow.send(b"ly")
        at("note-00.txt")
        marrow.see("document 0")
        marrow.send(CTRL_L + b"0P")
        marrow.see("00document 0")
        marrow.send(b"u:qa!\r")
        marrow.finish()
    assert (r.repo / "note-00.txt").read_text() == "document 0\n"


def renames(binary, r):
    old = r.repo / "deleted.txt"
    new = r.repo / "moved.txt"
    old.write_bytes(b"deleted original\n")
    r.git("add", "--", old.name)
    old.rename(new)
    index = r.index.read_bytes()
    with r.editor(binary, new.name) as marrow:
        marrow.see("deleted original")
        marrow.send(b":gitdiffall --here --unified\r")
        marrow.see("Rename · deleted.txt → moved.txt")
        marrow.see("→moved.txt")
        marrow.see("+0 −0")
        marrow.send(b"ccdifferent" + ESC)
        marrow.see("different")
        marrow.see("+1 −1")
        marrow.see("deleted original")
        marrow.send(b"g,")
        marrow.see("Cannot stage or reset hunks")
        marrow.see("different")
        marrow.send(b":gitdiffrefresh\r")
        marrow.see("Refreshed Git Changes")
        marrow.see("+moved.txt")
        marrow.see("-deleted.txt")
        wait_absent(marrow, "Rename ·")
        marrow.send(b":qa!\r")
        marrow.finish()
    (r.repo / "copy.txt").write_bytes(new.read_bytes())
    with r.editor(binary, new.name) as marrow:
        marrow.see("deleted original")
        marrow.send(b"gD")
        marrow.see("+copy.txt")
        marrow.see("+moved.txt")
        marrow.see("-deleted.txt")
        assert all("Rename ·" not in row for row in marrow.screen.display)
        marrow.send(b":qa!\r")
        marrow.finish()
    assert new.read_bytes() == b"deleted original\n" and not old.exists() and r.index.read_bytes() == index


def conflicts(binary, r):
    source = r.repo / "conflict.txt"
    added = r.repo / "both-added.txt"
    source.write_bytes(b"working merge\n")
    added.write_bytes(b"added on both sides\n")
    records = bytearray()
    for stage, text in enumerate((b"original base", b"our version", b"their version"), 1):
        oid = subprocess.run([r.real_git, "hash-object", "-w", "--stdin"], input=text + b"\n",
                             cwd=r.repo, env=r.env, capture_output=True, check=True, timeout=5).stdout.strip()
        for path in (source, added) if stage != 1 else (source,):
            records.extend(b"100644 " + oid + f" {stage}\t{path.name}\n".encode())
    subprocess.run([r.real_git, "update-index", "--index-info"], input=records, check=True,
                   cwd=r.repo, env=r.env, capture_output=True, timeout=5)
    index = r.index.read_bytes()
    with r.editor(binary, source.name) as marrow:
        marrow.see("working merge")
        marrow.send(b"iLIVE " + ESC + b":gitdiffall --here --unified\r")
        marrow.see("Conflict: Ours")
        marrow.see("!conflict.txt")
        marrow.see("our version")
        marrow.see("LIVE working merge")
        marrow.send(b":diffbase\r")
        marrow.see("Conflict: Base")
        marrow.see("original base")
        marrow.send(b":difftheirs\r")
        marrow.see("Conflict: Theirs")
        marrow.see("their version")
        marrow.send(b"dd:w\r")
        marrow.see("is read-only")
        marrow.send(b":q\r")
        marrow.status("NORMAL", buffer=source.name, dirty=True)
        marrow.see("LIVE working merge")
        marrow.send(b":qa!\r")
        marrow.finish()
    with r.editor(binary, added.name) as marrow:
        marrow.see("added on both sides")
        marrow.send(b":gitdiff --side-by-side\r")
        marrow.see("Conflict: Ours")
        marrow.send(b":diffbase\r")
        marrow.see("Conflict: Base (absent)")
        marrow.see("added on both sides")
        marrow.send(b":diffours\r")
        marrow.see("our version")
        marrow.send(b":qa!\r")
        marrow.finish()
    assert r.index.read_bytes() == index
    assert source.read_bytes() == b"working merge\n" and added.read_bytes() == b"added on both sides\n"


def stale_and_unsafe(binary, r):
    index = r.index.read_bytes()
    outside = r.root / "outside.txt"
    outside.write_bytes(b"outside private fixture\n")
    with r.editor(binary, NAME) as marrow:
        marrow.status("NORMAL", dirty=False)
        r.arm()
        try:
            marrow.send(b":gitdiff\r")
            marrow.see("Loading Git diff")
            marrow.wait(lambda: (r.gate / "entered").exists(), "worker entered fenced Git open")
            marrow.send(b"iIGNORED" + ESC + b"iCANCEL TAIL")
            marrow.see("Git diff canceled")
        finally:
            r.release()
        marrow.send(b"j")
        marrow.status("NORMAL", dirty=False, position="2:1")
        wait_absent(marrow, "Git diff ·")
        wait_absent(marrow, "CANCEL TAIL")
        marrow.wait(lambda: marrow.screen.buffer[0][2].data == "▔", "canceled worker completed before rearming")

        r.arm()
        try:
            marrow.send(b":gitdiff\r")
            marrow.see("Loading Git diff")
            marrow.wait(lambda: (r.gate / "entered").exists(), "worker entered second Git open")
            r.path.unlink()
            r.path.symlink_to(outside)
        finally:
            r.release()
        marrow.see("Git diff:")
        wait_absent(marrow, "Git diff ·")
        marrow.status("NORMAL", dirty=False, position="2:1")
        assert r.path.is_symlink() and outside.read_bytes() == b"outside private fixture\n"
        assert r.index.read_bytes() == index
        marrow.send(b":gitdiff --staged\r")
        marrow.see("Unsupported Git diff option")
        marrow.send(b"\x03:qa\r")
        marrow.finish()
    assert r.index.read_bytes() == index and r.path.is_symlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda p: str(Path(p).resolve(strict=True)))
    args = parser.parse_args()
    git = shutil.which("git")
    if not git:
        parser.error("real Git is required on the isolated PATH")
    with tempfile.TemporaryDirectory(prefix="marrow-git-diff-pty-") as temp:
        for case in (shared_review, in_place_and_resize, changes, conflicts, renames, path_reader, tree, hunk_reader, stale_and_unsafe):
            root = Path(temp) / case.__name__
            root.mkdir(mode=0o700)
            case(args.binary, git_pty.Repo(root, str(Path(git).resolve(strict=True))))
            print(case.__name__ + ": ok", flush=True)


if __name__ == "__main__":
    main()
