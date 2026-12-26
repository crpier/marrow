#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Local gf/gF against synthetic files, through the real Blood editor and PTY."""

import argparse
import importlib.util
import os
from pathlib import Path
import socket
import sys
import tempfile

spec = importlib.util.spec_from_file_location("marrow_markdown_pty", Path(__file__).with_name("markdown-pty.py"))
markdown = importlib.util.module_from_spec(spec)
spec.loader.exec_module(markdown)

Pty = markdown.windows.Pty
ALT = markdown.windows.ALT
ESC = markdown.ESC
CTRL_C = markdown.CTRL_C
CTRL_O = markdown.CTRL_O
CTRL_H = markdown.CTRL_H
CTRL_L = markdown.CTRL_L
command = markdown.command
screen = markdown.screen
points_at = markdown.points_at


def caret(marrow, file, position=None, *, dirty=False, side=None):
    markdown.windows.caret(marrow, buffer=file, position=position, dirty=dirty, side=side)


def seek(marrow, text, *, side=None):
    marrow.send(b"/" + text.encode() + b"\r")
    points_at(marrow, text, side=side)


def manifest(root):
    # Compare bytes and names, not only the active view. No file may have been
    # created for failed/canceled references; don't read sockets or FIFOs.
    return {
        str(p.relative_to(root)): ("link", os.readlink(p)) if p.is_symlink() else
        ("file", p.read_bytes()) if p.is_file() else ("mode", p.lstat().st_mode)
        for p in root.rglob("*")
    }


def coordinates(binary, root):
    sub = root / "source"
    sub.mkdir()
    source = sub / "origin.txt"
    source.write_bytes(b"loose.txt @ 2\r\n  `near.txt:2:4`\r\nnear.txt:2:7\r\nnear.txt:200:100\r\n"
                       b"near.txt#L2-L3\r\nnear.txt:2:2\r\nnear.txt:2:8\r\n")
    target = sub / "near.txt"
    target.write_bytes("FIRST\r\n\t界é👩‍💻Z\r\n\tend".encode())
    (root / "near.txt").write_text("WRONG launch version")
    (root / "loose.txt").write_text("fallback top\nfallback second")
    before = manifest(root)
    with Pty(binary, root, str(source), columns=200, rows=18) as marrow:
        caret(marrow, source.name, "1:1")
        marrow.send(b"gF")
        caret(marrow, "loose.txt", "2:1")
        points_at(marrow, "fallback second")
        marrow.send(CTRL_O)
        caret(marrow, source.name, "1:1")
        marrow.send(b"2G4l")
        caret(marrow, source.name, "2:5")
        marrow.send(b"gF")
        caret(marrow, target.name, "2:3")
        marrow.see("File reference clamped to 2:3")
        assert "WRONG launch version" not in screen(marrow)
        marrow.send(CTRL_O)
        caret(marrow, source.name, "2:5")
        marrow.send(b"gf")  # The same token without its explicit position.
        caret(marrow, target.name, "2:3")
        assert "clamped" not in screen(marrow)
        marrow.send(CTRL_O)
        caret(marrow, source.name, "2:5")
        for row, landed, clamped in [(3, "2:6", True), (4, "3:5", True),
                                     (5, "2:1", False), (6, "2:1", True), (7, "2:8", False)]:
            marrow.send(f"{row}G".encode())
            caret(marrow, source.name, f"{row}:1")
            marrow.send(b"gF")
            caret(marrow, target.name, landed)
            if clamped:
                marrow.see(f"File reference clamped to {landed}")
            else:
                assert "clamped" not in screen(marrow)
            marrow.send(CTRL_O)
            caret(marrow, source.name, f"{row}:1")
        marrow.send(b"ggA!" + ESC + b"0")
        caret(marrow, source.name, "1:1", dirty=True)
        marrow.send(b"gF")
        caret(marrow, "loose.txt", "2:1")
        marrow.send(CTRL_O)
        caret(marrow, source.name, "1:1", dirty=True)
        points_at(marrow, "loose.txt @ 2!")
        marrow.send(b"u")
        caret(marrow, source.name, "1:1")
        markdown.quit(marrow)
    assert manifest(root) == before


def refusal_and_cancellation(binary, root):
    sub = root / "source"
    sub.mkdir()
    os.mkfifo(sub / "pipe.txt")
    (sub / "pipe-link.txt").symlink_to("pipe.txt")
    (sub / "dir").mkdir()
    (sub / "bad.txt").write_bytes(b"\xff")
    (sub / "binary.txt").write_bytes(b"no\x00data")
    (sub / "dangling.txt").symlink_to("absent")
    (sub / "loop.txt").symlink_to("loop.txt")
    (sub / "dangling-parent").symlink_to("absent-parent")
    (sub / "real.txt").write_text("Legitimate target\nLegitimate next")
    (sub / "alias.txt").symlink_to("real.txt")
    (sub / "name\x1bwith-control.txt").write_text("CONTROL DECOY CONTENT")
    (root / "dangling-parent").mkdir()
    (root / "dangling-parent" / "nested.txt").write_text("DECOY CONTENT")
    for name in ("pipe.txt", "dir", "dangling.txt", "loop.txt", "bad.txt"):
        (root / name).write_text("DECOY CONTENT")
    (root / "previous.txt").write_text("Unrelated alternate")
    references = [
        ("real.txt", None),
        ("pipe.txt", "regular file"), ("pipe-link.txt", "regular file"),
        ("dir", "regular file"), ("socket.txt", "regular file"),
        ("bad.txt", "not valid UTF-8"), ("binary.txt", "binary data"), ("missing.txt", "not found"),
        ("dangling.txt", "No such file"), ("loop.txt", "Too many"),
        ("dangling-parent/nested.txt", "No such file"),
        ("https://fake.invalid/real.txt", "Cannot start curl"),
        ("file:///real.txt", "Only local file references are supported"),
        ("name\x1bwith-control.txt", "Invalid local file reference"),
        ("real.txt:2:0", "Invalid file reference column"),
        ("real.txt:0", "Invalid file reference line number"),
        ("real.txt:2:3x", "Invalid file reference column"),
        ("alias.txt:2", None),
    ]
    source = sub / "failures.txt"
    source.write_text("\n".join(text for text, _ in references))
    # Bind a synthetic name to a local socket (no connection or server used).
    # Linux's sockaddr path limit is shorter than our intentionally long TMPDIR.
    prior = os.getcwd()
    os.chdir(sub)
    with socket.socket(socket.AF_UNIX) as sock:
        try:
            sock.bind("socket.txt")
        finally:
            os.chdir(prior)
        before = manifest(root)
        with Pty(binary, root, "previous.txt", columns=200, rows=20) as marrow:
            caret(marrow, "previous.txt", "1:1")
            command(marrow, "e source/failures.txt")
            caret(marrow, source.name, "1:1")
            marrow.send(b"2gf")
            marrow.see("File references do not take a count")
            for cancel in (ESC, CTRL_C):
                # An edit, a save and a paste in the same input burst must
                # not escape to either the old or the destination buffer.
                marrow.send(b"gfx:write unexpected\r\x1b[200~PASTE\x1b[201~" + cancel + b"x")
                marrow.see("File follow canceled")
                caret(marrow, source.name, "1:1")
                points_at(marrow, "real.txt")
                assert "Legitimate target" not in screen(marrow)
                marrow.send(ALT)
                caret(marrow, "previous.txt", "1:1")
                marrow.send(ALT)
                caret(marrow, source.name, "1:1")
            # UI owners other than a Normal file must not start a follow.
            marrow.send(b":real.txt" + ESC + b"0gf")
            marrow.see(":real.txt")
            marrow.send(CTRL_C)
            caret(marrow, source.name, "1:1")
            for row, (_, expected) in enumerate(references, 1):
                if expected is None:
                    continue
                marrow.send(f"{row}G".encode())
                caret(marrow, source.name, f"{row}:1")
                marrow.send(b"gF")
                marrow.see(expected)
                caret(marrow, source.name, f"{row}:1")
                assert "DECOY CONTENT" not in screen(marrow)
                assert "Legitimate next" not in screen(marrow)
            marrow.send(ALT)
            caret(marrow, "previous.txt", "1:1")
            marrow.send(ALT)
            row = len(references)
            caret(marrow, source.name, f"{row - 1}:1")
            marrow.send(f"{row}GgF".encode())
            caret(marrow, "real.txt", "2:1")
            points_at(marrow, "Legitimate next")
            marrow.send(CTRL_O)
            caret(marrow, source.name, f"{row}:1")
            markdown.quit(marrow)
        assert manifest(root) == before


def rendered(binary, root):
    sub = root / "docs"
    sub.mkdir()
    guide = sub / "guide.md"
    guide.write_text("# Guide source\n\n[decoy.txt](other%20notes.markdown#live-new)\n\n"
                     "[fresh destination](fresh.md#actual-anchor)\n\n[missing anchor](not-yet.md#absent)\n\n"
                     "[line destination](table.txt#L2-L3)\n\n[unsafe link](javascript:table.txt)\n\n"
                     "[remote link](https://fake.invalid/table.txt)\n\n[fallback prohibited](launch-only.txt)\n\n"
                     "[escaped control](name%C2%9B.md)\n\n[jump locally](#last-heading)\n\n## Last heading\n")
    (sub / "decoy.txt").write_text("DISPLAY LABEL IS NOT THE PATH")
    target = sub / "other notes.markdown"
    target.write_text("# Other\n\n## Saved Old\n\nother body")
    (sub / "fresh.md").write_text("# Fresh\n\n## Actual Anchor\n\nfresh body")
    (sub / "not-yet.md").write_text("# Cannot find target\n\nshould not publish")
    (sub / "table.txt").write_bytes(b"line one\r\nline two\r\nline three")
    (root / "launch-only.txt").write_text("LAUNCH FALLBACK DECOY")
    before = manifest(root)
    with Pty(binary, root, str(target), columns=212, rows=23) as marrow:
        caret(marrow, target.name, "1:1")
        marrow.send(b"3G3lCLive New" + ESC)
        # The second-level heading was edited only in memory.
        marrow.see("Live New")
        caret(marrow, target.name, dirty=True)
        command(marrow, "e docs/guide.md")
        caret(marrow, guide.name, "1:1")
        command(marrow, "vsplit")
        caret(marrow, guide.name, "1:1", side="right")
        marrow.send(b"gm")
        caret(marrow, "guide.md [Rendered]", "1:1", side="right")
        seek(marrow, "decoy.txt", side="right")
        origin_pos = screen(marrow).splitlines()[-1].split()[-1]
        marrow.send(b"K")
        marrow.see("Link destination")
        marrow.see("other%20notes.markdown#live-new")
        marrow.send(b"gf")
        points_at(marrow, "Live New", side="right")
        caret(marrow, "other notes.markdown [Rendered]", side="right")
        assert "DISPLAY LABEL IS NOT THE PATH" not in screen(marrow)
        markdown.windows.see_in_half(marrow, "# Guide source", 0)
        marrow.send(CTRL_O)
        caret(marrow, "guide.md [Rendered]", origin_pos, side="right")
        points_at(marrow, "decoy.txt", side="right")
        marrow.send(b"gF")
        points_at(marrow, "Live New", side="right")
        marrow.send(b"gm")
        caret(marrow, target.name, dirty=True, side="right")
        assert "[Rendered]" not in marrow.screen.display[-1]
        marrow.send(b"u")
        marrow.see("## Saved Old")
        caret(marrow, target.name, side="right")
        marrow.send(CTRL_O)
        points_at(marrow, "decoy.txt", side="right")
        for text, error in [("missing anchor", "Markdown heading link not found"),
                            ("remote link", "Cannot start curl"),
                            ("fallback prohibited", "File reference not found"),
                            ("escaped control", "Invalid local file reference"),
                            ("unsafe link", "No link under the caret")]:
            seek(marrow, text, side="right")
            marrow.send(b"gf")
            marrow.see(error)
            points_at(marrow, text, side="right")
            assert "LAUNCH FALLBACK DECOY" not in screen(marrow) and "should not publish" not in screen(marrow)
        seek(marrow, "line destination", side="right")
        marrow.send(b"gF")
        caret(marrow, "table.txt", "2:1", side="right")
        points_at(marrow, "line two", side="right")
        marrow.send(CTRL_O)
        points_at(marrow, "line destination", side="right")
        seek(marrow, "jump locally", side="right")
        marrow.send(b"gf")
        points_at(marrow, "Last heading", side="right")
        marrow.send(CTRL_O)
        points_at(marrow, "jump locally", side="right")
        seek(marrow, "fresh destination", side="right")
        marrow.send(b"gf")
        points_at(marrow, "Actual Anchor", side="right")
        caret(marrow, "fresh.md [Rendered]", side="right")
        assert "not-yet.md" not in marrow.screen.display[0]
        marrow.send(CTRL_H)
        caret(marrow, "guide.md", "1:1", side="left")
        points_at(marrow, "# Guide source", side="left")
        marrow.send(CTRL_L + CTRL_O)
        caret(marrow, "guide.md [Rendered]", side="right")
        points_at(marrow, "fresh destination", side="right")
        markdown.quit(marrow)
    assert manifest(root) == before


def changed_loaded_destination(binary, root):
    source = root / "origin.txt"
    target = root / "target.txt"
    saved = b"Old disk baseline\r\n"
    source.write_text("target.txt:1")
    target.write_bytes(saved)
    original_id = target.stat().st_ino
    with Pty(binary, root, target.name, columns=200, rows=15) as marrow:
        caret(marrow, target.name, "1:1")
        marrow.send(b"A dirty" + ESC)
        caret(marrow, target.name, dirty=True)
        command(marrow, f"e {source.name}")
        caret(marrow, source.name, "1:1")
        swapped = root / "replacement"
        swapped.write_bytes(saved)
        swapped.replace(target)
        assert target.stat().st_ino != original_id
        before = manifest(root)
        marrow.send(b"gF")
        marrow.see("File follow canceled: destination changed")
        caret(marrow, source.name, "1:1")
        marrow.send(ALT)
        caret(marrow, target.name, dirty=True)
        marrow.see("Old disk baseline dirty")
        markdown.quit(marrow)
    assert manifest(root) == before


def cold_open_disk_recovery(binary, root):
    parent = root / "backing"
    parent.mkdir()
    source = root / "source.txt"
    source.write_text("backing/target.txt")
    target = parent / "target.txt"
    target.write_bytes(b"Saved\r\ntail")
    with Pty(binary, root, source.name, columns=150, rows=18) as marrow:
        caret(marrow, source.name, "1:1")
        marrow.send(b"gf")
        caret(marrow, target.name, "1:1")
        points_at(marrow, "Saved")

        external = b"External\r\ntail"
        target.write_bytes(external)
        command(marrow, "compare")
        marrow.see("Block 1/1")
        marrow.send(b"t")
        marrow.see("Take disk · 0 left")
        marrow.see("Enter Apply")
        marrow.send(b"\r")
        marrow.see("Matches disk")
        caret(marrow, target.name)
        points_at(marrow, "External")
        assert target.read_bytes() == external

        marrow.send(b"i+" + ESC)
        caret(marrow, target.name, dirty=True)
        target.unlink()
        command(marrow, "recreate")
        marrow.see("Recreated")
        caret(marrow, target.name)
        assert target.read_bytes() == b"+External\r\ntail"

        marrow.send(b"i!" + ESC)
        caret(marrow, target.name, dirty=True)
        moved = root / "moved"
        parent.rename(moved)
        parent.mkdir()
        target.write_bytes(b"Replacement parent")
        command(marrow, "compare")
        marrow.see("Cannot compare: File directory changed")
        caret(marrow, target.name, dirty=True)
        assert target.read_bytes() == b"Replacement parent"
        target.unlink()
        command(marrow, "recreate")
        marrow.see("Recreate failed: File directory changed")
        caret(marrow, target.name, dirty=True)
        marrow.see("!+External")
        assert list(parent.iterdir()) == []
        assert (moved / target.name).read_bytes() == b"+External\r\ntail"
        markdown.quit(marrow)


def unsupported_platform(binary, root):
    (root / "source.txt").write_text("target.txt")
    (root / "target.txt").write_text("Must not open without a safe read")
    before = manifest(root)
    with Pty(binary, root, "source.txt", columns=200, rows=15) as marrow:
        caret(marrow, "source.txt", "1:1")
        marrow.send(b"gf")
        marrow.see("Safe local file follow requires Linux procfs")
        caret(marrow, "source.txt", "1:1")
        assert "Must not open" not in screen(marrow)
        markdown.quit(marrow)
    assert manifest(root) == before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.absolute()
    os.environ["MARROW_LSP"] = "off"
    suites = ((coordinates, refusal_and_cancellation, rendered, changed_loaded_destination, cold_open_disk_recovery)
              if sys.platform.startswith("linux") else (unsupported_platform,))
    with tempfile.TemporaryDirectory(prefix="marrow-local-follow-") as temp:
        private = Path(temp)
        # The remote-refusal cases verify an unavailable transport. Never
        # allow this fixture to resolve the system curl or another PATH tool.
        empty_path = private / "empty-path"
        empty_path.mkdir(mode=0o700)
        os.environ.clear()
        os.environ.update(PATH=str(empty_path), LANG="C.UTF-8", MARROW_LSP="off")
        for env, subdir in [("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                            ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "runtime"),
                            ("TMPDIR", "tmp")]:
            directory = private / subdir
            directory.mkdir(mode=0o700)
            os.environ[env] = str(directory)
        os.environ["XDG_CONFIG_DIRS"] = os.environ["XDG_CONFIG_HOME"]
        os.environ["XDG_DATA_DIRS"] = os.environ["XDG_DATA_HOME"]
        for suite in suites:
            root = private / suite.__name__
            root.mkdir()
            suite(str(binary), root)
    print("local follow PTY passed")


if __name__ == "__main__":
    main()
