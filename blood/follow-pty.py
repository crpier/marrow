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

spec = importlib.util.spec_from_file_location("den_markdown_pty", Path(__file__).with_name("markdown-pty.py"))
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


def caret(den, file, position=None, *, dirty=False, side=None):
    markdown.windows.caret(den, buffer=file, position=position, dirty=dirty, side=side)


def seek(den, text, *, side=None):
    den.send(b"/" + text.encode() + b"\r")
    points_at(den, text, side=side)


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
    with Pty(binary, root, str(source), columns=200, rows=18) as den:
        caret(den, source.name, "1:1")
        den.send(b"gF")
        caret(den, "loose.txt", "2:1")
        points_at(den, "fallback second")
        den.send(CTRL_O)
        caret(den, source.name, "1:1")
        den.send(b"2G4l")
        caret(den, source.name, "2:5")
        den.send(b"gF")
        caret(den, target.name, "2:3")
        den.see("File reference clamped to 2:3")
        assert "WRONG launch version" not in screen(den)
        den.send(CTRL_O)
        caret(den, source.name, "2:5")
        den.send(b"gf")  # The same token without its explicit position.
        caret(den, target.name, "2:3")
        assert "clamped" not in screen(den)
        den.send(CTRL_O)
        caret(den, source.name, "2:5")
        for row, landed, clamped in [(3, "2:6", True), (4, "3:5", True),
                                     (5, "2:1", False), (6, "2:1", True), (7, "2:8", False)]:
            den.send(f"{row}G".encode())
            caret(den, source.name, f"{row}:1")
            den.send(b"gF")
            caret(den, target.name, landed)
            if clamped:
                den.see(f"File reference clamped to {landed}")
            else:
                assert "clamped" not in screen(den)
            den.send(CTRL_O)
            caret(den, source.name, f"{row}:1")
        den.send(b"ggA!" + ESC + b"0")
        caret(den, source.name, "1:1", dirty=True)
        den.send(b"gF")
        caret(den, "loose.txt", "2:1")
        den.send(CTRL_O)
        caret(den, source.name, "1:1", dirty=True)
        points_at(den, "loose.txt @ 2!")
        den.send(b"u")
        caret(den, source.name, "1:1")
        markdown.quit(den)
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
        with Pty(binary, root, "previous.txt", columns=200, rows=20) as den:
            caret(den, "previous.txt", "1:1")
            command(den, "e source/failures.txt")
            caret(den, source.name, "1:1")
            den.send(b"2gf")
            den.see("File references do not take a count")
            for cancel in (ESC, CTRL_C):
                # An edit, a save and a paste in the same input burst must
                # not escape to either the old or the destination buffer.
                den.send(b"gfx:write unexpected\r\x1b[200~PASTE\x1b[201~" + cancel + b"x")
                den.see("File follow canceled")
                caret(den, source.name, "1:1")
                points_at(den, "real.txt")
                assert "Legitimate target" not in screen(den)
                den.send(ALT)
                caret(den, "previous.txt", "1:1")
                den.send(ALT)
                caret(den, source.name, "1:1")
            # UI owners other than a Normal file must not start a follow.
            den.send(b":real.txt" + ESC + b"0gf")
            den.see(":real.txt")
            den.send(CTRL_C)
            caret(den, source.name, "1:1")
            for row, (_, expected) in enumerate(references, 1):
                if expected is None:
                    continue
                den.send(f"{row}G".encode())
                caret(den, source.name, f"{row}:1")
                den.send(b"gF")
                den.see(expected)
                caret(den, source.name, f"{row}:1")
                assert "DECOY CONTENT" not in screen(den)
                assert "Legitimate next" not in screen(den)
            den.send(ALT)
            caret(den, "previous.txt", "1:1")
            den.send(ALT)
            row = len(references)
            caret(den, source.name, f"{row - 1}:1")
            den.send(f"{row}GgF".encode())
            caret(den, "real.txt", "2:1")
            points_at(den, "Legitimate next")
            den.send(CTRL_O)
            caret(den, source.name, f"{row}:1")
            markdown.quit(den)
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
    with Pty(binary, root, str(target), columns=212, rows=23) as den:
        caret(den, target.name, "1:1")
        den.send(b"3G3lCLive New" + ESC)
        # The second-level heading was edited only in memory.
        den.see("Live New")
        caret(den, target.name, dirty=True)
        command(den, "e docs/guide.md")
        caret(den, guide.name, "1:1")
        command(den, "vsplit")
        caret(den, guide.name, "1:1", side="right")
        den.send(b"gm")
        caret(den, "guide.md [Rendered]", "1:1", side="right")
        seek(den, "decoy.txt", side="right")
        origin_pos = screen(den).splitlines()[-1].split()[-1]
        den.send(b"K")
        den.see("Link destination")
        den.see("other%20notes.markdown#live-new")
        den.send(b"gf")
        points_at(den, "Live New", side="right")
        caret(den, "other notes.markdown [Rendered]", side="right")
        assert "DISPLAY LABEL IS NOT THE PATH" not in screen(den)
        markdown.windows.see_in_half(den, "# Guide source", 0)
        den.send(CTRL_O)
        caret(den, "guide.md [Rendered]", origin_pos, side="right")
        points_at(den, "decoy.txt", side="right")
        den.send(b"gF")
        points_at(den, "Live New", side="right")
        den.send(b"gm")
        caret(den, target.name, dirty=True, side="right")
        assert "[Rendered]" not in den.screen.display[-1]
        den.send(b"u")
        den.see("## Saved Old")
        caret(den, target.name, side="right")
        den.send(CTRL_O)
        points_at(den, "decoy.txt", side="right")
        for text, error in [("missing anchor", "Markdown heading link not found"),
                            ("remote link", "Cannot start curl"),
                            ("fallback prohibited", "File reference not found"),
                            ("escaped control", "Invalid local file reference"),
                            ("unsafe link", "No link under the caret")]:
            seek(den, text, side="right")
            den.send(b"gf")
            den.see(error)
            points_at(den, text, side="right")
            assert "LAUNCH FALLBACK DECOY" not in screen(den) and "should not publish" not in screen(den)
        seek(den, "line destination", side="right")
        den.send(b"gF")
        caret(den, "table.txt", "2:1", side="right")
        points_at(den, "line two", side="right")
        den.send(CTRL_O)
        points_at(den, "line destination", side="right")
        seek(den, "jump locally", side="right")
        den.send(b"gf")
        points_at(den, "Last heading", side="right")
        den.send(CTRL_O)
        points_at(den, "jump locally", side="right")
        seek(den, "fresh destination", side="right")
        den.send(b"gf")
        points_at(den, "Actual Anchor", side="right")
        caret(den, "fresh.md [Rendered]", side="right")
        assert "not-yet.md" not in den.screen.display[0]
        den.send(CTRL_H)
        caret(den, "guide.md", "1:1", side="left")
        points_at(den, "# Guide source", side="left")
        den.send(CTRL_L + CTRL_O)
        caret(den, "guide.md [Rendered]", side="right")
        points_at(den, "fresh destination", side="right")
        markdown.quit(den)
    assert manifest(root) == before


def changed_loaded_destination(binary, root):
    source = root / "origin.txt"
    target = root / "target.txt"
    saved = b"Old disk baseline\r\n"
    source.write_text("target.txt:1")
    target.write_bytes(saved)
    original_id = target.stat().st_ino
    with Pty(binary, root, target.name, columns=200, rows=15) as den:
        caret(den, target.name, "1:1")
        den.send(b"A dirty" + ESC)
        caret(den, target.name, dirty=True)
        command(den, f"e {source.name}")
        caret(den, source.name, "1:1")
        swapped = root / "replacement"
        swapped.write_bytes(saved)
        swapped.replace(target)
        assert target.stat().st_ino != original_id
        before = manifest(root)
        den.send(b"gF")
        den.see("File follow canceled: destination changed")
        caret(den, source.name, "1:1")
        den.send(ALT)
        caret(den, target.name, dirty=True)
        den.see("Old disk baseline dirty")
        markdown.quit(den)
    assert manifest(root) == before


def unsupported_platform(binary, root):
    (root / "source.txt").write_text("target.txt")
    (root / "target.txt").write_text("Must not open without a safe read")
    before = manifest(root)
    with Pty(binary, root, "source.txt", columns=200, rows=15) as den:
        caret(den, "source.txt", "1:1")
        den.send(b"gf")
        den.see("Safe local file follow requires Linux procfs")
        caret(den, "source.txt", "1:1")
        assert "Must not open" not in screen(den)
        markdown.quit(den)
    assert manifest(root) == before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = parser.parse_args().binary.absolute()
    os.environ["DEN_LSP"] = "off"
    suites = ((coordinates, refusal_and_cancellation, rendered, changed_loaded_destination)
              if sys.platform.startswith("linux") else (unsupported_platform,))
    with tempfile.TemporaryDirectory(prefix="den-local-follow-") as temp:
        private = Path(temp)
        # The remote-refusal cases verify an unavailable transport. Never
        # allow this fixture to resolve the system curl or another PATH tool.
        empty_path = private / "empty-path"
        empty_path.mkdir(mode=0o700)
        os.environ.clear()
        os.environ.update(PATH=str(empty_path), LANG="C.UTF-8", DEN_LSP="off")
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
