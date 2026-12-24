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


spec = importlib.util.spec_from_file_location("den_git", Path(__file__).with_name("git-pty.py"))
git_pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(git_pty)

ESC = git_pty.ESC
NAME = git_pty.NAME
BASE = git_pty.bytes_of(git_pty.BASE)
SAVED = git_pty.bytes_of(git_pty.SAVED)
CTRL_H = b"\x1b[104;5u"
CTRL_L = b"\x1b[108;5u"


def wait_absent(den, text):
    den.wait(lambda: all(text not in row for row in den.screen.display), f"{text!r} absent")


def row_with(den, text):
    den.see(text)
    return next((y, row.index(text)) for y, row in enumerate(den.screen.display) if text in row)


def cell_at(den, y, x):
    return den.screen.buffer[y][x]


def shared_review(binary, r):
    index = r.index.read_bytes()
    edited = SAVED.replace(b"SAVED FIVE", b"SAVED FIVE LIVE")
    with r.editor(binary, NAME) as den:
        den.status("NORMAL", dirty=False)
        den.send(b"5ggA LIVE" + ESC + b":gitdiff --unified\r")
        den.see("Git diff · Index → Working")
        den.see("[2*]")
        y, x = row_with(den, "row 06")
        assert cell_at(den, y, x).bg == "48384b" and "6−" in den.screen.display[y]
        y, x = row_with(den, "SAVED FIVE LIVE")
        assert cell_at(den, y, x).bg == "3b474a" and "5" in den.screen.display[y][:x]
        den.status("NORMAL", dirty=True, position="5:15")
        assert r.path.read_bytes() == SAVED and r.index.read_bytes() == index and r.staged() == BASE

        # Gaps/removed lines are not working rows. Their index line number is
        # not used by j, the real terminal caret or the document status.
        den.send(b"H")
        den.status("NORMAL", dirty=True, position="1:1")
        den.cursor_on("r")
        den.send(b"5gg0kj")
        den.status("NORMAL", dirty=True, position="5:1")
        den.cursor_on("S")
        den.send(b"g/")
        den.see("+ SAVED FIVE LIVE")
        den.send(ESC + b"g.")
        den.see("Save before staging Git hunks")
        den.send(b"gT")
        den.see("[1*]")
        wait_absent(den, "Git diff ·")
        den.see("SAVED FIVE LIVE")
        den.send(b"u5gg")
        den.status("NORMAL", dirty=False, position="5:1")
        wait_absent(den, "SAVED FIVE LIVE")
        # Let the ordinary tab receive the settled hunk map before reentering
        # the comparison; the projection must also update off-tab.
        den.wait(lambda: any("┃SAVED FIVE" in row for row in den.screen.display), "settled ordinary Git map")
        assert r.path.read_bytes() == SAVED and r.index.read_bytes() == index
        den.send(b"gt")
        den.see("Git diff · Index → Working")
        den.see("SAVED FIVE")
        wait_absent(den, "SAVED FIVE LIVE")
        den.send(b"5ggA LIVE" + ESC)
        den.wait(lambda: any("SAVED FIVE LIVE" in row for row in den.screen.display), "live patch refreshed after edit")
        den.send(b":w\r")
        den.see("Wrote")
        assert r.path.read_bytes() == edited and r.index.read_bytes() == index and r.staged() == BASE
        den.send(b"u")
        den.status("NORMAL", dirty=True)
        wait_absent(den, "SAVED FIVE LIVE")
        assert r.path.read_bytes() == edited and r.index.read_bytes() == index
        den.send(b":q\r")
        den.see("SAVED FIVE")
        wait_absent(den, "Git diff ·")
        wait_absent(den, "[2")
        den.status("NORMAL", dirty=True, position="5:1")
        den.send(b":qa!\r")
        den.finish()


def in_place_and_resize(binary, r):
    # The original index includes an actual ESC/OSC, a C1 control, tab, wide
    # grapheme, CRLF and an unterminated tail. None may execute or turn into
    # fake working bytes. Keep opposite changes to exercise alignment gaps.
    attack = b"\x1b]52;c;DEN-DIFF-WIRE\x07"
    old = b"INDEX top\r\n\t" + "界".encode() + attack + b"\xc2\x9b only\r\nkept\r\nold EOF"
    saved = b"WORK top\r\nkept\r\nadded\r\nnew EOF"
    r.path.write_bytes(old)
    r.git("--literal-pathspecs", "add", "--", NAME)
    index = r.index.read_bytes()
    r.path.write_bytes(saved)
    with r.editor(binary, NAME) as den:
        den.send(b"2gg2l:gitdiff --here --side-by-side\r")
        den.see("Git diff · Index")
        den.see("Working buffer")
        den.see("INDEX top")
        den.see("old EOF ∅")
        den.see("╱╱")
        git_pty.windows.caret(den, position="2:3", side="right")
        assert attack not in den.output and b"\xc2\x9b only" not in den.output
        den.resize(28, 8)
        den.see("Git diff · Index → Working")
        den.status("NORMAL", dirty=False, position="2:3")
        den.cursor_on("p")
        den.send(b"jA!" + ESC)
        den.status("NORMAL", dirty=True, position="3:6")
        den.see("added!")
        assert r.path.read_bytes() == saved and r.index.read_bytes() == index
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        den.resize(150, 23)
        den.see("Working buffer")
        den.send(b"ggOPREPENDED" + ESC)
        den.see("PREPENDED")
        den.send(b":close\r")
        wait_absent(den, "Git diff ·")
        den.status("NORMAL", dirty=True, position="3:3")
        den.send(b"u")
        den.status("NORMAL", dirty=False)
        wait_absent(den, "PREPENDED")
        assert r.path.read_bytes() == saved and r.index.read_bytes() == index and r.staged() == old
        den.send(b":qa\r")
        den.finish()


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
    with r.editor(binary, live.name) as den:
        den.see("BASELINE")
        den.send(b"A UNSAVED" + ESC + b"gD")
        den.see("Changes")
        den.see("z-live.txt")
        den.see("zz-disk.txt")
        den.see("BASELINE UNSAVED")
        for name in (clean.name, gone.name, "untracked.txt"):
            assert all(name not in row for row in den.screen.display)
        assert live.read_bytes() == b"BASELINE\n" and r.index.read_bytes() == index and not spy.exists()
        den.send(b"99]f")
        den.see("DISK changes")
        den.status("NORMAL", buffer=disk.name, dirty=False)
        den.send(b"[f")
        den.status("NORMAL", buffer=live.name, dirty=True)
        den.see("BASELINE UNSAVED")
        den.send(CTRL_H + b"j")
        den.wait(lambda: den.screen.display[-1].startswith(" CHANGES ") and
                 disk.name in den.screen.display[den.screen.cursor.y], "selected disk path without moving comparison")
        den.resize(34, 8)
        den.wait(lambda: den.screen.display[1].startswith(" Git diff ·") and
                 den.screen.display[-1].startswith(" CHANGES "), "narrow sidebar retains input ownership")
        den.send(b"iSHOULD NOT EDIT\r")
        den.see("Resize to see Changes")
        den.resize(150, 23)
        wait_absent(den, "SHOULD NOT EDIT")
        appeared.write_bytes(b"new disk-only change\n")
        den.send(b":gitdiffrefresh\r")
        den.see("Refreshed Git Changes")
        den.see(appeared.name)
        den.wait(lambda: disk.name in den.screen.display[den.screen.cursor.y], "refresh retains sidebar selection")
        den.send(b":w\r")
        den.see("Changes is read-only")
        assert live.read_bytes() == b"BASELINE\n" and r.index.read_bytes() == index and not spy.exists()
        den.send(CTRL_L)
        den.status("NORMAL", buffer=live.name, dirty=True)
        den.send(b" e\r")
        den.status("NORMAL", buffer=disk.name, dirty=False)
        den.send(b":q\r")
        den.status("NORMAL", buffer=live.name, dirty=True)
        den.see("BASELINE UNSAVED")
        wait_absent(den, "Git diff ·")
        den.send(b"u:qa\r")
        den.finish()
    assert live.read_bytes() == b"BASELINE\n" and disk.read_bytes() == b"DISK changes\n"
    assert r.index.read_bytes() == index and not spy.exists() and not gone.exists()


def stale_and_unsafe(binary, r):
    index = r.index.read_bytes()
    outside = r.root / "outside.txt"
    outside.write_bytes(b"outside private fixture\n")
    with r.editor(binary, NAME) as den:
        den.status("NORMAL", dirty=False)
        r.arm()
        try:
            den.send(b":gitdiff\r")
            den.see("Loading Git diff")
            den.wait(lambda: (r.gate / "entered").exists(), "worker entered fenced Git open")
            den.send(b"iIGNORED" + ESC + b"iCANCEL TAIL")
            den.see("Git diff canceled")
        finally:
            r.release()
        den.send(b"j")
        den.status("NORMAL", dirty=False, position="2:1")
        wait_absent(den, "Git diff ·")
        wait_absent(den, "CANCEL TAIL")
        den.wait(lambda: den.screen.buffer[0][2].data == "▔", "canceled worker completed before rearming")

        r.arm()
        try:
            den.send(b":gitdiff\r")
            den.see("Loading Git diff")
            den.wait(lambda: (r.gate / "entered").exists(), "worker entered second Git open")
            r.path.unlink()
            r.path.symlink_to(outside)
        finally:
            r.release()
        den.see("Git diff:")
        wait_absent(den, "Git diff ·")
        den.status("NORMAL", dirty=False, position="2:1")
        assert r.path.is_symlink() and outside.read_bytes() == b"outside private fixture\n"
        assert r.index.read_bytes() == index
        den.send(b":gitdiff --staged\r")
        den.see("Unsupported Git diff option")
        den.send(b"\x03:qa\r")
        den.finish()
    assert r.index.read_bytes() == index and r.path.is_symlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda p: str(Path(p).resolve(strict=True)))
    args = parser.parse_args()
    git = shutil.which("git")
    if not git:
        parser.error("real Git is required on the isolated PATH")
    with tempfile.TemporaryDirectory(prefix="den-git-diff-pty-") as temp:
        for case in (shared_review, in_place_and_resize, changes, stale_and_unsafe):
            root = Path(temp) / case.__name__
            root.mkdir(mode=0o700)
            case(args.binary, git_pty.Repo(root, str(Path(git).resolve(strict=True))))
            print(case.__name__ + ": ok", flush=True)


if __name__ == "__main__":
    main()
