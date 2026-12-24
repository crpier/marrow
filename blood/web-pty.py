#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise web snapshots through a PTY with an isolated, network-free curl double."""

import argparse
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import termios
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("den_markdown_pty", Path(__file__).with_name("markdown-pty.py"))
markdown = importlib.util.module_from_spec(spec)
spec.loader.exec_module(markdown)
Pty, command, points_at = markdown.windows.Pty, markdown.command, markdown.points_at
ESC, CTRL_C, CTRL_O = markdown.ESC, markdown.CTRL_C, markdown.CTRL_O
SECRET = "NEVER_RECALL_9976"
BASE = "https://fixture.invalid"

# Python is resolved once by the harness. The double never launches a tool,
# evaluates the URL, opens a socket, or reads anything outside its fixture.
DOUBLE = r'''
import json, os, signal, sys, time
from pathlib import Path
from urllib.parse import urlsplit

log = Path(__file__).resolve().with_name("calls.jsonl")
argv = sys.argv[1:]
url = argv[-1]
p = urlsplit(url)
assert p.hostname in {"fixture.invalid", "raw.githubusercontent.com"}, url
assert p.scheme in ("http", "https") and not p.fragment and not p.username
redirect = "=https" if p.scheme == "https" else "=http,https"
assert argv == ["--disable", "--silent", "--globoff", "--location", "--max-redirs", "5",
    "--proto", "=http,https", "--proto-redir", redirect, "--disallow-username-in-url",
    "--max-time", "8", "--max-filesize", "2097152", "--write-out", "%{http_code}",
    "--url", url], argv
assert set(os.environ) <= {"LC_CTYPE"}, sorted(os.environ)
previous = [json.loads(line)["url"] for line in log.read_text().splitlines()] if log.exists() else []
count = previous.count(url)
with log.open("a") as out:
    out.write(json.dumps({"url": url, "pid": os.getpid()}) + "\n")

path = p.path
body, status = b"first line\nweb target\nfinal line", b"200"
if path == "/app.ts":
    body = "export const value = '世界';\nweb target\nfinal line".encode()
    if count == 1:
        body, status = b"DO NOT INSTALL", b"503"
    elif count == 2:
        body = b"export const value = 2;\nweb target refreshed\nfinal line"
if path == "/docs/guide.md":
    body = ("# Remote Heading\n\n[Relative](../code.txt#L2-L3)\n\n[Back to heading](#remote-heading)\n\n"
            "[System-looking](./local.txt)\n\n[Unsafe](file:///local.txt)\n").encode()
    if count == 1:
        body, status = b"DO NOT INSTALL", b"503"
    elif count == 2:
        time.sleep(2)
        body = b"# STALE PROJECTION"
    elif count >= 3:
        body = b"# Fresh Heading\n\n[Relative](../code.txt#L2-L3)"
if path == "/missing":
    body, status = b"DO NOT INSTALL", b"404"
elif path == "/redirect":
    sys.stderr.write("private stderr " + url)
    sys.exit(1)
elif path == "/bad-utf8":
    body = b"headline\n\xff"
elif path == "/binary":
    body = b"headline\0more"
elif path == "/status":
    body, status = b"DO NOT INSTALL", b"2xx"
elif path == "/large":
    body = b"x" * (2 * 1024 * 1024 + 1)
elif path == "/boundary":
    body = (b"bounded line\n" * (2 * 1024 * 1024 // 13))
    body += b"x" * (2 * 1024 * 1024 - len(body))
elif path == "/curl-cap":
    sys.exit(63)
elif path == "/curl-time":
    sys.exit(28)
elif path in ("/slow", "/deadline"):
    # Curl's flags alone are not the deadline. Ignore normal termination and
    # hold stdout open; the editor must stop and reap the actual process.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(30)
    body = b"STALE CHILD"

sys.stdout.buffer.write(body + status)
'''


def files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@contextmanager
def case(parent, name):
    root = parent / name
    root.mkdir(mode=0o700)
    work, tools = root / "work", root / "bin"
    work.mkdir(mode=0o700)
    tools.mkdir(mode=0o700)
    curl = tools / "curl"
    # Use a fixed interpreter, not /usr/bin/env or the child PATH.
    curl.write_text(f"#!{sys.executable}\n" + DOUBLE)
    curl.chmod(0o700)
    # Other tools are tripwires, not symlinks to system tools.
    for name in ("git", "rg", "rust-analyzer", "ty", "typescript-language-server", "marksman"):
        path = tools / name
        path.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                        "Path(__file__).with_name('unexpected-tool').write_text(__file__)\nraise SystemExit(73)\n")
        path.chmod(0o700)
    env = {"PATH": str(tools), "LANG": "C.UTF-8", "DEN_LSP": "on",
           "CURL_HOME": str(root / "config"), "HTTPS_PROXY": "http://unused.invalid:1",
           "SSLKEYLOGFILE": str(work / "must-not-be-created"), "DEN_TEST_SECRET": SECRET}
    for name, dirname in [("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                          ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                          ("XDG_RUNTIME_DIR", "runtime"), ("TMPDIR", "tmp")]:
        path = root / dirname
        path.mkdir(mode=0o700)
        env[name] = str(path)
    env["XDG_CONFIG_DIRS"] = env["XDG_CONFIG_HOME"]
    env["XDG_DATA_DIRS"] = env["XDG_DATA_HOME"]
    fixture_rc = root / "config" / ".curlrc"
    fixture_rc.write_text("url = https://never.invalid\noutput = must-not-be-created\n")
    with patch.dict(os.environ, env, clear=True):
        yield work, tools / "calls.jsonl"
    assert not (tools / "unexpected-tool").exists()
    for name, content in files(root).items():
        if name.startswith(("state/", "home/", "tmp/", "cache/", "data/")):
            assert SECRET.encode() not in content and b"fixture.invalid" not in content, name
            assert b"web target" not in content and b"Remote Heading" not in content, name
    assert not files(root / "home") and not files(root / "tmp") and not files(root / "data")
    assert files(root / "config") == {".curlrc": fixture_rc.read_bytes()}


def calls(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def urls(path):
    return [entry["url"] for entry in calls(path)]


def start(binary, work, *args):
    return Pty(binary, work, *args, columns=188, rows=18)


def caret(den, document, position=None, dirty=False):
    den.status("NORMAL", buffer=document, position=position, dirty=dirty)


def wait_for(den, condition, seconds=3):
    until = time.monotonic() + seconds
    while not condition() and time.monotonic() < until:
        den.read(0.03)
    assert condition(), den.screen.display


def reaped(den, pid):
    def gone():
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False
    wait_for(den, gone)


def startup(binary, work, log):
    url = f"{BASE}/app.ts?token={SECRET}"
    with start(binary, work, url + "#private") as den:
        caret(den, f"{BASE}/app.ts", "1:1")
        assert re.search(r"\d{4}-\d{2}-\d{2} \d\d:\d\d:\d\d UTC", den.screen.display[-1])
        assert SECRET not in markdown.screen(den) and "#private" not in markdown.screen(den)
        assert markdown.ink_at(den, "export").fg == "c6a0f6"
        command(den, "buffers")
        den.see("Buffers")
        den.send(b"\x16")  # The buffer picker may split a loaded web snapshot.
        markdown.windows.caret(den, buffer=f"{BASE}/app.ts", position="1:1", dirty=False, side="right")
        assert urls(log) == [url]
        markdown.quit(den)
    for operand, diagnostic in [(f"{BASE}/missing", "HTTP 404"), ("https://name:password@fixture.invalid/a", "Credentials"),
                                ("https:///fixture.invalid/a", "Invalid HTTP(S) URL")]:
        with start(binary, work, operand) as den:
            assert den.child.wait(timeout=3) == 1
            den.read(0.1)
            assert diagnostic.encode() in den.output, den.output
            assert b"\x1b[?1049h" not in den.output and b"\x1b[?2004h" not in den.output
            if sys.platform != "darwin":
                assert termios.tcgetattr(den.slave) == den.original
            assert SECRET.encode() not in den.output and b"password" not in den.output
    assert urls(log) == [url, f"{BASE}/missing"]
    assert not files(work)


def workflow(binary, work, log):
    origin = work / "local.txt"
    origin.write_text("local text\nkeep me\n")
    before = files(work)
    url = f"{BASE}/app.ts?token={SECRET}"
    with start(binary, work, origin.name) as den:
        caret(den, origin.name, "1:1")
        den.send(b"A dirty" + ESC)
        caret(den, origin.name, "1:16", dirty=True)
        command(den, f"edit {url}#first")
        caret(den, f"{BASE}/app.ts", "1:1")
        assert urls(log) == [url]
        den.send(b"/web target\r")
        points_at(den, "web target")
        den.send(b"vllly")  # Visual yank uses the workspace register bank.
        for keys in [b"i:w malicious\r", b"cw:e https://fixture.invalid/missing\r", b"R:q!\r", b"s:w malicious\r"]:
            den.send(keys + b"\x1b[200~PASTED\nBODY\x1b[201~" + ESC)
            den.see("web target")
            caret(den, f"{BASE}/app.ts")
        for keys in [b"dd", b"p", b"u", b"\x12", b".", b"@a", b"r\x1b[200~X\x1b[201~", b"\x13"]:
            den.send(keys)
            den.see("Web documents are read-only")
            caret(den, f"{BASE}/app.ts")
        for text in ["w created.txt", "write", "wq", "wall", "e!", "%s/web target/changed/", "term",
                     "files", "project", "gitdiff", "paste", "copyfile copy.txt"]:
            command(den, text)
            den.see("Web documents are read-only")
        den.send(b"sf" + ESC)
        caret(den, f"{BASE}/app.ts")
        assert "malicious" not in markdown.screen(den) and "PASTED" not in markdown.screen(den)
        assert urls(log) == [url] and files(work) == before
        den.send(b"2G3l")
        caret(den, f"{BASE}/app.ts", "2:4")
        command(den, "e")
        den.see("HTTP 503")
        caret(den, f"{BASE}/app.ts", "2:4")
        points_at(den, " target")
        command(den, "edit")
        den.see("web target refreshed")
        caret(den, f"{BASE}/app.ts", "2:4")
        assert urls(log) == [url] * 3
        command(den, "vsplit")
        den.see("│")
        markdown.windows.caret(den, buffer=f"{BASE}/app.ts", position="2:4", dirty=False, side="right")
        den.send(b"G")
        caret(den, f"{BASE}/app.ts", "3:1")
        den.send(markdown.CTRL_H)
        markdown.windows.caret(den, buffer=f"{BASE}/app.ts", position="2:4", dirty=False, side="left")
        command(den, "only")
        command(den, "buffers")
        den.see("Buffers")
        den.send(CTRL_C)
        markdown.absent(den, "Buffers")
        caret(den, f"{BASE}/app.ts", "2:4")
        command(den, "qa")
        den.see("Unsaved changes")
        den.send(CTRL_O)
        caret(den, f"{BASE}/app.ts", "1:1")  # Return across the accepted search first.
        den.send(CTRL_O)
        caret(den, origin.name, "1:16", dirty=True)
        den.send(b"p")
        den.see("dirtyweb ")
        command(den, f"e {url}#again")
        caret(den, f"{BASE}/app.ts")
        assert urls(log) == [url] * 3
        den.send(b":")
        den.wait(lambda: "COMMAND" in den.screen.display[-1], "command prompt")
        den.send(b"\x1b[A")
        den.read(0.1)
        assert SECRET not in markdown.screen(den)
        den.send(CTRL_C)
        markdown.quit(den)
    assert files(work) == before


def links(binary, work, log):
    (work / "local.txt").write_text("NEVER OPEN LOCAL DECOY")
    (work / "origin.md").write_text(f"# Source\n\n[Actual label]({BASE}/docs/guide.md?x={SECRET})\n\n"
                                  "https://github.com/acme/demo/blob/cafe7/src/tool.rs#L2-L3\n")
    before = files(work)
    guide = f"{BASE}/docs/guide.md?x={SECRET}"
    with start(binary, work, "origin.md") as den:
        caret(den, "origin.md", "1:1")
        den.send(b"gm")
        den.see("origin.md [Rendered]")
        den.send(b"/Actual label\r")
        points_at(den, "Actual label")
        den.send(b"gf")
        den.see("Remote Heading")
        assert "[Rendered]" in den.screen.display[-1] and SECRET not in den.screen.display[-1]
        assert urls(log) == [guide]
        den.send(b"/Back to heading\r")
        points_at(den, "Back to heading")
        den.send(b"gf")
        points_at(den, "Remote Heading")
        assert urls(log) == [guide]
        den.send(b"/Relative\r")
        points_at(den, "Relative")
        den.send(b"gF")
        points_at(den, "web target")
        caret(den, f"{BASE}/code.txt", "2:1")
        den.send(CTRL_O)
        points_at(den, "Relative")
        den.send(b"/System-looking\r")
        points_at(den, "System-looking")
        den.send(b"gf")
        caret(den, f"{BASE}/docs/local.txt", "1:1")
        assert "NEVER OPEN LOCAL DECOY" not in markdown.screen(den)
        den.send(CTRL_O)
        points_at(den, "System-looking")
        den.send(b"/Unsafe\r")
        points_at(den, "Unsafe")
        den.send(b"gf")
        den.see("No link under the caret")
        assert urls(log) == [guide, f"{BASE}/code.txt", f"{BASE}/docs/local.txt"]
        den.send(b"/Relative\r")
        points_at(den, "Relative")
        command(den, "e")
        den.see("HTTP 503")
        points_at(den, "Relative")
        assert "[Rendered]" in den.screen.display[-1]
        command(den, "e")
        den.see("Refreshing web snapshot")
        wait_for(den, lambda: urls(log).count(guide) == 3)
        pid = calls(log)[-1]["pid"]
        den.send(ESC + b"x:write forbidden\r")
        den.see("Web open canceled")
        points_at(den, "Relative")
        reaped(den, pid)
        command(den, "e")
        den.see("Fresh Heading")
        assert "[Rendered]" in den.screen.display[-1]
        den.send(b"gm")
        den.see("# Fresh Heading")
        den.wait(lambda: "[Rendered]" not in den.screen.display[-1], "source status")
        den.send(b"gm")
        den.wait(lambda: "[Rendered]" in den.screen.display[-1], "reader status")
        assert urls(log) == [guide, f"{BASE}/code.txt", f"{BASE}/docs/local.txt", guide, guide, guide]
        command(den, "e origin.md")
        caret(den, "origin.md", "1:1")
        den.send(b"5GgF")
        caret(den, "https://raw.githubusercontent.com/acme/demo/cafe7/src/tool.rs", "2:1")
        points_at(den, "web target")
        den.send(CTRL_O)
        caret(den, "origin.md", "5:1")
        assert urls(log)[-1] == "https://raw.githubusercontent.com/acme/demo/cafe7/src/tool.rs"
        markdown.quit(den)
    assert files(work) == before


def failures(binary, work, log):
    (work / "origin.txt").write_text("one\nkeep this position\nthree\n")
    before = files(work)
    with start(binary, work, "origin.txt") as den:
        caret(den, "origin.txt", "1:1")
        den.send(b"2G4l")
        caret(den, "origin.txt", "2:5")
        for operand in [f"{BASE}/a%00", f"{BASE}/a%ZZ", f"{BASE}/a b", "file:///decoy.txt",
                        "https://[bad]", "https:///fixture.invalid", "https:fixture.invalid"]:
            command(den, f"e {operand}")
            den.see("Invalid HTTP(S) URL")
            caret(den, "origin.txt", "2:5")
        assert urls(log) == []
        for path, error in [("missing", "HTTP 404"), ("redirect", "Web request failed"),
                            ("bad-utf8", "not UTF-8 text"), ("status", "Missing HTTP status"),
                            ("large", "exceeds 2 MiB"), ("binary", "not UTF-8 text"),
                            ("curl-cap", "exceeds 2 MiB"), ("curl-time", "timed out")]:
            command(den, f"e {BASE}/{path}?q={SECRET}")
            den.see(error)
            caret(den, "origin.txt", "2:5")
            assert "private stderr" not in markdown.screen(den) and "DO NOT INSTALL" not in markdown.screen(den)
        for index, cancel in enumerate((ESC, CTRL_C)):
            seen = len(calls(log))
            command(den, f"e {BASE}/slow")
            den.see("Opening web snapshot")
            wait_for(den, lambda: len(calls(log)) == seen + 1)
            pid = calls(log)[-1]["pid"]
            den.send(cancel + b"x:w accidental\r")
            den.see("Web open canceled")
            caret(den, "origin.txt", "2:5")
            command(den, f"e http://fixture.invalid/code.txt?x=[not-a-glob]&i={index}")
            caret(den, "http://fixture.invalid/code.txt", "1:1")
            reaped(den, pid)
            assert "STALE CHILD" not in markdown.screen(den)
            den.send(CTRL_O)
            caret(den, "origin.txt", "2:5")
        started = time.monotonic()
        command(den, f"e {BASE}/deadline")
        den.see("Opening web snapshot")
        wait_for(den, lambda: "Web request timed out" in markdown.screen(den), seconds=10)
        assert 7.5 <= time.monotonic() - started <= 10
        reaped(den, calls(log)[-1]["pid"])
        caret(den, "origin.txt", "2:5")
        command(den, f"e {BASE}/boundary")
        den.see("bounded line")
        caret(den, f"{BASE}/boundary", "1:1")
        markdown.quit(den)
    assert files(work) == before


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--case", choices=("startup", "workflow", "links", "failures"))
    args = parser.parse_args()
    binary = str(args.binary.absolute())
    with tempfile.TemporaryDirectory(prefix="den-web-pty-") as temp:
        for suite in (startup, workflow, links, failures):
            if args.case is None or suite.__name__ == args.case:
                with case(Path(temp), suite.__name__) as (work, log):
                    suite(binary, work, log)
    print("web PTY passed")


if __name__ == "__main__":
    main()
