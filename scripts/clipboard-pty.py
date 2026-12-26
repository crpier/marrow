#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise Blood Marrow's clipboard using a controlling PTY, never a display server."""

import argparse
import base64
import importlib.util
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
pty_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty_module)
Pty = pty_module.Pty

OSC = b"\x1b]5522;"
ST = b"\x1b\\"
START = OSC + b"type=write" + ST
DATA = OSC + b"type=wdata:mime=dGV4dC9wbGFpbg==;"
END = OSC + b"type=wdata" + ST
INJECTION = b"\x1b]52;c;DANGEROUS\x07\x1b]5522;injected\x1b\\"

HELPER = r'''
import os
from pathlib import Path
import sys
import time

helper = Path(sys.argv[0]).name
expected = {"wl-paste": ["--no-newline", "--type", "text"], "pbpaste": [],
            "xclip": ["-selection", "clipboard", "-out"]}
assert sys.argv[1:] == expected[helper], sys.argv
assert not os.isatty(0) and os.read(0, 1) == b""
assert not os.isatty(1) and not os.isatty(2)
Path("helper-pid").write_text(str(os.getpid()))
with open("helper-log", "a") as log:
    print(helper, file=log)
# stderr must not reach Marrow's terminal, even when it contains protocol bytes.
os.write(2, b"\x1b]5522;helper-stderr\x1b\\")
mode = Path("helper-mode").read_text()
if mode == "slow":
    until = time.monotonic() + 10
    while not Path("helper-gate").exists() and time.monotonic() < until:
        time.sleep(0.01)
elif mode == "hang":
    time.sleep(10)
elif mode == "overflow":
    for _ in range(256):
        sys.stdout.buffer.write(b"A" * 65536)
    sys.stdout.buffer.write(b"Z")
    sys.exit(0)
elif mode == "bad":
    sys.stdout.buffer.write(b"\xff")
    sys.exit(0)
elif mode == "failure":
    sys.stdout.buffer.write(b"must not insert")
    sys.exit(1)
sys.stdout.buffer.write(Path("payload").read_bytes())
'''


def wire(payload):
    chunks = [payload[n:n + 3072] for n in range(0, len(payload), 3072)]
    return START + b"".join(DATA + base64.b64encode(chunk) + ST for chunk in chunks) + END


def copies(marrow, payloads):
    expected = [wire(payload) for payload in payloads]
    actual = []
    offset = 0
    while (start := marrow.output.find(OSC, offset)) >= 0:
        end = marrow.output.find(END, start)
        assert end >= 0, marrow.output[start:start + 128]
        offset = end + len(END)
        actual.append(marrow.output[start:offset])
    assert actual == expected, ([x[:100] for x in actual], [x[:100] for x in expected])
    assert b"\x1b]52;" not in marrow.output


def expect_copy(marrow, keys, payload):
    packet = wire(payload)
    start = len(marrow.output)
    marrow.send(keys)
    marrow.wait(lambda: marrow.output.find(packet, start) >= 0, f"OSC 5522 transaction ({len(payload)} bytes)")


def finish(marrow):
    marrow.send(b":qa!\r")
    marrow.finish()


def operators(binary, root):
    first = "α local\nclipX far\nlast row\n".encode()
    (root / "a.txt").write_bytes(first)
    (root / "b.txt").write_bytes(b"second\n")
    (root / "theme.json").write_text('{"background": "#261337"}')
    with Pty(binary, root, "--theme", "theme.json", "a.txt", columns=110, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="a.txt", position="1:1")
        marrow.send(b"yiw")  # local register; no OSC data
        expect_copy(marrow, b"j0 y$", b"clipX far")
        # Space yf is not a path copy: nothing is sent before the find byte.
        prefix = len(marrow.output)
        marrow.send(b" yf")
        marrow.wait(lambda: "yf" in marrow.screen.display[-1], "clipboard find prefix")
        assert OSC not in marrow.output[prefix:]
        expect_copy(marrow, b"X", b"clipX")
        expect_copy(marrow, b'0ve y', b"clipX")
        expect_copy(marrow, b'"+yy', b"clipX far\n")
        expect_copy(marrow, b":copy\r", "α".encode())
        expect_copy(marrow, b'"+dw', b"clipX ")
        marrow.see("Cut sent (unconfirmed); :putcut or :retrycut")
        marrow.send(b"j0.")  # dot repeats the edit, not its system clipboard write
        marrow.status("NORMAL", dirty=True, buffer="a.txt", position="3:1")
        marrow.send(b":vsplit b.txt\r")
        marrow.status("NORMAL", dirty=False, buffer="b.txt")
        expect_copy(marrow, b":retrycut\r", b"clipX ")
        expect_copy(marrow, b":copy\r", "α".encode())
        marrow.send(b":putcut\r:w\r")
        marrow.see("Wrote")
        assert (root / "b.txt").read_bytes() == b"sclipX econd\n"
        marrow.send(b'u"+p')
        marrow.see("Terminal clipboard reads are unavailable")
        # A split OSC reply must not be interpreted as keys or as paste data.
        marrow.send(OSC + b"type=rdata;:qa!")
        marrow.read(0.06)
        marrow.send(b"\r" + ST)
        marrow.send(b":w\r")
        marrow.see("Wrote")
        assert (root / "b.txt").read_bytes() == b"second\n"
        finish(marrow)
        copies(marrow, [b"clipX far", b"clipX", b"clipX", b"clipX far\n", "α".encode(),
                     b"clipX ", b"clipX ", "α".encode()])
    assert (root / "a.txt").read_bytes() == first
    assert not (root / "helper-log").exists()


class YankFrames:
    """Record emitted frames even when paint and idle expiry arrive in one PTY read."""

    end = b"\x1b[?2026l"

    def __init__(self, marrow, color):
        self.stream = marrow.stream
        self.screen = marrow.screen
        self.color = color
        self.tail = b""
        self.frames = []

    def feed(self, chunk):
        *frames, rest = (self.tail + chunk).split(self.end)
        for frame in frames:
            self.stream.feed(frame + self.end)
            self.frames.append(colored_cells(self.screen, self.color))
        keep = next((n for n in range(len(self.end) - 1, 0, -1) if rest.endswith(self.end[:n])), 0)
        self.tail = rest[len(rest) - keep:]
        self.stream.feed(rest[:len(rest) - keep])


def colored_cells(screen, bg):
    return {(x, y): (cell.fg, cell.bold) for y, row in screen.buffer.items()
            for x, cell in row.items() if x < screen.columns and y < screen.lines and cell.bg == bg}


def expect_pulse(marrow, frames, keys, expected):
    frames.frames.clear()
    cursor = len(marrow.output)
    marrow.send(keys)
    marrow.wait(lambda: any(frames.frames), "copied-cell paint in PTY output")
    pulse = next(i for i, cells in enumerate(frames.frames) if cells)
    assert frames.frames[pulse] == expected, frames.frames
    # No key or resize between the two frames: only the idle deadline may clear it.
    marrow.wait(lambda: {} in frames.frames[pulse + 1:], "idle yank expiry in PTY output")
    return cursor


def highlights(binary, root):
    bracket, yank = "415263", "526374"
    first = "(abcdef界e\u0301XYZ)"
    path = root / "marks.txt"
    original = f"{first}\r\n [pair]\r\nunpaired {{\r\n".encode()
    path.write_bytes(original)
    (root / "theme.json").write_text(f'{{"bracket_match":"#{bracket}","picker_selection":"#{yank}"}}')
    with Pty(binary, root, "--theme", "theme.json", path.name, columns=72, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        start = (2, 0)
        default_fg = marrow.screen.buffer[0][3].fg
        paired = (default_fg, True)
        assert colored_cells(marrow.screen, bracket) == {start: paired, (15, 0): paired}
        marrow.send(b"v")
        marrow.status("VISUAL", dirty=False)
        assert marrow.screen.buffer[0][2].bg == "494d64"
        assert colored_cells(marrow.screen, bracket) == {(15, 0): paired}
        marrow.send(b"\x1b[27u")
        marrow.status("NORMAL", dirty=False)
        marrow.resize(13, 10)
        marrow.wait(lambda: not colored_cells(marrow.screen, bracket), "no half-pair on the clipped row")
        marrow.send(b"yow")
        marrow.wait(lambda: colored_cells(marrow.screen, bracket) == {start: paired, (4, 1): paired},
                    "both ends of a wrapped pair")

        # Negotiate synchronized output with the real terminal encoder. Delimit
        # observations by emitted frames, not 150 ms sleeps or PTY read boundaries.
        assert b"\x1b[?2026$p" in marrow.output
        marrow.send(b"\x1b[?2026;2$y")
        frames = YankFrames(marrow, yank)
        marrow.stream = frames
        color = (default_fg, False)
        expected = {(x, 0): color for x in range(2, 13)} | {(x, 1): color for x in range(2, 5)}
        offset = expect_pulse(marrow, frames, b"yy", expected)
        assert OSC not in marrow.output[offset:]
        assert colored_cells(marrow.screen, bracket) == {start: paired, (4, 1): paired}
        marrow.resize(72, 10)
        marrow.wait(lambda: colored_cells(marrow.screen, bracket) == {start: paired, (15, 0): paired},
                    "unwrapped pair after resize")
        marrow.send(b":vsplit\r")
        marrow.wait(lambda: marrow.screen.cursor.x > 36, "focused right pane in a shared-buffer split")
        x = marrow.screen.cursor.x
        assert colored_cells(marrow.screen, bracket) == {(x, 0): paired, (x + 13, 0): paired}
        marrow.send(b"lv3l")
        marrow.status("VISUAL", dirty=False)
        assert marrow.screen.buffer[0][x + 1].bg == "494d64"
        offset = expect_pulse(marrow, frames, b" y", {(x + i, 0): color for i in range(1, 5)})
        assert wire(b"abcd") in marrow.output[offset:]
        marrow.send(b"\x17h")
        marrow.wait(lambda: colored_cells(marrow.screen, bracket) == {start: paired, (15, 0): paired},
                    "bracket paint follows split focus")
        marrow.send(b"3G$")
        marrow.cursor_on("{")
        assert not colored_cells(marrow.screen, bracket)
        finish(marrow)
        copies(marrow, [b"abcd"])
    assert path.read_bytes() == original


def copy_path(binary, root):
    path = root / "résumé file.txt"
    original = b"local named\n"
    path.write_bytes(original)
    alias = root / "alias.txt"
    alias.symlink_to(path.name)
    other = root / "other.txt"
    other.write_bytes(b"second\n")
    encoded = os.fsencode(path.resolve(strict=True))
    with Pty(binary, root, alias.name, columns=120, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=path.name, position="1:1")
        before = marrow.screen.display
        marrow.send(b'w"ayiw0yiw:copypa')  # Unnamed holds "local", a holds "named".
        marrow.see("Built-in")
        assert OSC not in marrow.output
        expect_copy(marrow, b"\t\r", encoded)
        marrow.status("NORMAL", dirty=False, buffer=path.name, position="1:1")
        assert marrow.screen.display == before  # Silent success.

        alias.unlink()
        alias.symlink_to(other.name)  # Still copy the opened buffer's resolved path.
        marrow.send(b"A unsaved\x1b")
        marrow.status("NORMAL", dirty=True, buffer=path.name, position="1:19")
        expect_copy(marrow, b":copypath\r", encoded)
        marrow.status("NORMAL", dirty=True, buffer=path.name, position="1:19")
        expect_copy(marrow, b":copy\r", b"local")
        marrow.send(b'"ap')
        marrow.see("local named unsavednamed")
        assert path.read_bytes() == original

        marrow.send(b":vsplit other.txt\r")
        marrow.status("NORMAL", dirty=False, buffer=other.name)
        expect_copy(marrow, b":copypath\r", os.fsencode(other.resolve(strict=True)))
        marrow.send(b":copypath not-a-path\r")
        marrow.see(":copypath takes no arguments")
        marrow.send(b"\x03:enew\r")
        marrow.status("NORMAL", dirty=False, buffer="[No Name]")
        marrow.send(b":copypath\r")
        marrow.see("Buffer has no file path")
        finish(marrow)
        copies(marrow, [encoded, encoded, b"local", os.fsencode(other.resolve(strict=True))])
    assert path.read_bytes() == original

    unsafe = root / "unsafe\x1b]5522;injected.txt"
    unsafe.write_bytes(b"not copied")
    with Pty(binary, root, unsafe.name, columns=120, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b":copypath\r")
        marrow.see("Unsafe file path; clipboard unchanged")
        finish(marrow)
        copies(marrow, [])

    markdown = root / "reader.md"
    markdown.write_bytes(b"# Reader\n")
    with Pty(binary, root, markdown.name, columns=120, rows=12) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=markdown.name)
        marrow.send(b"gm")
        marrow.status("NORMAL", dirty=False, buffer="[Rendered]")
        marrow.send(b":copypath\r")
        marrow.see("Rendered Markdown is read-only")
        finish(marrow)
        copies(marrow, [])
    assert not (root / "helper-log").exists()


def export(binary, root):
    boundary = b"a" * 3071 + "界".encode() + b"b" * (65536 - 3074)
    large = b"y" * (65536 + 1)
    (root / "large.txt").write_bytes(boundary + b"\n" + large)
    sentinel = root / "existing.txt"
    sentinel.write_bytes(b"do not replace")
    (root / "link.txt").symlink_to(sentinel)
    (root / "dangling.txt").symlink_to(root / "not created.txt")
    with Pty(binary, root, "large.txt", columns=115, rows=10) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="large.txt")
        expect_copy(marrow, b" y$", boundary)
        marrow.send(b"j0\"+c$")
        marrow.see("Clipboard copy exceeds 64 KiB; export with :copyfile PATH")
        # Refused Change must swallow normal, picker, terminal and Ex chords.
        marrow.send(b":qa!\rdd\x13\x1f\x17vs :term\r")
        marrow.send(b"\x03")
        for path in ("existing.txt", "link.txt", "dangling.txt"):
            marrow.send(f":copyfile {path}\r".encode())
            marrow.see("Export failed:")
        marrow.send(b":copyfile new export.txt\r")
        marrow.see("Exported oversized copy")
        saved = root / "new export.txt"
        assert saved.read_bytes() == large
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert sentinel.read_bytes() == b"do not replace"
        assert (root / "link.txt").is_symlink() and (root / "dangling.txt").is_symlink()
        assert not (root / "not created.txt").exists()
        marrow.send(b":copyfile another.txt\r")
        marrow.see("No oversized copy to export")
        marrow.send(b"k0 y$")
        marrow.wait(lambda: marrow.output.count(START) == 2, "second clipboard copy")
        marrow.send(b"j0 y$")
        marrow.see("export with :copyfile PATH")
        expect_copy(marrow, b"k0 y$", boundary)
        marrow.send(b":copyfile old.txt\r")
        marrow.see("No oversized copy to export")
        marrow.send(b":qa\r")  # oversized clipboard change did not edit
        marrow.finish()
        copies(marrow, [boundary] * 3)
    assert not (root / "helper-log").exists()


def helper_log(root):
    log = root / "helper-log"
    return log.read_text().splitlines() if log.exists() else []


def assert_helper_reaped(root):
    pid = int((root / "helper-pid").read_text())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f"clipboard helper was not reaped: {pid}")


def paste(binary, root):
    (root / "a.txt").write_bytes(b"start here\r\nfinish\r\n")
    (root / "b.txt").write_bytes(b"spare\n")
    (root / "payload").write_bytes("λ\n".encode() + INJECTION + b":qa!\n")
    mode = root / "helper-mode"
    mode.write_text("ok")
    with Pty(binary, root, "a.txt", columns=120, rows=14) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="a.txt")
        marrow.send(b"yiw:paste\r")
        marrow.see("Pasted clipboard text")
        marrow.send(b":w\r")
        marrow.see("Wrote")
        assert (root / "a.txt").read_bytes() == (
            "sλ\r\n".encode() + INJECTION + b":qa!\r\ntart here\r\nfinish\r\n")
        marrow.send(b"u:w\r")
        marrow.wait(lambda: (root / "a.txt").read_bytes() == b"start here\r\nfinish\r\n", "undo clipboard paste")
        expect_copy(marrow, b":copy\r", b"start")
        for helper_mode, message in [("bad", "does not contain UTF-8"), ("failure", "clipboard helper failed"),
                                     ("overflow", "clipboard text exceeds 16 MiB"), ("hang", "clipboard helper timed out")]:
            mode.write_text(helper_mode)
            marrow.send(b":paste\r")
            marrow.see(message)
            marrow.status("NORMAL", dirty=False, buffer="a.txt")
            assert_helper_reaped(root)

        for keys in (b'"+cc', b":copypath\r", b"l0", b":e!\r", b"\x1b[O\x1b[I", b":vsplit b.txt\r", b"s "):
            mode.write_text("slow")
            gate = root / "helper-gate"
            gate.unlink(missing_ok=True)
            before = len(helper_log(root))
            marrow.send(b":paste\r")
            marrow.wait(lambda: len(helper_log(root)) > before, "explicit paste helper start")
            marrow.send(keys)
            if keys == b'"+cc':
                marrow.see("Clipboard request already in progress")
                marrow.send(b"dd:qa!\r\x03")
            elif keys == b":copypath\r":
                marrow.see("Clipboard request already in progress")
            elif keys == b"s ":
                marrow.see("Open Buffers")
                marrow.send(b"\x03")
            elif keys.startswith(b":vsplit"):
                marrow.status("NORMAL", dirty=False, buffer="b.txt")
            elif keys == b":e!\r":
                marrow.see("Reloaded from disk")
            gate.touch()
            if keys == b"\x1b[O\x1b[I":
                marrow.see("Pasted clipboard text")
                marrow.send(b"u")
                marrow.status("NORMAL", dirty=False, buffer="a.txt")
                continue
            marrow.see("Clipboard paste canceled")
            marrow.status("NORMAL", dirty=False, buffer="b.txt" if keys.startswith(b":vsplit") or keys == b"s " else "a.txt")
        mode.write_text("hang")
        before = len(helper_log(root))
        marrow.send(b":paste\r")
        marrow.wait(lambda: len(helper_log(root)) > before, "explicit paste helper start before exit")
        finish(marrow)
        assert_helper_reaped(root)
        copies(marrow, [b"start"])
    expected = "pbpaste" if sys.platform == "darwin" else ("wl-paste" if os.environ.get("WAYLAND_DISPLAY") else "xclip")
    assert helper_log(root) == [expected] * 13


def parked_caret(binary, root):
    path = root / "a.txt"
    original = b"abcde\r\nsecond row\r\nthird row\r\n"
    path.write_bytes(original)
    (root / "payload").write_bytes(b"Z\nnext")
    (root / "helper-mode").write_text("ok")
    with Pty(binary, root, path.name, columns=120, rows=14) as marrow:
        marrow.status("NORMAL", dirty=False, position="1:1")
        marrow.send(b":e!\r")  # The buffer revision now differs from the editor generation.
        marrow.see("Reloaded from disk")
        marrow.send(b"2G2l:vsplit\r")
        marrow.wait(lambda: marrow.screen.cursor.x > 60, "focus in right split")
        expect_copy(marrow, b'3G0"+dd', b"third row\n")
        marrow.send(b"gg0:putcut\r\x17h")
        marrow.status("NORMAL", dirty=True, position="3:3")
        marrow.cursor_on("c")
        marrow.send(b"\x17lgg0:paste\r")
        marrow.see("Pasted clipboard text")
        marrow.send(b"\x17h")
        marrow.status("NORMAL", dirty=True, position="4:3")
        marrow.cursor_on("c")
        marrow.send(b":w\r")
        modified = b"aZ\r\nnextbcde\r\nthird row\r\nsecond row\r\n"
        marrow.wait(lambda: path.read_bytes() == modified, "paste and recovered cut saved exactly")

        marrow.send(b"\x17lu\x17h")
        marrow.status("NORMAL", dirty=True, position="3:3")
        marrow.send(b"\x17lu\x17h")
        marrow.status("NORMAL", dirty=True, position="2:3")
        marrow.send(b"\x17lu\x17h")
        marrow.cursor_on("c")
        assert path.read_bytes() == modified  # Undo is not a write.
        marrow.send(b":w\r")
        marrow.wait(lambda: path.read_bytes() == original, "undo saved exact original bytes")
        finish(marrow)
        copies(marrow, [b"third row\n"])


def install_shims(directory):
    directory.mkdir()
    # Absolute interpreter, no shell execution and no command lookup outside shims.
    python = Path(sys.executable).absolute()
    assert not any(c.isspace() for c in str(python)), python
    for name in ("pbpaste", "wl-paste", "xclip"):
        shim = directory / name
        shim.write_text(f"#!{python}\n" + HELPER)
        shim.chmod(0o700)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=lambda path: Path(path).resolve(strict=True))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="marrow-clipboard-pty-") as temp:
        parent = Path(temp)
        shims = parent / "bin"
        install_shims(shims)
        cases = [("operators", operators), ("highlights", highlights), ("copypath", copy_path), ("export", export),
                 ("paste-x11", paste), ("parked-caret", parked_caret)]
        if sys.platform != "darwin":
            cases.append(("paste-wayland", paste))
        for name, run in cases:
            env = {"PATH": str(shims), "LC_ALL": "C", "PYTHONUTF8": "1", "MARROW_LSP": "off"}
            if name == "paste-wayland":
                env["WAYLAND_DISPLAY"] = "marrow-hermetic-fake-wayland"
            # Do not inherit display sockets, bus or SSH endpoints, profiles,
            # startup hooks, executable lookup, terminal sessions, or state.
            with patch.dict(os.environ, env, clear=True), pty_module.isolated_case(parent, name) as root:
                run(args.binary, root)
    print("Blood Marrow clipboard PTY checks passed")


if __name__ == "__main__":
    main()
