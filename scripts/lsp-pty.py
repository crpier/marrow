#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Controlling PTY, stdio peers only. No Cargo, Node, or language server needed."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import threading
import time
from unittest.mock import patch


CTRL_C = b"\x03"
CTRL_O = b"\x0f"
CTRL_T = b"\x14"
ESC = b"\x1b"
ORIGIN = "// 😀 call\r\nUNRELATED\r\nSEARCH_NEXT\r\n"
HELPER = "// top\r\n// 😀 from_disk\r\njump_after\r\n"


def note(root, event, **fields):
    with (root / "events.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"event": event, **fields}, ensure_ascii=True) + "\n")


def read_message():
    line = sys.stdin.buffer.readline()
    if not line:
        return None
    assert line.startswith(b"Content-Length: "), line
    size = int(line.split(b":")[1])
    assert sys.stdin.buffer.readline() == b"\r\n"
    return json.loads(sys.stdin.buffer.read(size))


PEER_OUTPUT = threading.Lock()


def send_message(**message):
    data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode()
    with PEER_OUTPUT:
        sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        sys.stdout.buffer.flush()


def respond(request, result):
    send_message(id=request["id"], result=result)


def location(path, row, column):
    position = {"line": row, "character": column}
    return {"uri": path.as_uri(), "range": {"start": position, "end": position}}


def peer(program, argv):
    root = Path.cwd()
    if program == "cargo":
        assert argv == ["locate-project", "--workspace", "--message-format", "plain"], argv
        manifest = next((p / "Cargo.toml" for p in (root, *root.parents) if (p / "Cargo.toml").is_file()), None)
        assert manifest is not None, root
        note(manifest.parent, "cargo", cwd=str(root))
        print(manifest)
        return
    args = {"rust-analyzer": [], "ty": ["server"], "typescript-language-server": ["--stdio"],
            "ngserver": ["--stdio", "--tsProbeLocations", ".", "--ngProbeLocations", "."], "blood": ["lsp"]}
    assert argv == args[program]
    note(root, "start", tool=program, pid=os.getpid())
    opening = read_message()
    assert opening is not None and opening["method"] == "initialize"
    assert opening["params"]["rootUri"] == root.as_uri()
    note(root, "initialize")
    if program == "blood":
        blood_peer(root, opening)
        return
    mode = (root / "scenario").read_text()
    if mode == "quickfix":
        quickfix_peer(root, opening)
        return
    if mode == "inspection":
        inspection_peer(root, opening)
        return
    if mode == "ts-inspection":
        ts_peer(root, opening)
        return
    if mode == "malformed":
        sys.stdout.buffer.write(b"Content-Length: 4\r\n\r\n{bad")
        sys.stdout.buffer.flush()
        sys.stdin.buffer.read()
        return
    if mode == "crash":
        sys.exit(12)
    if mode == "held-initialize":
        while not (root / "init").exists():
            time.sleep(0.005)
    encoding = "utf-8" if mode == "utf8" else "utf-16"
    caps = dict(textDocumentSync={"openClose": True, "change": 2}, definitionProvider=True,
                referencesProvider=True, implementationProvider=True, documentSymbolProvider=True)
    # Exercise the UTF-16 default and explicit UTF-8 separately.
    if encoding == "utf-8":
        caps["positionEncoding"] = encoding
    respond(opening, {"capabilities": caps})
    if mode == "held-initialize":
        send_message(method="experimental/serverStatus", params={"quiescent": False})

        def finish_index():
            while not (root / "index").exists():
                time.sleep(0.005)
            send_message(method="experimental/serverStatus", params={"quiescent": True})
            (root / "indexed").touch()

        threading.Thread(target=finish_index, daemon=True).start()
    documents = {}
    held = None
    after_shutdown = False
    while (request := read_message()) is not None:
        method = request["method"]
        params = request["params"]
        assert not after_shutdown or method == "exit"
        if method == "initialized":
            note(root, "ready")
        elif method in ("textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"):
            info = params["textDocument"]
            uri = info["uri"]
            if method == "textDocument/didOpen":
                assert uri not in documents
                documents[uri] = (info["version"], info["text"])
                note(root, "open", tool=program, uri=uri, version=info["version"],
                     text=info["text"], language=info["languageId"])
            elif method == "textDocument/didChange":
                old_version, old = documents[uri]
                assert info["version"] > old_version
                change, = params["contentChanges"]
                old_lines = old.replace("\r\n", "\n").split("\n")
                last = old_lines[-1]
                units = len(last.encode("utf-8")) if encoding == "utf-8" else len(last.encode("utf-16-le")) // 2
                assert change["range"] == {"start": {"line": 0, "character": 0},
                                           "end": {"line": len(old_lines)-1, "character": units}}
                documents[uri] = (info["version"], change["text"])
                note(root, "change", tool=program, uri=uri, version=info["version"], text=change["text"])
            else:
                del documents[uri]
                note(root, "close", uri=uri)
        elif method == "textDocument/definition":
            uri = params["textDocument"]["uri"]
            note(root, "definition", uri=uri, position=params["position"], text=documents[uri][1])
            variant = (root / "reply").read_text() if (root / "reply").is_file() else "default"
            if variant == "hold":
                held = request
                continue
            if variant == "bad-location":
                respond(request, location(root / "helper.rs", 2, 4))  # inside the surrogate pair
                continue
            if variant == "multi":
                respond(request, [location(root / "a space.rs", 0, 0), location(root / "z.rs", 0, 0),
                                  location(root / "not-regular.rs", 0, 0)])
                continue
            if mode == "angular":
                assert program == "ngserver"
                destination = root / "component.ts"
                assert documents[destination.as_uri()][1] == "COMPONENT!\n"
                respond(request, location(destination, 0, 3))
                continue
            if mode == "utf8":
                assert params["position"] == {"line": 0, "character": 8}
                respond(request, location(root / "other.ts", 0, 8))
                continue
            if mode == "held-initialize":
                assert params["position"] == {"line": 0, "character": 6}
                assert documents[uri][1] == ORIGIN.replace("call", "call!")
                destination = root / "helper.rs"
                assert documents[destination.as_uri()][1] == "// unsaved\r\n" + HELPER
                one = location(destination, 2, 6)
            else:
                one = location(root / "target.rs", 0, 0)
            respond(request, [one, {"targetUri": one["uri"], "targetSelectionRange": one["range"],
                                    "targetRange": one["range"]}])
        elif method == "$/cancelRequest":
            note(root, "cancel", id=params["id"])
            if held is not None:
                assert held["id"] == params["id"]
                respond(held, location(root / "z.rs", 0, 0))
                note(root, "late-reply")
                held = None
        elif method in ("textDocument/references", "textDocument/implementation"):
            uri = params["textDocument"]["uri"]
            assert documents[uri][1] == ORIGIN.replace("call", "call!")
            if method.endswith("references"):
                assert params["context"] == {"includeDeclaration": False}
            note(root, method.split("/")[1])
            respond(request, [location(root / "helper.rs", 2, 6)])
        elif method == "textDocument/documentSymbol":
            note(root, "symbols")
            uri = params["textDocument"]["uri"]
            start = {"line": 0, "character": 0}
            stop = {"line": 2, "character": 11}
            name = {"line": 2, "character": 0}
            respond(request, [{"name": "Outer", "kind": 5, "range": {"start": start, "end": stop},
                               "selectionRange": {"start": start, "end": start},
                               "children": [{"name": "Inner", "kind": 6, "range": {"start": name, "end": stop},
                                             "selectionRange": {"start": name, "end": stop}}]}])
        elif method == "shutdown":
            note(root, "shutdown")
            respond(request, None)
            after_shutdown = True
        elif method == "exit":
            assert after_shutdown
            note(root, "exit")
            return
        else:
            raise AssertionError(request)


def blood_peer(root, opening):
    assert (root / "package.blood").is_file()
    params = opening["params"]
    assert params["workspaceFolders"] == [{"uri": root.as_uri(), "name": root.name}]
    assert "utf-16" in params["capabilities"]["general"]["positionEncodings"]
    caps = dict(positionEncoding="utf-16", textDocumentSync={"openClose": True, "change": 1,
                "save": {"includeText": False}}, definitionProvider=True, hoverProvider=True,
                documentSymbolProvider=True, workspaceSymbolProvider=True, foldingRangeProvider=True)
    respond(opening, {"capabilities": caps, "serverInfo": {"name": "blood", "version": "0.0.22"}})
    sources = {}
    prior_version = 0
    awaiting_publish = None
    shutdown = False
    origin, helper = ((root / name).as_uri() for name in ("src/main.blood", "src/helper.blood"))
    target = location(root / "src/helper.blood", 2, 6)

    def diagnostic(version, label):
        item = {"range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 10}},
                "source": "blood", "severity": 1, "message": label}
        payload = dict(uri=origin, diagnostics=[item] if label else [])
        if version is not None:
            payload["version"] = version
        send_message(method="textDocument/publishDiagnostics", params=payload)

    while (request := read_message()) is not None:
        method = request["method"]
        params = request["params"]
        assert not shutdown or method == "exit"
        if method == "initialized":
            note(root, "ready")
        elif method in ("textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"):
            info = params["textDocument"]
            uri = info["uri"]
            assert uri in (origin, helper), f"unexpected package companion: {uri}"
            if method == "textDocument/didClose":
                del sources[uri]
                note(root, "close", uri=uri)
                continue
            version = info["version"]
            assert version > prior_version
            prior_version = version
            if method == "textDocument/didOpen":
                assert uri not in sources and info["languageId"] == "blood"
                text = info["text"]
                note(root, "open", uri=uri, version=version)
                if uri == origin:
                    diagnostic(None, "VERSIONLESS BLOOD DIAGNOSTIC")
            else:
                old, _ = sources[uri]
                change, = params["contentChanges"]
                assert set(change) == {"text"}, "Blood sync is full text, not a ranged edit"
                text = change["text"]
                note(root, "change", uri=uri, text=text, version=version)
                if uri == origin:
                    diagnostic(old, "STALE BLOOD DIAGNOSTIC")
                    if "call!" in text:
                        # Wait for a later definition request so the test observes
                        # the stale publication with no fresh one to overwrite it.
                        awaiting_publish = version
                    else:
                        diagnostic(version, "")
            sources[uri] = (version, text)
        elif method in ("textDocument/hover", "textDocument/definition"):
            assert params["textDocument"]["uri"] == origin
            assert params["position"] == {"line": 0, "character": 6}, params
            assert sources[helper][1] == "// unsaved\r\n" + HELPER
            if method == "textDocument/hover":
                note(root, "hover")
                respond(request, {"contents": {"kind": "markdown", "value": "```blood\nfn helper() -> i64\n```\n\nUnsaved Blood hover docs"}})
            else:
                note(root, "definition")
                if awaiting_publish is not None:
                    diagnostic(awaiting_publish, "current Blood diagnostic")
                    awaiting_publish = None
                    respond(request, None)
                else:
                    respond(request, target)
        elif method == "textDocument/documentSymbol":
            assert params["textDocument"]["uri"] == helper
            assert sources[helper][1] == "// unsaved\r\n" + HELPER
            note(root, "symbols")
            selection = {"start": target["range"]["start"], "end": {"line": 2, "character": 15}}
            respond(request, [dict(name="unsaved_outline", kind=12, range=selection, selectionRange=selection)])
        elif method == "shutdown":
            note(root, "shutdown")
            respond(request, None)
            shutdown = True
        elif method == "exit":
            assert shutdown
            note(root, "exit")
            return
        else:
            raise AssertionError(request)


def quickfix_peer(root, opening):
    respond(opening, {"capabilities": {"textDocumentSync": {"openClose": True, "change": 1},
                                       "referencesProvider": True}})
    while (request := read_message()) is not None:
        method = request["method"]
        params = request["params"]
        if method in ("textDocument/didOpen", "textDocument/didChange"):
            info = params["textDocument"]
            uri = info["uri"]
            note(root, "quickfix-synced", uri=uri, version=info["version"])
            if uri.endswith("/main.rs") and method == "textDocument/didChange":
                continue  # Main's original diagnostic is now display-only.
            if uri.endswith("/destination.rs"):
                continue
            spots = [(0, 0, "stale main issue")] if uri.endswith("/main.rs") else [
                (0, 0, "hidden short issue"), (1, 2, "hidden long issue")]
            label = "current " if method == "textDocument/didChange" else ""
            issues = [{"range": location(root, row, column)["range"], "message": label + message,
                       "severity": 2, "source": "fake"} for row, column, message in spots]
            send_message(method="textDocument/publishDiagnostics", params={"uri": uri,
                         "version": info["version"], "diagnostics": issues})
        elif method == "textDocument/references":
            dest = root / "destination.rs"
            unicode = location(dest, 0, 6)
            respond(request, [unicode, location(dest, 0, 3), unicode, location(dest, 1, 8200)])
        elif method == "shutdown":
            respond(request, None)
        elif method == "exit":
            return
        elif method not in ("initialized", "textDocument/didClose", "$/cancelRequest"):
            raise AssertionError(request)


def inspection_peer(root, opening):
    respond(opening, {"capabilities": {"textDocumentSync": 1, "hoverProvider": True}})
    uri = (root / "main.rs").as_uri()
    doc = {"version": 0, "text": ""}
    held = None
    opener = 0
    hazard = "\x1b]52;c;UNTRUSTED_OSC_PAYLOAD\x07\x1b[31m\u202e"

    def issue(row, col, end, severity, label):
        return {"range": {"start": {"line": row, "character": col},
                          "end": {"line": row, "character": end}},
                "severity": severity, "source": "fixture", "message": label}

    def publish(name):
        params = {"uri": uri, "version": doc["version"]}
        if name == "initial":
            del params["version"]  # clean first open only
            params["diagnostics"] = [issue(0, 6, 10, 1, "initial-error" + hazard),
                                     issue(0, 6, 10, 2, "warning-detail\nsecond detail row"),
                                     issue(2, 2, 3, 3, "last-info")]
        elif name == "fresh":
            params["diagnostics"] = [issue(0, 3, 5, 1, "fresh-emoji" + hazard)]
        elif name == "clear":
            params["diagnostics"] = []
        elif name == "malformed":
            params["diagnostics"] = [issue(0, 4, 5, 1, "wrong-surrogate")]
        else:
            params["diagnostics"] = [issue(0, 0, 1, 1, "unexpected-stale")]
            if name == "old":
                params["version"] = opener
            elif name == "unversioned":
                del params["version"]
            elif name == "foreign":
                params["uri"] = (root / "not-open.rs").as_uri()
        send_message(method="textDocument/publishDiagnostics", params=params)
        note(root, "published", name=name)

    def mailbox():
        while True:
            path = root / "publish"
            if path.exists():
                name = path.read_text()
                if name:
                    path.unlink()
                    publish(name)
            time.sleep(0.005)

    threading.Thread(target=mailbox, daemon=True).start()
    for request in iter(read_message, None):
        method, params = request["method"], request["params"]
        if method == "initialized":
            continue
        if method == "textDocument/didOpen":
            assert params["textDocument"]["uri"] == uri
            doc = params["textDocument"]
            opener = doc["version"]
            note(root, "open", text=doc["text"])
            publish("initial")
        elif method == "textDocument/didChange":
            version = params["textDocument"]["version"]
            assert version > doc["version"]
            doc = {"version": version, "text": params["contentChanges"][0]["text"]}
            note(root, "change", text=doc["text"])
        elif method == "textDocument/hover":
            assert params["textDocument"]["uri"] == uri
            note(root, "hover", text=doc["text"], position=params["position"])
            mode = (root / "reply").read_text() if (root / "reply").exists() else "default"
            if mode == "hold":
                held = request
            elif mode == "malformed":
                respond(request, {"contents": {"kind": "markdown", "value": 23}})
            else:
                value = "```rust\nfn sample()" + hazard + "\n```\n" + "\n".join(f"Documentation {i:02}" for i in range(32))
                respond(request, {"contents": {"kind": "markdown", "value": value}})
        elif method == "$/cancelRequest":
            if held is not None:
                assert params["id"] == held["id"]
                respond(held, {"contents": "DELAYED_HOVER_MUST_NOT_INSTALL"})
                held = None
                note(root, "late-reply")
        elif method == "shutdown":
            respond(request, None)
        elif method == "exit":
            note(root, "exit")
            return
        else:
            raise AssertionError(request)


def ts_peer(root, opening):
    extension = "typescript.tsserverRequest"
    respond(opening, {"capabilities": {"textDocumentSync": 1,
                                    "executeCommandProvider": {"commands": [extension, "do-not-run"]}}})
    uri = (root / "main.ts").as_uri()
    document = None
    canceled = None

    def reply(request, command, label):
        start = {"line": 1, "offset": 4}
        end = {"line": 1, "offset": 6}
        items = [{"startLocation": start, "endLocation": end, "message": label,
                  "category": "error", "source": "ts-fixture"},
                 {"startLocation": {"line": 1, "offset": 9999}, "endLocation": {"line": 1, "offset": 9999},
                  "message": "ts-bogus-position", "category": "error"}] if label else []
        respond(request, {"command": command, "success": True, "body": items})

    for request in iter(read_message, None):
        method, params = request["method"], request["params"]
        if method == "initialized":
            continue
        if method == "textDocument/didOpen":
            document = params["textDocument"]["text"]
            note(root, "open", text=document)
            send_message(method="textDocument/publishDiagnostics", params={"uri": uri, "diagnostics": []})
        elif method == "textDocument/didChange":
            document = params["contentChanges"][0]["text"]
            note(root, "change", text=document)
        elif method == "workspace/executeCommand":
            assert params["command"] == extension
            command, options = params["arguments"]
            assert options == {"file": uri, "includeLinePosition": True}
            assert command in ("syntacticDiagnosticsSync", "semanticDiagnosticsSync", "suggestionDiagnosticsSync")
            note(root, "ts-check", command=command, text=document)
            if "call!\r" in document:
                assert command == "syntacticDiagnosticsSync"
                canceled = request
            else:
                label = "ts-fresh-finding" if command == "semanticDiagnosticsSync" and "call!?" in document else None
                reply(request, command, label)
        elif method == "$/cancelRequest":
            if canceled is not None:
                assert params["id"] == canceled["id"]
                reply(canceled, "syntacticDiagnosticsSync", "ts-stale-finding")
                canceled = None
                note(root, "ts-cancel")
        elif method == "shutdown":
            respond(request, None)
        elif method == "exit":
            note(root, "exit")
            return
        else:
            raise AssertionError(request)


def events(root, event):
    log = root / "events.jsonl"
    if not log.exists():
        return []
    lines = log.read_text().split("\n")[:-1]
    return [entry for line in lines if (entry := json.loads(line))["event"] == event]


def await_event(marrow, root, event, count=1):
    marrow.wait(lambda: len(events(root, event)) >= count, f"{count} × {event} in {root.name}")


def status(marrow, name, position=None):
    def seen():
        line = marrow.screen.display[-1]
        return line.startswith(" NORMAL ") and name in line and (position is None or line.endswith(f" {position}"))
    marrow.wait(seen, f"{name} at {position or 'any caret'}")


def workspace(root, name, mode="normal"):
    directory = root / name
    directory.mkdir()
    (directory / "Cargo.toml").write_text("[workspace]\n")
    (directory / "scenario").write_text(mode)
    return directory


def finish(marrow):
    marrow.send(b":qa!\r")
    marrow.finish()


def navigation(Pty, binary, root):
    work = workspace(root, "navigation", "held-initialize")
    (work / "main.rs").write_bytes(ORIGIN.encode())
    (work / "helper.rs").write_bytes(HELPER.encode())
    (work / "a space.rs").write_text("SPACE_TARGET\n")
    (work / "z.rs").write_text("Z_TARGET\n")
    os.mkfifo(work / "not-regular.rs")
    with Pty(binary, work, "main.rs", columns=100, rows=24) as marrow:
        status(marrow, "main.rs", "1:1")
        await_event(marrow, work, "initialize")
        # Indexing can overlap input. The first draw and the edit are both
        # observable while the peer is still withholding initialize.
        marrow.send(b"A!" + ESC)
        marrow.see("call!")
        (work / "init").touch()
        await_event(marrow, work, "open")
        assert not events(work, "definition")
        marrow.send(b":e helper.rs\r")
        status(marrow, "helper.rs")
        await_event(marrow, work, "open", 2)
        marrow.send(b"ggO// unsaved" + ESC)
        marrow.see("unsaved")
        status(marrow, "helper.rs")
        marrow.send(b":e main.rs\r")
        status(marrow, "main.rs")
        marrow.send(b"05lgd")
        marrow.see("Waiting for language server")
        assert not events(work, "definition")
        (work / "index").touch()
        marrow.wait(lambda: (work / "indexed").exists(), "rust-analyzer quiescent")
        await_event(marrow, work, "definition")
        status(marrow, "helper.rs", "3:7")
        marrow.send(b"/jump_after\r")
        status(marrow, "helper.rs", "4:1")
        marrow.send(CTRL_O)
        status(marrow, "helper.rs", "3:7")
        marrow.send(CTRL_T)
        status(marrow, "main.rs", "1:7")
        marrow.send(b"gd")
        status(marrow, "helper.rs", "3:7")
        marrow.send(b":vsplit\r")
        marrow.send(CTRL_T)
        status(marrow, "main.rs", "1:7")
        marrow.send(b":close\r")
        status(marrow, "helper.rs", "3:7")
        marrow.send(CTRL_T)
        status(marrow, "main.rs", "1:7")
        (work / "reply").write_text("bad-location")
        marrow.send(b"gd")
        marrow.see("No usable language server results")
        status(marrow, "main.rs", "1:7")
        (work / "reply").write_text("hold")
        marrow.send(b"gd")
        await_event(marrow, work, "definition", 4)
        # A newer key invalidates the request even if it leaves the caret
        # unchanged. The late reply must not visit z.rs.
        marrow.send(ESC)
        await_event(marrow, work, "late-reply")
        status(marrow, "main.rs", "1:7")
        (work / "reply").write_text("multi")
        marrow.send(b"gd")
        marrow.see("Definitions")
        marrow.see("SPACE_TARGET")
        marrow.send(CTRL_T)
        marrow.see("Regex")
        marrow.send(CTRL_C)
        status(marrow, "main.rs", "1:7")
        marrow.send(b"gd")
        marrow.see("Definitions")
        # A preflighted result can also go stale on disk while the picker is open.
        (work / "a space.rs").write_text("CHANGED_SINCE_LOOKUP\n")
        marrow.send(b"\r")
        marrow.see("Language server destination changed")
        marrow.send(CTRL_C)
        status(marrow, "main.rs", "1:7")
        marrow.send(b"gd")
        marrow.see("Definitions")
        marrow.send(b"z.rs\r")
        status(marrow, "z.rs", "1:1")
        marrow.send(CTRL_O)
        status(marrow, "main.rs", "1:7")
        marrow.send(b"gd")
        marrow.see("Definitions")
        marrow.send(b"\t\t\x13")
        status(marrow, "a space.rs", "1:1")
        marrow.wait(lambda: "z.rs" in marrow.screen.display[0], "second marked definition enrolled")
        marrow.send(b":close\r")
        status(marrow, "main.rs", "1:7")
        for binding, title in ((b"grr", "References"), (b"gri", "Implementations")):
            marrow.send(binding)
            marrow.see(title)
            marrow.see("from_disk")
            marrow.send(CTRL_C)
            status(marrow, "main.rs", "1:7")
        marrow.send(b"grs")
        marrow.see("Document Symbols")
        marrow.send(b"Inner")
        marrow.see("Outer::Inner")
        marrow.send(b"\r")
        status(marrow, "main.rs", "3:1")
        marrow.send(CTRL_O)
        status(marrow, "main.rs", "1:7")
        assert len(events(work, "start")) == 1
        finish(marrow)
    assert events(work, "shutdown") and events(work, "exit")
    assert (work / "main.rs").read_bytes() == ORIGIN.encode()
    assert (work / "helper.rs").read_bytes() == HELPER.encode()


def quickfix_pins(Pty, binary, root):
    work = workspace(root, "quickfix-pins", "quickfix")
    original = {"main.rs": b"main source\n", "helper.rs": b"hidden source\n" + b"b" * 5000 + b"\n",
                "destination.rs": "// 😀 exact hit\n".encode() + b"c" * 8250 + b"\n"}
    for name, data in original.items():
        (work / name).write_bytes(data)

    def exact_path(name):
        return CTRL_T * 2 + b"\x1b[200~" + os.fsencode(work / name) + b"\x1b[201~"

    reader = "[Quickfix List] [-]"
    with Pty(binary, work, "main.rs", columns=127, rows=32) as marrow:
        marrow.see("stale main issue")
        marrow.send(b"A!" + ESC)
        await_event(marrow, work, "quickfix-synced", 2)
        marrow.send(b":e helper.rs\r")
        marrow.see("hidden short issue")
        marrow.send(b"A!" + ESC)
        await_event(marrow, work, "quickfix-synced", 4)
        marrow.see("current hidden short issue")
        marrow.send(b":e main.rs\r")
        status(marrow, "main.rs [+]")
        marrow.send(b"sd" + exact_path("helper.rs"))
        marrow.see("Diagnostics")
        marrow.see("2/2")
        marrow.see("Warning (fake): current")
        marrow.see("hidden source!")  # Preview is the loaded, hidden buffer.
        marrow.send(b"\t\t\x11dd:w! rejected.rs\r")
        status(marrow, reader, "1:1")
        marrow.see("helper.rs|1 col 1| Warning (fake): current hidden short issue")
        marrow.see("helper.rs|2 col 3| Warning (fake): current hidden long issue")
        marrow.send(b"\r")
        status(marrow, "helper.rs [+]", "1:1")
        marrow.see("hidden source!")  # The pin captured and checked dirty text.
        marrow.send(b"2Grd]q")
        status(marrow, "helper.rs [+]", "2:3")  # The long diagnostic had no complete evidence.
        marrow.send(b"\x11")  # Close the reader, without losing the list.
        status(marrow, "helper.rs [+]", "2:3")
        marrow.send(b"grr")
        marrow.see("References")
        marrow.send(exact_path("destination.rs"))
        marrow.see("3/3")  # One repeated location deduplicates; other columns don't.
        marrow.send(b"\x11dd:w! rejected.rs\r")
        status(marrow, reader, "1:1")
        marrow.see("destination.rs|1 col 4|")
        marrow.see("destination.rs|1 col 9|")
        marrow.see("destination.rs|2 col 8201|")
        destination = work / "destination.rs"
        try:
            # The truncated preview isn't a complete line. A new snapshot at
            # the original coordinate remains visitable, not relocatable.
            destination.write_bytes(original["destination.rs"].replace(b"c" * 8250, b"d" * 8250))
            marrow.send(b"G\r")
            status(marrow, "destination.rs", "2:8201")
        finally:
            destination.write_bytes(original["destination.rs"])
        finish(marrow)
    assert {(work / name).name: (work / name).read_bytes() for name in original} == original
    assert not (work / "rejected.rs").exists()


def inspection(Pty, binary, root):
    work = workspace(root, "inspection", "inspection")
    main = work / "main.rs"
    main.write_bytes(ORIGIN.encode())
    with Pty(binary, work, "main.rs", columns=100, rows=20) as marrow:
        def markup(title):
            return any(title in row for row in marrow.screen.display)

        def no_markup(*titles):
            marrow.wait(lambda: not any(markup(title) for title in titles), f"hidden: {titles}")

        def screen_caret():
            return (marrow.screen.cursor.x, marrow.screen.cursor.y)

        def publish(name):
            stage = work / "publish-next"
            stage.write_text(name)
            stage.rename(work / "publish")
            marrow.wait(lambda: events(work, "published")[-1]["name"] == name, f"sent {name}")

        status(marrow, "main.rs", "1:1")
        marrow.see("initial-error")
        marrow.see("last-info")
        no_markup("Diagnostics", "Symbol help")
        marrow.send(b"2]d")
        status(marrow, "main.rs", "3:3")
        marrow.see("Diagnostics")
        marrow.send(b"]d")  # wrap, deduplicating the two issues at the same position
        status(marrow, "main.rs", "1:7")
        marrow.see("Diagnostics")
        marrow.see("warning-detail")
        source = screen_caret()
        marrow.send(b"g;")
        marrow.wait(lambda: screen_caret()[1] != source[1], "focused diagnostic preview")
        marrow.send(b"j")
        marrow.wait(lambda: screen_caret()[1] >= source[1] + 3, "moving the preview caret")
        marrow.send(ESC)
        marrow.wait(lambda: screen_caret() == source, "return to source caret")
        no_markup("Diagnostics")
        marrow.send(CTRL_O)
        status(marrow, "main.rs", "3:3")
        marrow.send(b"[d")
        status(marrow, "main.rs", "1:7")
        marrow.send(b"h")  # different command closes the unfocused popup and still acts
        status(marrow, "main.rs", "1:6")
        no_markup("Diagnostics")
        marrow.send(b"g;")
        marrow.see("Diagnostics")
        marrow.send(ESC)
        no_markup("Diagnostics")

        # Observe both panes without putting the popup over either split divider.
        marrow.send(b":vsplit\r")
        marrow.wait(lambda: sum(row.count("initial-error") for row in marrow.screen.display) == 2,
                 "inline messages in both splits")
        marrow.send(b":close\r")
        marrow.wait(lambda: sum(row.count("initial-error") for row in marrow.screen.display) == 1,
                 "original pane after closing split")

        marrow.send(b"ggOnew" + ESC)
        status(marrow, "main.rs", "1:3")
        marrow.wait(lambda: "call" in marrow.screen.display[1] and "initial-error" in marrow.screen.display[1],
                 "old diagnostics follow the edited line")
        marrow.send(b"]d")
        marrow.see("No diagnostics in this document")
        status(marrow, "main.rs", "1:3")
        marrow.send(b"u")
        marrow.wait(lambda: "call" in marrow.screen.display[0] and "initial-error" in marrow.screen.display[0],
                 "old anchor through undo")
        marrow.send(b"gg05lA!")
        await_event(marrow, work, "change")
        marrow.wait(lambda: events(work, "change")[-1]["text"] == ORIGIN.replace("call", "call!"), "unsaved sync")
        marrow.see("initial-error")
        for name in ("old", "unversioned", "foreign", "malformed"):
            publish(name)
        publish("fresh")
        no_markup("initial-error", "fresh-emoji", "unexpected-stale", "wrong-surrogate")
        marrow.send(ESC)
        marrow.see("fresh-emoji")
        marrow.send(b"0]d")
        status(marrow, "main.rs", "1:4")  # start of the UTF-16 surrogate pair
        marrow.see("Diagnostics")
        marrow.send(b"A?")
        marrow.wait(lambda: events(work, "change")[-1]["text"] == ORIGIN.replace("call", "call!?"), "second unsaved sync")
        marrow.see("fresh-emoji")
        publish("clear")
        no_markup("fresh-emoji", "Diagnostics")
        marrow.send(ESC)
        status(marrow, "main.rs", "1:12")
        marrow.send(b"05lK")
        await_event(marrow, work, "hover")
        marrow.see("Symbol help")
        marrow.see("fn sample()")
        no_markup("```", "UNTRUSTED_OSC_PAYLOAD")
        status(marrow, "main.rs", "1:7")
        hover = events(work, "hover")[-1]
        assert hover["text"] == ORIGIN.replace("call", "call!?") and hover["position"] == {"line": 0, "character": 6}
        source = screen_caret()
        marrow.send(b"K")
        marrow.wait(lambda: screen_caret()[1] != source[1], "focused symbol help")
        marrow.send(b"\x04" * 4)
        marrow.see("Documentation 31")
        marrow.send(b":idshouldnotedit")
        marrow.see("Symbol help")
        status(marrow, "main.rs", "1:7")
        marrow.send(b"q")
        no_markup("Symbol help")
        marrow.wait(lambda: screen_caret() == source, "caret after quitting help")
        assert len(events(work, "hover")) == 1

        (work / "reply").write_text("hold")
        marrow.send(b"K")
        await_event(marrow, work, "hover", 2)
        marrow.send(b"Kj")  # repeat in flight must not spawn another lookup; j still moves
        await_event(marrow, work, "late-reply")
        status(marrow, "main.rs", "2:7")
        no_markup("Symbol help", "DELAYED_HOVER_MUST_NOT_INSTALL")
        (work / "reply").write_text("malformed")
        marrow.send(b"K")
        marrow.see("Invalid language server reply")
        assert len(events(work, "hover")) == 3
        assert not any(token in marrow.output for token in
                       (b"UNTRUSTED_OSC_PAYLOAD", b"\x1b]52;", b"unexpected-stale", b"wrong-surrogate"))
        finish(marrow)
    assert main.read_bytes() == ORIGIN.encode()
    assert events(work, "exit")


def ts_diagnostics(Pty, binary, root):
    work = workspace(root, "ts-inspection", "ts-inspection")
    (work / "package.json").write_text("{}")
    source = work / "main.ts"
    source.write_bytes(ORIGIN.encode())
    with Pty(binary, work, "main.ts", columns=100, rows=20) as marrow:
        await_event(marrow, work, "open")
        marrow.send(b"A!")
        await_event(marrow, work, "ts-check")
        assert events(work, "ts-check")[0]["text"] == ORIGIN.replace("call", "call!")
        marrow.send(b"?")
        await_event(marrow, work, "ts-cancel")
        await_event(marrow, work, "ts-check", 4)
        fresh = events(work, "ts-check")[1:]
        assert [event["command"] for event in fresh] == ["syntacticDiagnosticsSync", "semanticDiagnosticsSync",
                                                       "suggestionDiagnosticsSync"]
        assert all(event["text"] == ORIGIN.replace("call", "call!?") for event in fresh)
        assert not any("ts-fresh-finding" in row for row in marrow.screen.display)
        marrow.send(ESC)
        marrow.see("ts-fresh-finding")
        marrow.send(b"[d")
        status(marrow, "main.ts", "1:4")
        marrow.see("Diagnostics")
        marrow.send(b"u")
        await_event(marrow, work, "ts-check", 7)
        marrow.wait(lambda: not any("ts-fresh-finding" in row for row in marrow.screen.display), "fresh TS empty clear")
        assert b"ts-stale-finding" not in marrow.output and b"ts-bogus-position" not in marrow.output
        finish(marrow)
    assert source.read_bytes() == ORIGIN.encode()
    assert len(events(work, "start")) == 1 and events(work, "exit")


def utf8_and_exclusion(Pty, binary, root):
    work = workspace(root, "node", "utf8")
    (work / "package.json").write_text("{}")
    (work / "main.tsx").write_bytes(ORIGIN.encode())
    (work / "other.ts").write_text("// 😀 target\n")
    nested = work / "nested"
    nested.mkdir()
    (nested / "deno.json").write_text("{}")
    (nested / "excluded.ts").write_text("DENO_NESTED\n")
    with Pty(binary, work, "nested/excluded.ts", columns=98, rows=20) as marrow:
        status(marrow, "excluded.ts", "1:1")
        marrow.send(b"gd")
        marrow.see("No language workspace")
        assert not events(work, "start")
        marrow.send(b"A dirty" + ESC)
        marrow.see("DENO_NESTED dirty")
        status(marrow, "excluded.ts")
        marrow.send(b":e main.tsx\r")
        status(marrow, "main.tsx", "1:1")
        await_event(marrow, work, "open")
        marrow.send(b"05lgd")
        status(marrow, "other.ts", "1:7")
        await_event(marrow, work, "open", 2)
        marrow.send(CTRL_T)
        status(marrow, "main.tsx", "1:7")
        finish(marrow)
    assert [entry["language"] for entry in events(work, "open")] == ["typescriptreact", "typescript"]
    assert len(events(work, "start")) == 1 and events(work, "exit")


def angular(Pty, binary, root):
    work = workspace(root, "angular", "angular")
    (work / "angular.json").write_text("{}")
    (work / "template.html").write_text("TEMPLATE\n")
    (work / "component.ts").write_text("COMPONENT\n")
    (root / "plain.html").write_text("PLAIN_HTML\n")
    (root / "standalone.rs").write_text("STANDALONE\n")
    with Pty(binary, root, "plain.html", columns=108, rows=20) as marrow:
        status(marrow, "plain.html", "1:1")
        marrow.send(b"gd")
        marrow.see("No language workspace")
        marrow.send(b":e standalone.rs\r")
        status(marrow, "standalone.rs", "1:1")
        marrow.send(b"gd")
        marrow.see("No language workspace")
        marrow.send(b":e angular/template.html\r")
        status(marrow, "template.html", "1:1")
        await_event(marrow, work, "open")
        marrow.send(b":e angular/component.ts\r")
        status(marrow, "component.ts", "1:1")
        marrow.send(b"A!" + ESC)
        status(marrow, "component.ts", "1:10")
        marrow.send(b":e angular/template.html\r")
        status(marrow, "template.html", "1:1")
        marrow.send(b"gd")
        status(marrow, "component.ts", "1:4")
        marrow.send(CTRL_T)
        status(marrow, "template.html", "1:1")
        finish(marrow)
    angular_docs = [item for item in events(work, "open") if item["tool"] == "ngserver"]
    assert [item["language"] for item in angular_docs] == ["html", "typescript"]
    assert len([item for item in events(work, "start") if item["tool"] == "ngserver"]) == 1
    assert not events(root, "start") and not events(root, "cargo")
    assert (work / "component.ts").read_text() == "COMPONENT\n"


def reuse(Pty, binary, root):
    roots = [workspace(root, f"pool{i}") for i in range(5)]
    files = ["main.rs", "a.py", "main.rs", "main.rs", "main.rs"]
    for i, folder in enumerate(roots):
        if files[i].endswith(".py"):
            (folder / "pyproject.toml").write_text("[project]\nname = 'fixture'\n")
        (folder / files[i]).write_text(f"ROOT_NUMBER_{i}\n")
        (folder / "target.rs").write_text(f"TARGET_NUMBER_{i}\n")
    with Pty(binary, roots[0], files[0], columns=112, rows=24) as marrow:
        await_event(marrow, roots[0], "open")
        marrow.send(b"A!" + ESC)
        await_event(marrow, roots[0], "change")
        for i in (1, 2, 3, 0, 4):
            marrow.send(f":e {roots[i] / files[i]}\r".encode())
            status(marrow, f"pool{i}/{files[i]}")
            await_event(marrow, roots[i], "open")
        await_event(marrow, roots[1], "exit")  # root 0's recent use saves it from eviction
        marrow.send(f":e {roots[0] / files[0]}\r".encode())
        status(marrow, "pool0/main.rs")
        marrow.send(b"gd")
        await_event(marrow, roots[0], "definition")
        assert events(roots[0], "definition")[0]["text"] == "ROOT_NUMBER_0!\n"
        status(marrow, "target.rs", "1:1")
        finish(marrow)
    assert [len(events(folder, "start")) for folder in roots] == [1, 1, 1, 1, 1]
    assert all(events(folder, "exit") for folder in roots)


def reopen(Pty, binary, root):
    work = workspace(root, "reopen")
    main = work / "main.rs"
    main.write_text("OLD_DISK\n")
    (work / "target.rs").write_text("OTHER_DISK\n")
    with Pty(binary, work, "main.rs", columns=108, rows=20) as marrow:
        await_event(marrow, work, "open")
        marrow.send(b"A!" + ESC)
        status(marrow, "main.rs", "1:9")
        await_event(marrow, work, "change")
        marrow.send(b":e target.rs\r")
        status(marrow, "target.rs")
        await_event(marrow, work, "open", 2)
        marrow.send(b":e main.rs\r")
        status(marrow, "main.rs")
        marrow.send(b":bd!\r")
        status(marrow, "target.rs")
        await_event(marrow, work, "close")
        assert events(work, "close")[0]["uri"] == main.as_uri()
        assert main.read_text() == "OLD_DISK\n"
        main.write_text("NEW_DISK\n")
        marrow.send(b":e main.rs\r")
        status(marrow, "main.rs")
        await_event(marrow, work, "open", 3)
        latest = events(work, "open")[-1]
        assert latest["text"] == "NEW_DISK\n" and latest["version"] > events(work, "change")[0]["version"]
        finish(marrow)
    assert len(events(work, "start")) == 1 and events(work, "exit")


def stopped(pid, description):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError(f"{description} peer was not reaped")


def quit_during_initialize(Pty, binary, root):
    work = workspace(root, "quit-during-initialize", "held-initialize")
    (work / "main.rs").write_text("plain\n")
    with Pty(binary, work, "main.rs", columns=96, rows=20) as marrow:
        status(marrow, "main.rs", "1:1")
        await_event(marrow, work, "initialize")
        finish(marrow)
    stopped(events(work, "start")[0]["pid"], "initializing")


def failure(Pty, binary, root, mode, path=None):
    work = workspace(root, mode, mode)
    (work / "main.rs").write_text("plain\n")
    with patch.dict(os.environ, {} if path is None else {"PATH": str(path)}):
        with Pty(binary, work, "main.rs", columns=96, rows=20) as marrow:
            status(marrow, "main.rs", "1:1")
            marrow.see("Language server:")
            marrow.send(b"A safe" + ESC)
            marrow.see("plain safe")
            status(marrow, "main.rs")
            finish(marrow)
    assert (work / "main.rs").read_text() == "plain\n"
    starts = events(work, "start")
    if mode != "missing":
        assert len(starts) == 1
        stopped(starts[0]["pid"], mode)
    else:
        assert not starts


def blood_package(root, name):
    work = root / name
    source = work / "src"
    source.mkdir(parents=True)
    (work / "package.blood").write_text('Package { name: "pty_fixture" }\n')
    (source / "main.blood").write_bytes(ORIGIN.encode())
    (source / "helper.blood").write_bytes(HELPER.encode())
    return work


def blood_navigation(Pty, binary, root):
    work = blood_package(root, "blood-work")
    nested = blood_package(work, "nested")
    pin = root / "unrelated-project"
    pin.mkdir()
    with Pty(binary, pin, str(work / "src/main.blood"), columns=110, rows=22) as marrow:
        status(marrow, "main.blood", "1:1")
        await_event(marrow, work, "open")
        marrow.send(f":project {pin}\r".encode())
        marrow.send(f":e {work / 'src/helper.blood'}\r".encode())
        status(marrow, "helper.blood")
        await_event(marrow, work, "open", 2)
        marrow.send(b"ggO// unsaved" + ESC)
        marrow.see("// unsaved")
        status(marrow, "helper.blood")
        marrow.send(b"grs")
        marrow.see("Document Symbols")
        marrow.see("unsaved_outline")
        marrow.send(b"\r")
        status(marrow, "helper.blood", "3:7")

        # Open the nested package first, then return to the outer warm server.
        marrow.send(f":e {nested / 'src/main.blood'}\r".encode())
        await_event(marrow, nested, "open")
        marrow.send(f":e {work / 'src/main.blood'}\r".encode())
        status(marrow, "main.blood", "1:1")
        marrow.send(b"05lK")
        marrow.see("Unsaved Blood hover docs")
        assert all("VERSIONLESS BLOOD DIAGNOSTIC" not in row for row in marrow.screen.display)
        marrow.send(ESC)
        marrow.wait(lambda: all("Unsaved Blood hover docs" not in row for row in marrow.screen.display), "hover dismissed")
        marrow.send(b"gd")
        status(marrow, "helper.blood", "3:7")
        marrow.send(CTRL_O)
        status(marrow, "main.blood", "1:7")
        marrow.send(b"gd")
        status(marrow, "helper.blood", "3:7")
        marrow.send(b"/jump_after\r")
        status(marrow, "helper.blood", "4:1")
        marrow.send(CTRL_T)
        status(marrow, "main.blood", "1:7")
        marrow.send(b"grn")
        marrow.see("Blood language server does not support rename")
        marrow.send(b"gra")
        marrow.see("Blood language server does not support quick fixes")
        marrow.send(b"grr")
        marrow.see("lookup is not supported by this language server")

        marrow.send(b"A!" + ESC)
        marrow.see("call!")
        status(marrow, "main.blood")
        marrow.send(b"05lK")  # The response is a wire barrier after the stale publication.
        marrow.see("Unsaved Blood hover docs")
        assert all("STALE BLOOD DIAGNOSTIC" not in row for row in marrow.screen.display)
        marrow.send(ESC)
        marrow.wait(lambda: all("Unsaved Blood hover docs" not in row for row in marrow.screen.display), "hover dismissed")
        marrow.send(b"gd")  # Release the current-version publication without jumping.
        marrow.see("current Blood diagnostic")
        marrow.send(b"g;")
        marrow.see("Error (blood): current Blood diagnostic")
        marrow.send(ESC)
        marrow.wait(lambda: all("Error (blood):" not in row for row in marrow.screen.display), "diagnostic help dismissed")
        marrow.send(b"$x")
        marrow.wait(lambda: all("current Blood diagnostic" not in row for row in marrow.screen.display), "current diagnostics cleared")
        marrow.send(b"g;")
        marrow.see("No diagnostics on this line")
        finish(marrow)
    assert len(events(work, "start")) == len(events(nested, "start")) == 1
    assert len(events(work, "open")) == 2  # Nested source is never overlaid on the outer server.
    assert events(work, "exit") and events(nested, "exit")
    assert (work / "src/main.blood").read_bytes() == ORIGIN.encode()
    assert (work / "src/helper.blood").read_bytes() == HELPER.encode()


def blood_exclusion(Pty, binary, root):
    work = blood_package(root, "blood-exclusion")
    # Relative PATH's slashless lookup, including '.' and empty entries, must
    # not execute a project file. Even starting the peer would log the error.
    shim(work, "blood")
    with patch.dict(os.environ, {"PATH": ":.:src:"}):
        with Pty(binary, work, "src/main.blood", columns=100, rows=20) as marrow:
            status(marrow, "main.blood")
            marrow.see("Blood compiler (set BLOOD to an absolute path)")
            finish(marrow)
    with patch.dict(os.environ, {"MARROW_LSP": "off"}):
        with Pty(binary, work, "src/main.blood", columns=100, rows=20) as marrow:
            status(marrow, "main.blood")
            marrow.send(b"K")
            marrow.see("No language server for this file")
            finish(marrow)
    assert not events(work, "start")


def shim(directory, program):
    cmd = " ".join(map(shlex.quote, [sys.executable, "-I", "-u", str(Path(__file__).resolve()), "--peer", program]))
    target = directory / program
    target.write_text(f'#!/bin/sh\nexec {cmd} "$@"\n')
    target.chmod(0o700)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = str(args.binary.resolve(strict=True))
    spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("windows-pty.py"))
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    with tempfile.TemporaryDirectory(prefix="blood-lsp-") as temporary:
        root = Path(temporary).resolve()
        tools = root / "bin"
        tools.mkdir(mode=0o700)
        preflight = root / "only-cargo"
        preflight.mkdir(mode=0o700)
        shim(preflight, "cargo")
        for tool in ("cargo", "rust-analyzer", "ty", "typescript-language-server", "ngserver", "blood"):
            shim(tools, tool)
        env = {"PATH": str(tools), "LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CEILING_DIRECTORIES": str(root)}
        with patch.dict(os.environ, env, clear=True):
            for run in (blood_navigation, blood_exclusion, navigation, inspection, ts_diagnostics, quickfix_pins,
                        utf8_and_exclusion, angular, reuse, reopen, quit_during_initialize):
                with harness.pty.isolated_case(root, run.__name__ + "-state"):
                    run(harness.Pty, binary, root)
            for mode in ("missing", "malformed", "crash"):
                with harness.pty.isolated_case(root, mode + "-state"):
                    failure(harness.Pty, binary, root, mode, preflight if mode == "missing" else None)
    print("Blood LSP navigation, symbol help, diagnostics and server lifecycle PTY passed")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--peer":
        peer(sys.argv[2], sys.argv[3:])
    else:
        main()
