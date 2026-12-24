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
        for name in (clean.name, gone.name, "untracked.txt"):
            assert all(name not in row for row in marrow.screen.display)
        assert live.read_bytes() == b"BASELINE\n" and r.index.read_bytes() == index and not spy.exists()
        marrow.send(b"99]f")
        marrow.see("DISK changes")
        marrow.status("NORMAL", buffer=disk.name, dirty=False)
        marrow.send(b"[f")
        marrow.status("NORMAL", buffer=live.name, dirty=True)
        marrow.see("BASELINE UNSAVED")
        marrow.send(CTRL_H + b"j")
        marrow.wait(lambda: marrow.screen.display[-1].startswith(" CHANGES ") and
                 disk.name in marrow.screen.display[marrow.screen.cursor.y], "selected disk path without moving comparison")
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
        for case in (shared_review, in_place_and_resize, changes, stale_and_unsafe):
            root = Path(temp) / case.__name__
            root.mkdir(mode=0o700)
            case(args.binary, git_pty.Repo(root, str(Path(git).resolve(strict=True))))
            print(case.__name__ + ": ok", flush=True)


if __name__ == "__main__":
    main()
