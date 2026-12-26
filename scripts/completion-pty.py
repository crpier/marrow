#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Insert completion on a controlling PTY, with an empty PATH or a private stdio peer."""

import argparse
import importlib.util
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import time
from unittest.mock import patch


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wire = load("completion_wire", "lsp-pty.py")
SPACE = b"\x1b[32;5u"
ESC = b"\x1b"
TAB = b"\t"
NORMAL = b"\x03"
SOURCE = "# diagnostics target\r\nvalue = '界😀'; thing\r\nuntouched target\r\n"


def peer():
    root = Path.cwd()
    uri = (root / "main.py").as_uri()
    synced = SOURCE
    held = {}
    resolves = 0

    def edit(row, start, end, text):
        return {"range": {"start": {"line": row, "character": start},
                          "end": {"line": row, "character": end}}, "newText": text}

    imported = edit(0, 0, 0, "from stock import HashMap\n")
    while (request := wire.read_message()) is not None:
        method, p, req = request["method"], request.get("params"), request.get("id")
        if method == "initialize":
            assert p["rootUri"] == root.as_uri()
            wire.respond(request, {"capabilities": {
                "positionEncoding": "utf-16", "textDocumentSync": 1,
                "hoverProvider": True, "definitionProvider": True,
                "completionProvider": {"resolveProvider": True, "triggerCharacters": ["."]},
            }})
        elif method in ("initialized", "textDocument/didClose"):
            pass
        elif method in ("textDocument/didOpen", "textDocument/didChange"):
            doc = p["textDocument"]
            assert doc["uri"] == uri
            synced = doc["text"] if method.endswith("Open") else p["contentChanges"][0]["text"]
            wire.note(root, "synced", text=synced)
            wire.send_message(method="textDocument/publishDiagnostics", params={"uri": uri, "version": doc["version"],
                "diagnostics": [{"range": edit(0, 2, 13, "")["range"], "severity": 2, "message": "Fixture diagnosis"}]})
        elif method == "textDocument/completion":
            assert p["textDocument"] == {"uri": uri}
            assert p["position"]["line"] == 1, (p, synced)
            text = synced.splitlines()[1]
            col = len(text.encode("utf-16-le")) // 2
            assert p["position"]["character"] == col, (p, synced)
            suffix = text.split("; thing")[-1]
            wire.note(root, "completion", suffix=suffix, context=p["context"], bytes=synced)
            unsafe = [{"label": "maliciousCommand", "command": {"command": "never.execute"}},
                      {"label": "maliciousRange", "textEdit": edit(1, 11, col, "bad")},
                      {"label": "maliciousControls", "insertText": "no\x1b]52;c;DANGEROUS\x07"},
                      {"label": "maliciousSnippet", "insertTextFormat": 2, "insertText": "let ${1:x};$0"}]
            if suffix == ".":
                assert p["context"] == {"triggerKind": 2, "triggerCharacter": "."}
                wire.respond(request, {"isIncomplete": True, "items": [
                    {"label": "make", "kind": 6}, {"label": "measure", "kind": 6}, *unsafe]})
            elif suffix == ".me":
                assert p["context"] == {"triggerKind": 3}
                held[req] = [{"label": "measureSTALEResponse", "kind": 6}]
            elif suffix == ".pu":
                wire.respond(request, [{"label": "push", "kind": 2, "detail": "push(first, next)",
                    "documentation": {"kind": "markdown", "value": "Explicit docs\n\x1b]52;c;DANGEROUS\x07\nMore lines"},
                    "insertTextFormat": 2, "textEdit": edit(1, col - 2, col, "push(${1:界}, ${2:value})$0")}])
            elif suffix == ".Ha":
                wire.respond(request, [{"label": "HashMap", "kind": 7, "labelDetails": {"detail": "(import stock)"},
                    "data": {"token": 17}}])
            elif suffix == ".la":
                held[req] = [{"label": "lateReplyMustNotShow", "kind": 6}]
            else:
                wire.respond(request, [])
        elif method == "completionItem/resolve":
            assert p["label"] == "HashMap" and p["data"] == {"token": 17}
            resolves += 1
            wire.note(root, "resolve", count=resolves)
            result = {"label": "HashMap", "data": p["data"], "additionalTextEdits": [imported]}
            if resolves == 1:
                held[req] = result
            else:
                wire.respond(request, result)
        elif method == "$/cancelRequest":
            canceled = p["id"]
            if canceled in held:
                wire.note(root, "cancel", id=canceled)
                wire.send_message(id=canceled, result=held.pop(canceled))
        elif method == "textDocument/hover":
            assert p["textDocument"] == {"uri": uri}
            wire.respond(request, {"contents": {"kind": "plaintext", "value": "Fixture hover help"}})
        elif method == "textDocument/definition":
            assert p["textDocument"] == {"uri": uri}
            wire.respond(request, wire.location(root / "main.py", 2, 0))
        elif method == "shutdown":
            wire.respond(request, None)
        elif method == "exit":
            wire.note(root, "exit")
            return
        else:
            raise AssertionError(request)


def visible(marrow, value):
    return any(value in row for row in marrow.screen.display)


def whole_line(marrow, text):
    return any(row.rstrip().endswith(" " + text) for row in marrow.screen.display)


def no_menu(marrow):
    marrow.wait(lambda: not visible(marrow, " Completion "), "dismissed completion menu")


def selected(marrow, name):
    def seen():
        for y, row in enumerate(marrow.screen.display):
            for match in re.finditer(r"(?<= )" + re.escape(name) + r"(?= |│)", row):
                if marrow.screen.buffer[y][match.start()].bg == "494d64":
                    return True
        return False
    marrow.wait(seen, f"selected suggestion {name!r}")


def source_row(marrow, expected):
    marrow.wait(lambda: whole_line(marrow, expected), f"source line {expected!r}")


def save(marrow, path, expected):
    marrow.send(b":w\r")
    marrow.wait(lambda: path.read_bytes() == expected.encode(), f"saved exact bytes {expected!r}")
    marrow.status("NORMAL", dirty=False)


def pause(marrow):
    until = time.monotonic() + 0.2
    while time.monotonic() < until:
        marrow.read(0.02)


def local(h, binary, root):
    path = root / "notes.py"
    before = "top\n界😀 \nplain row\ncaféine\ncafé\n"
    path.write_bytes(before.encode())
    with h.Pty(binary, root, path.name, columns=78, rows=15) as marrow:
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"2GAca")
        marrow.see(" Completion ")
        marrow.see("caféine")
        source_row(marrow, "界😀 ca")
        marrow.status("INSERT", dirty=True, position="2:8")
        y = marrow.screen.cursor.y
        assert "界😀 ca" in marrow.screen.display[y]
        assert marrow.screen.cursor.x == 9, (marrow.screen.cursor.x, marrow.screen.display)
        marrow.send(b"\x0e")  # Ctrl-n, not an edit
        selected(marrow, "café")
        marrow.send(b"\x1b[A")
        selected(marrow, "caféine")
        marrow.send(b"\x1b[B")
        selected(marrow, "café")
        marrow.send(b"\x10")  # Ctrl-p
        selected(marrow, "caféine")
        source_row(marrow, "界😀 ca")
        marrow.send(b"\x05")
        no_menu(marrow)
        marrow.send(b"f")
        source_row(marrow, "界😀 caf")
        pause(marrow)
        assert not visible(marrow, " Completion ")
        marrow.send(b"\x00")  # legacy Ctrl-Space
        marrow.see(" Completion ")
        marrow.send(TAB)
        source_row(marrow, "界😀 caféine")
        marrow.wait(lambda: not visible(marrow, " Completion "), "accepted local menu")
        assert path.read_bytes() == before.encode()
        marrow.send(NORMAL)
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, before.replace("界😀 ", "界😀 caféine"))
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, before)

        # Tab after a word-ending key in the same unread burst cannot accept
        # an unseen menu; punctuation and Tab outside it remain literal editing.
        marrow.send(b"2GAca\t?!" + NORMAL)
        source_row(marrow, "界😀 ca    ?!")
        save(marrow, path, before.replace("界😀 ", "界😀 ca    ?!"))
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, before)
        # Ctrl-Space in the Ex input must not target the parked document.
        marrow.send(b":" + SPACE + b"w")
        marrow.see(":w")
        assert not visible(marrow, " Completion ")
        marrow.send(NORMAL)
        marrow.status("NORMAL", dirty=False)
        wire.finish(marrow)
    counts = h.pty.usage_counts(h.pty.usage_path())
    for label in ("Completion open <C-Space>", "Completion accept <Tab>", "Completion accept <Down>",
                  "Completion accept <C-n>", "Completion accept <C-p>", "Insert <Tab>"):
        assert counts[label] == 1, (label, counts)


def language(h, binary, root):
    path = root / "main.py"
    path.write_bytes(SOURCE.encode())
    with h.Pty(binary, root, path.name, columns=88, rows=18) as marrow:
        marrow.status("NORMAL", dirty=False)
        wire.await_event(marrow, root, "synced")
        marrow.send(b"2GA.")
        selected(marrow, "make")
        source_row(marrow, "value = '界😀'; thing.")
        assert not visible(marrow, "malicious") and not visible(marrow, "Explicit docs")
        marrow.send(b"me")
        selected(marrow, "measure")
        assert not visible(marrow, "make")
        wire.await_event(marrow, root, "completion", 2)  # refresh intentionally held
        marrow.send(TAB)
        source_row(marrow, "value = '界😀'; thing.measure")
        wire.await_event(marrow, root, "cancel", 1)
        assert not visible(marrow, "measureSTALEResponse")
        marrow.send(NORMAL + b"u")
        marrow.status("NORMAL", dirty=False)

        marrow.send(b"2GA.")
        selected(marrow, "make")
        marrow.send(TAB)
        source_row(marrow, "value = '界😀'; thing.make")
        marrow.send(NORMAL + b"u")
        marrow.status("NORMAL", dirty=False)

        marrow.send(b"2GA.pu")
        selected(marrow, "push")
        assert visible(marrow, "Method") and visible(marrow, "push(first, next)")
        assert not visible(marrow, "Explicit docs")
        marrow.send(SPACE)
        marrow.see("Explicit docs")
        assert b"\x1b]52;c;DANGEROUS" not in marrow.output
        marrow.send(SPACE)
        marrow.wait(lambda: not visible(marrow, "Explicit docs"), "toggled docs off")
        marrow.send(TAB)
        source_row(marrow, "value = '界😀'; thing.push(界, value)")
        marrow.cursor_on("界")
        assert marrow.screen.buffer[marrow.screen.cursor.y][marrow.screen.cursor.x].bg == "494d64"
        marrow.send("é".encode() + TAB)
        marrow.cursor_on("v")
        marrow.send(b"7" + TAB)
        source_row(marrow, "value = '界😀'; thing.push(é, 7)")
        marrow.cursor_on(" ")
        assert path.read_bytes() == SOURCE.encode()
        marrow.send(NORMAL)
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, SOURCE.replace("; thing", "; thing.push(é, 7)"))
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, SOURCE)

        marrow.send(b"2GA.Ha")
        selected(marrow, "HashMap")
        marrow.see("(import stock)")
        marrow.send(TAB)
        wire.await_event(marrow, root, "resolve", 1)
        marrow.send(SPACE)
        marrow.see("Documentation · Ctrl-u/d")
        assert len(wire.events(root, "cancel")) == 1, "documentation unexpectedly canceled resolve"
        marrow.send(b"X")
        wire.await_event(marrow, root, "cancel", 2)
        source_row(marrow, "value = '界😀'; thing.HaX")
        pause(marrow)
        assert not visible(marrow, "from stock")
        marrow.send(NORMAL + b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"2GA.Ha")
        selected(marrow, "HashMap")
        marrow.send(TAB)
        source_row(marrow, "from stock import HashMap")
        source_row(marrow, "value = '界😀'; thing.HashMap")
        assert path.read_bytes() == SOURCE.encode()
        marrow.send(NORMAL)
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, "from stock import HashMap\r\n" + SOURCE.replace("; thing", "; thing.HashMap"))
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True)
        save(marrow, path, SOURCE)

        marrow.send(b"2GA.la")
        marrow.wait(lambda: sum(e["suffix"] == ".la" for e in wire.events(root, "completion")) == 1, "held completion")
        marrow.send(b"\x1b[D")  # moving the caret cancels rather than rebasing a late result
        wire.await_event(marrow, root, "cancel", 3)
        assert not visible(marrow, "lateReplyMustNotShow")
        marrow.send(NORMAL + b"u")
        marrow.status("NORMAL", dirty=False)
        marrow.send(b"2GA.la")
        marrow.wait(lambda: sum(e["suffix"] == ".la" for e in wire.events(root, "completion")) == 2, "second held completion")
        marrow.send(b"\x1b[O")
        marrow.read(.1)
        assert len(wire.events(root, "cancel")) == 3
        marrow.send(b"\x1b[I" + NORMAL)
        wire.await_event(marrow, root, "cancel", 4)
        marrow.send(b"K")
        marrow.see("Fixture hover help")
        assert not visible(marrow, "lateReplyMustNotShow")
        marrow.send(b"gd")
        marrow.status("NORMAL", dirty=True, position="3:1")
        marrow.send(b"ggg;")
        marrow.see("Fixture diagnosis")
        assert path.read_bytes() == SOURCE.encode()
        wire.finish(marrow)
    assert wire.events(root, "exit"), "fake server did not shut down"
    counts = h.pty.usage_counts(h.pty.usage_path())
    expected = {"Completion accept <Tab>": 2, "Completion docs <C-Space>": 3, "Import accept <Tab>": 1,
                "Call accept <Tab>": 1, "Call next argument <Tab>": 1, "Call exit <Tab>": 1}
    assert {label: counts.get(label) for label in expected} == expected, counts
    assert "Insert <Tab>" not in counts, counts
    for private in (".Ha", "HashMap", "thing", "stock", "main.py"):
        assert not any(private in label for label in counts), counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    binary = str(parser.parse_args().binary.resolve(strict=True))
    harness = load("completion_terminal", "windows-pty.py")
    with tempfile.TemporaryDirectory(prefix="blood-insert-completion-") as temp:
        root = Path(temp).resolve()
        tools = root / "bin"
        tools.mkdir(mode=0o700)
        empty = root / "empty"
        empty.mkdir(mode=0o700)
        command = " ".join(map(shlex.quote, [sys.executable, "-I", "-u", str(Path(__file__).resolve()), "--peer"]))
        tool = tools / "ty"
        tool.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
        tool.chmod(0o700)
        env = {"LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_CEILING_DIRECTORIES": str(root)}
        for run, search in ((local, empty), (language, tools)):
            with patch.dict(os.environ, {**env, "PATH": str(search)}, clear=True):
                with harness.pty.isolated_case(root, run.__name__) as work:
                    run(harness, binary, work)
    print("Blood Insert completion PTY passed (local, LSP, undo, stale replies and input ownership)")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--peer":
        assert sys.argv[2:] == ["server"], sys.argv
        peer()
    else:
        main()
