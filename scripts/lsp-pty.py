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
    if program == "ruff":
        assert argv == ["check", "--no-fix", "--no-fix-only", "--no-cache", "--force-exclude",
                        "--output-format=json", "--stdin-filename", str(root / "main.py"), "-"], argv
        text = sys.stdin.buffer.read().decode()
        note(root, "lint", text=text)
        if "print(missing)" in text:
            print(json.dumps([{"code": "F821", "message": "unknown name", "location": {"row": 2, "column": 7},
                               "end_location": {"row": 2, "column": 14}}]))
            raise SystemExit(1)
        print("[]")
        return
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
    if mode == "python-lint":
        assert program == "ty"
        assert opening["params"]["capabilities"]["window"]["workDoneProgress"]
        caps = opening["params"]["capabilities"]["textDocument"]["semanticTokens"]
        assert caps["requests"]["full"] and "selfParameter" in caps["tokenTypes"]
        respond(opening, {"capabilities": {"textDocumentSync": 1, "semanticTokensProvider": {
            "full": True, "legend": {"tokenTypes": ["parameter", "enumMember"], "tokenModifiers": []}}}})
        edited = False
        while request := read_message():
            method = request["method"]
            if method in ("textDocument/didOpen", "textDocument/didChange"):
                doc = request["params"]["textDocument"]
                edited = method.endswith("didChange") and "missing" in request["params"]["contentChanges"][0]["text"]
                if method.endswith("didOpen"):
                    send_message(method="$/progress", params={"token": 7, "value": {"kind": "begin", "title": "Collecting"}})
                    send_message(method="$/progress", params={"token": "7", "value": {"kind": "begin", "title": "Indexing"}})
                    send_message(method="$/progress", params={"token": 7, "value": {
                        "kind": "report", "percentage": 47, "message": "sources"}})
                elif edited:
                    for token in (7, "7"):
                        send_message(method="$/progress", params={"token": token, "value": {"kind": "end"}})
                issue = {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}},
                         "severity": 1, "source": "ty", "message": "type detail"}
                send_message(method="textDocument/publishDiagnostics", params={
                    "uri": doc["uri"], "version": doc["version"], "diagnostics": [issue]})
            elif method == "textDocument/semanticTokens/full":
                assert "position" not in request["params"]
                respond(request, {"data": [0, 0, 1, int(edited), 0]})
            elif method == "shutdown":
                respond(request, None)
            elif method == "exit":
                return
        return
    if mode == "quickfix":
        quickfix_peer(root, opening)
        return
    if mode == "inspection":
        inspection_peer(root, opening)
        return
    if mode == "ts-inspection":
        ts_peer(root, opening)
        return
    if mode in {"occurrences", "rust-occurrences", "python-occurrences"}:
        spec = importlib.util.spec_from_file_location("occurrence_fixture", Path(__file__).with_name("lsp-fixture.py"))
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        expected, run = {
            "occurrences": ("typescript-language-server", fixture.occurrence_peer),
            "rust-occurrences": ("rust-analyzer", fixture.rust_occurrence_peer),
            "python-occurrences": ("ty", fixture.python_occurrence_peer),
        }[mode]
        assert program == expected
        run(root, opening, note)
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
                if mode == "angular" and program == "ngserver" and info["languageId"] == "html" and len(documents) == 2:
                    assert documents[(root / "component.ts").as_uri()][1] == "COMPONENT!\n"
                    assert info["text"] == "TEMPLATE!\n"
                    issue = {"range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 8}},
                             "severity": 1, "source": "ng", "message": "isolated template check"}
                    send_message(method="textDocument/publishDiagnostics", params={"uri": uri, "diagnostics": [issue]})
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
            if method.endswith("references") and params["context"] == {"includeDeclaration": True}:
                # No occurrence stops in these fixtures. Keep the grr contract
                # below unchanged, including the unsaved source assertion.
                assert uri in documents
                respond(request, [])
                continue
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
                documentSymbolProvider=True, workspaceSymbolProvider=root.name != "nested", foldingRangeProvider=True)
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
        elif method == "workspace/symbol":
            assert caps["workspaceSymbolProvider"] and set(params) == {"query"}
            assert sources[helper][1] == "// unsaved\r\n" + HELPER
            note(root, "workspace_symbols", query=params["query"])
            respond(request, [dict(name="workspace_first", kind=12, location=location(root / "src/helper.blood", 0, 0)),
                              dict(name="workspace_choice", kind=12, location=target),
                              dict(name="unresolved", kind=12, location={"uri": helper})])
        elif method == "textDocument/documentSymbol":
            if params["textDocument"]["uri"] != helper or sources[helper][1] != "// unsaved\r\n" + HELPER:
                respond(request, [])
                continue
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
            if params["context"] == {"includeDeclaration": True}:
                respond(request, [])
                continue
            assert params["context"] == {"includeDeclaration": False}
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
        marrow.wait(lambda: "Outer" in marrow.screen.display[-1], "outer symbol breadcrumb")
        requests = len(events(work, "symbols"))
        marrow.send(b"3G0")
        marrow.wait(lambda: "Outer > " in marrow.screen.display[-1] and "Inner" in marrow.screen.display[-1], "nested breadcrumb")
        marrow.send(b"gg05l")
        status(marrow, "main.rs", "1:7")
        assert "Inner" not in marrow.screen.display[-1] and len(events(work, "symbols")) == requests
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


def occurrences(Pty, binary, root):
    work = workspace(root, "occurrences", "occurrences")
    (work / "package.json").write_text("{}")
    main = work / "main.jsx"
    typed = work / "typed.ts"
    original = ("const found = 1;\r\nconst shape = {found};\r\nconst str = '😀'; found + found;\r\n"
                "const shadow = () => { const found = 2; return found; };\r\nconst changed = 0;\r\n"
                "' found values'; // found\r\nconst component = <b>{found}</b>;\r\n")
    main.write_bytes(original.encode())
    typed.write_text("value + value as number\n")
    next_, previous = b"\x0e", b"\x10"
    origin = "1:7"
    positions = [origin, "3:19", "3:27", "5:17", "7:23"]

    def reply(mode):
        ready = work / "reply-next"
        ready.write_text(mode)
        ready.replace(work / "reply")

    def requests():
        return events(work, "occurrence-request")

    reply("empty")
    with Pty(binary, work, main.name, columns=100, rows=20) as marrow:
        def at(position):
            marrow.status("NORMAL", position=position, dirty=True, buffer=main.name)

        def go():
            marrow.send(b"gg0w")
            at(origin)

        def wait_request(count, mode):
            await_event(marrow, work, "occurrence-request", count + 1)
            request = requests()[count]
            assert request["mode"] == mode, request
            return request["id"]

        def wait_late(request):
            marrow.wait(lambda: any(entry["id"] == request for entry in events(work, "occurrence-late")),
                        f"canceled occurrence request {request}")

        def source_top():
            return next(y for y, row in enumerate(marrow.screen.display)
                        if any(label in row for label in ("const found =", "const Xfound =", "value + value")))

        def tinted():
            top = source_top()
            return {(y - top, x) for y in range(top, top + 7) for x in range(marrow.screen.columns)
                    if marrow.screen.buffer[y][x].bg == "494d64"}

        def untinted(position=None, seconds=.21):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                marrow.read(.02)
                assert not tinted(), tinted()
                if position:
                    assert marrow.screen.display[-1].endswith(f" {position}"), marrow.screen.display

        status(marrow, main.name, "1:1")
        marrow.send(b"5G0f0clfound\x1b[27u")
        at("5:21")
        await_event(marrow, work, "occurrence-sync")
        reply("valid")
        go()
        gutter = marrow.screen.display[0].index("const")
        expected = {(int(row) - 1, gutter + int(col) - 1 + i)
                    for row, col in (p.split(":") for p in positions) for i in range(5)}
        marrow.wait(lambda: tinted() == expected, "exact idle occurrence cells, including unsaved use and JSX")
        count = len(requests())
        assert requests()[-1]["text"] == original.replace("changed = 0", "changed = found")
        assert requests()[-1]["position"] == {"line": 0, "character": 6}
        assert marrow.screen.cursor.x == gutter + 6 and marrow.screen.cursor.y == 0
        marrow.cursor_on("f")
        for keys, position in [(b"2" + next_, positions[2]), (b"3" + previous, positions[4]),
                               (next_, origin), (previous, positions[4]), (b"5" + next_, positions[4])]:
            marrow.send(keys)
            at(position)
            assert tinted() == expected
            marrow.cursor_on("f")
        assert len(requests()) == count  # reuse the displayed ring, not an empty refresh

        # History owns the pane even though its parked editor stays in Normal.
        marrow.send(b":history\r")
        marrow.status("HISTORY", dirty=False)
        marrow.see("#1 from #0 current")
        marrow.absent_for("Waiting for language server", seconds=.35)
        assert len(requests()) == count, "idle lookup behind the undo browser"
        marrow.send(b"q")
        at(positions[4])
        marrow.wait(lambda: tinted() == expected, "tint after closing undo history")
        reply("empty")
        marrow.send(CTRL_O)
        at(origin)
        untinted(origin)

        # A failed passive lookup settles, emits no error, and does not poll
        # again until unrelated input. A later explicit key may retry it.
        for mode in ("foreign", "surrogate", "overlap", "unanchored", "error"):
            reply(mode)
            count = len(requests())
            go()
            wait_request(count, mode)
            untinted(origin, seconds=.25)
            assert len(requests()) == count + 1
            marrow.send(next_)
            wait_request(count + 1, mode)
            untinted(origin)
        assert b"PASSIVE_MUST_NOT_LEAK" not in marrow.output

        reply("valid")
        count = len(requests())
        marrow.send(b"2G016l" + next_)  # caret inside object shorthand, not a stop
        at("2:17")
        wait_request(count, "valid")
        untinted("2:17")
        go()
        marrow.wait(lambda: tinted() == expected, "ring from declaration restored")

        # A held idle preview must not block an explicit definition or grr.
        reply("hold")
        count = len(requests())
        go()
        held = wait_request(count, "hold")
        marrow.send(b"gd")
        wait_late(held)
        await_event(marrow, work, "occurrence-definition")
        at("5:7")
        reply("empty")
        marrow.send(CTRL_T)
        at(origin)
        marrow.send(b"grr")
        await_event(marrow, work, "grr")
        marrow.see("References")
        marrow.send(CTRL_C)
        at(origin)

        # Each of these changes ownership or revision while an explicit jump
        # is pending. The server returns the old result even after cancellation.
        for keys, mode, position, needle in (
            (b"lh", "NORMAL", origin, "const found = 1;"),
            (b"iX", "INSERT", None, "const Xfound = 1;"),
            (b":", "PROMPT", None, None),
            (b"\x1b[O", "NORMAL", origin, "const found = 1;"),
            (b":e typed.ts\r", "SWITCH", "1:1", "value + value"),
        ):
            reply("hold")
            count = len(requests())
            marrow.send(b"gg0w" + next_)
            held = wait_request(count, "hold")
            assert requests()[count]["position"] == {"line": 0, "character": 6}
            marrow.send(keys)
            wait_late(held)
            if needle:
                marrow.see(needle)
            if mode == "NORMAL":
                at(position)
            elif mode == "INSERT":
                marrow.status("INSERT", dirty=True, buffer=main.name)
            elif mode == "SWITCH":
                status(marrow, typed.name, position)
                await_event(marrow, work, "occurrence-other-sync")
                before = len(requests())
                marrow.send(b"3" + next_)
                status(marrow, typed.name, "1:9")
                marrow.send(previous)
                status(marrow, typed.name, "1:1")
                marrow.send(b"f+")
                position = "1:7"
                status(marrow, typed.name, position)
                assert len(requests()) == before
            else:
                before = len(requests())
                marrow.send(next_ + previous)
                untinted()
                assert len(requests()) == before
            untinted(position)
            reply("empty")
            if mode == "INSERT":
                marrow.send(b"\x1b[27uu")  # undo only X, not the earlier unsaved reference
            elif mode == "PROMPT":
                marrow.send(CTRL_C)
            elif keys == b"\x1b[O":
                marrow.send(b"\x1b[I")
            elif mode == "SWITCH":
                marrow.send(b":e main.jsx\r")
            go()

        reply("valid")
        go()
        marrow.wait(lambda: tinted() == expected, "validated ring after cancellation cases")
        marrow.send(b"/found\r")
        marrow.see("found")
        marrow.wait(lambda: not tinted() and any(cell.bg == "455c6d" for cell in marrow.screen.buffer[source_top()].values()),
                    "search takes priority over occurrence tint")
        assert b"\x1b]52;" not in marrow.output and b"\x1b]5522;" not in marrow.output
        finish(marrow)
    assert main.read_bytes() == original.encode()
    assert typed.read_text() == "value + value as number\n"
    assert events(work, "exit")

    started = len(events(work, "start"))
    with patch.dict(os.environ, {"MARROW_LSP": "off"}):
        with Pty(binary, work, main.name, columns=100, rows=20) as marrow:
            marrow.send(b"gg0w" + next_ + previous)
            status(marrow, main.name, origin)
            marrow.see("Symbol jumps need language server references")
            marrow.absent_for("Waiting for language server", seconds=.25)
            finish(marrow)
    assert len(events(work, "start")) == started


def python_lint(Pty, binary, root):
    work = workspace(root, "lint", "python-lint")
    (work / "pyproject.toml").write_text("[project]\nname = 'fixture'\n")
    path = work / "main.py"
    source = b"x = 1\r\nprint(x)\r\n"
    path.write_bytes(source)
    tools = root / "lint-bin"
    tools.mkdir()
    shim(tools, "ruff")
    with patch.dict(os.environ, {"PATH": f"{tools}:{os.environ['PATH']}"}), \
            Pty(binary, work, path.name, columns=112, rows=20) as marrow:
        status(marrow, path.name, "1:1")
        marrow.see("type detail")
        def semantic_color(color):
            marrow.wait(lambda: any(cell.data == "x" and cell.fg == color
                                    for cell in marrow.screen.buffer[0].values()), "semantic foreground " + color)
        semantic_color("ee99a0")
        marrow.see("Collecting sources")
        marrow.see("47%")
        marrow.see("Indexing")
        marrow.send(b"2G0fxclmissing\x1b[27u")
        semantic_color("8bd5ca")
        marrow.see("ruff: F821: unknown name")
        marrow.see("ty: type detail")
        marrow.wait(lambda: not any("Collecting" in row or "Indexing" in row for row in marrow.screen.display),
                    "completed progress expires")
        assert events(work, "lint")[-1]["text"] == "x = 1\r\nprint(missing)\r\n"
        marrow.send(b"u")
        marrow.wait(lambda: not any("F821" in row for row in marrow.screen.display)
                    and events(work, "lint")[-1]["text"] == source.decode(), "clear lint after undo")
        marrow.see("type detail")
        semantic_color("ee99a0")
        finish(marrow)
    assert path.read_bytes() == source


def python_occurrences(Pty, binary, root):
    work = workspace(root, "python-occurrences", "python-occurrences")
    (work / "pyproject.toml").write_text("[project]\nname = 'fixture'\n")
    path = work / "main.py"
    source = b"def f(value):\r\n    print('value')\r\n    return 0\r\n"
    path.write_bytes(source)
    with Pty(binary, work, path.name, columns=100, rows=20) as marrow:
        status(marrow, path.name, "1:1")
        marrow.send(b"3G0f0clvalue\x1b[27ugg0fv\x0e")
        status(marrow, path.name, "3:12")
        marrow.send(b"\x10")
        status(marrow, path.name, "1:7")
        finish(marrow)
    assert path.read_bytes() == source
    assert events(work, "exit")


def rust_occurrences(Pty, binary, root):
    work = workspace(root, "rust-occurrences", "rust-occurrences")
    main = work / "main.rs"
    helper = work / "helper.rs"
    original = ('struct Item { value: i32 }\r\n'
                "fn demo<'a>(value: &'a i32) {\r\n"
                '    take("😀", value); // value\r\n'
                '    let _ = Item { value };\r\n'
                '    let Item { value } = item;\r\n'
                '    trace!({ into!(value); });\r\n'
                '    let _ = r###"value"# /* not comment */"###;\r\n'
                '    let _ = /* value /* nested */ */ 0;\r\n'
                '    let _ = 0;\r\n}\r\n'
                'fn unrelated(value: i32) { take(value); }\r\n')
    main.write_bytes(original.encode())
    helper.write_text("fn destination() {}\n")
    next_, previous = b"\x0e", b"\x10"
    origin, first, last = "2:13", "3:16", "9:13"
    goto = b"2G012l"

    def reply(mode):
        ready = work / "reply-next"
        ready.write_text(mode)
        ready.replace(work / "reply")

    def requests():
        return events(work, "rust-request")

    reply("valid")
    with Pty(binary, work, main.name, columns=100, rows=20) as marrow:
        def at(position):
            marrow.status("NORMAL", position=position, dirty=True, buffer=main.name)

        def tinted():
            return {(y, x) for y in range(11) for x in range(marrow.screen.columns)
                    if marrow.screen.buffer[y][x].bg == "494d64"}

        def wait_request(count, mode):
            await_event(marrow, work, "rust-request", count + 1)
            request = requests()[count]
            assert request["mode"] == mode, request
            return request["id"]

        def wait_late(request):
            marrow.wait(lambda: any(entry["id"] == request for entry in events(work, "rust-late")),
                        f"late Rust occurrence reply {request}")

        def untinted(position=None, seconds=.22):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                marrow.read(.02)
                assert not tinted(), tinted()
                if position:
                    assert marrow.screen.display[-1].endswith(f" {position}"), marrow.screen.display

        status(marrow, main.name, "1:1")
        await_event(marrow, work, "rust-sync")
        gutter = marrow.screen.display[0].index("struct")
        expected = {(int(row) - 1, gutter + int(col) - 1 + i)
                    for row, col in (p.split(":") for p in (origin, first, last)) for i in range(5)}
        marrow.send(b"9G0f0clvalue\x1b[27u")
        at("9:17")
        marrow.send(goto)
        at(origin)
        untinted(origin)  # Waiting on the peer must not disable editing or sync.
        assert not requests(), "passive lookup during indexing"
        marrow.send(b"2" + next_)
        at(origin)
        untinted(origin)
        assert not requests(), "explicit lookup during indexing"
        (work / "index").touch()
        await_event(marrow, work, "rust-indexed")
        wait_request(0, "valid")
        at(last)
        assert requests()[0]["text"] == original.replace("    let _ = 0;", "    let _ = value;")
        assert requests()[0]["position"] == {"line": 1, "character": 12}
        assert tinted() == expected
        marrow.send(CTRL_O)
        at(origin)
        marrow.wait(lambda: tinted() == expected, "Rust idle tint includes unsaved use and excludes false positives")
        count = len(requests())
        assert count == 2  # one explicit request, then one idle after Ctrl-O
        assert len(events(work, "rust-sync")) == 2  # didOpen and the single dirty revision
        for keys, position in [(previous, last), (b"3" + next_, last), (next_, origin),
                               (b"2" + previous, first), (next_, last)]:
            marrow.send(keys)
            at(position)
            marrow.cursor_on("v")
            assert tinted() == expected
        assert len(requests()) == count

        # A project reload without editor input must invalidate even a settled
        # ring. On readiness, request a fresh preview for the unchanged caret.
        (work / "reindex").touch()
        await_event(marrow, work, "rust-reindexing")
        marrow.wait(lambda: not tinted(), "old Rust ring cleared during reindex")
        untinted(last)
        assert len(requests()) == count
        (work / "resume").touch()
        wait_request(count, "valid")
        marrow.wait(lambda: tinted() == expected, "new Rust ring after reindex")

        # A response from a superseded index must not move the caret. The
        # pending command can only move after a fresh request while ready.
        reply("restart")
        count = len(requests())
        marrow.send(goto + next_)
        at(origin)
        wait_request(count, "restart")
        await_event(marrow, work, "rust-old-reply")
        untinted(origin)
        reply("valid")
        (work / "ready-again").touch()
        wait_request(count + 1, "valid")
        at(first)
        assert tinted() == expected

        for keys, position in [(b"4G019l", "4:20"), (b"5G015l", "5:16"), (b"6G019l", "6:20")]:
            count = len(requests())
            marrow.send(keys + next_)
            at(position)
            wait_request(count, "valid")
            untinted(position)

        # Balanced local syntax error, with the original identifier ranges
        # still present: recovery cannot make a partial tree good enough.
        count = len(requests())
        marrow.send(b"10G0r)" + goto + next_)
        at(origin)
        wait_request(count, "valid")
        untinted(origin)
        marrow.send(b"u" + goto)
        marrow.wait(lambda: tinted() == expected, "undo restores valid Rust syntax")

        reply("hold")
        count = len(requests())
        marrow.send(goto + next_)
        held = wait_request(count, "hold")
        marrow.send(b":")
        wait_late(held)
        marrow.send(next_ + previous)
        untinted()
        assert len(requests()) == count + 1
        reply("empty")
        marrow.send(CTRL_C)
        at(origin)

        # Deliver the canceled request after the newer reply. Its stale next
        # movement cannot replace the later backward jump.
        reply("hold-newer")
        count = len(requests())
        marrow.send(goto + next_)
        held = wait_request(count, "hold-newer")
        reply("valid")
        marrow.send(previous)
        wait_late(held)
        at(last)
        assert requests()[count + 1]["mode"] == "valid"
        assert tinted() == expected

        reply("hold-newer")
        count = len(requests())
        marrow.send(goto)  # no explicit jump: let the idle preview be held
        held = wait_request(count, "hold-newer")
        reply("empty")
        marrow.send(b"gd")
        wait_late(held)
        await_event(marrow, work, "rust-definition")
        status(marrow, helper.name, "1:4")
        marrow.send(CTRL_T)
        at(origin)
        marrow.send(b"grr")
        await_event(marrow, work, "rust-grr")
        marrow.see("References")
        marrow.see("helper.rs")
        marrow.send(b"\r")
        status(marrow, helper.name, "1:4")
        marrow.send(CTRL_O)
        at(origin)
        assert events(work, "rust-grr")[0]["position"] == {"line": 1, "character": 12}
        finish(marrow)
    assert main.read_bytes() == original.encode()
    assert helper.read_text() == "fn destination() {}\n"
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
        marrow.send(b"A!" + ESC)
        status(marrow, "template.html", "1:9")
        marrow.see("isolated template check")
        finish(marrow)
    angular_docs = [item for item in events(work, "open") if item["tool"] == "ngserver"]
    assert [item["language"] for item in angular_docs] == ["html", "typescript", "typescript", "html"]
    servers = [item for item in events(work, "start") if item["tool"] == "ngserver"]
    assert len(servers) == 2
    for server in servers:
        stopped(server["pid"], "Angular")
    assert (work / "template.html").read_text() == "TEMPLATE\n"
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

    def active_pool(marrow, i):
        def seen():
            row, source, *_, status_line = marrow.screen.display
            left, _, position = status_line.rpartition(" ")
            left = left.rstrip()
            if i == 0:
                # The launch directory is pool0, but the buffer row still
                # distinguishes its main.rs from the other open main.rs files.
                at = row.find("pool0/main.rs +")
                return (left == " NORMAL main.rs [+]" and position == "1:14"
                        and source.rstrip() == "1 ROOT_NUMBER_0!"
                        and at >= 0 and marrow.screen.buffer[0][at].bg == "494d64")
            return (left.startswith(" NORMAL ") and left.endswith(f"/pool{i}/{files[i]}")
                    and position == "1:1" and source.rstrip() == f"1 ROOT_NUMBER_{i}")
        marrow.wait(seen, f"active pool{i}/{files[i]} with its document and caret")

    with Pty(binary, roots[0], files[0], columns=112, rows=24) as marrow:
        await_event(marrow, roots[0], "open")
        marrow.send(b"A!" + ESC)
        await_event(marrow, roots[0], "change")
        for i in (1, 2, 3, 0, 4):
            marrow.send(f":e {roots[i] / files[i]}\r".encode())
            active_pool(marrow, i)
            await_event(marrow, roots[i], "open")
        await_event(marrow, roots[1], "exit")  # root 0's recent use saves it from eviction
        marrow.send(f":e {roots[0] / files[0]}\r".encode())
        active_pool(marrow, 0)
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
        marrow.send(b"grS")
        marrow.see("Language server does not support workspace symbols")
        marrow.send(f":e {work / 'src/main.blood'}\r".encode())
        status(marrow, "main.blood", "1:1")
        marrow.send(b"05lgrS")
        marrow.see("Workspace Symbols:")
        marrow.send(ESC)
        status(marrow, "main.blood", "1:7")
        marrow.send(b"grS\r")
        marrow.see("workspace_first")
        assert all("unresolved" not in row for row in marrow.screen.display)
        marrow.send(CTRL_C)
        status(marrow, "main.blood", "1:7")
        marrow.send(b"grSworkspace\r")
        marrow.see("workspace_first")
        marrow.send(b"choice")
        marrow.see("workspace_choice")
        marrow.send(b"\r")
        status(marrow, "helper.blood", "3:7")
        marrow.send(CTRL_O)
        status(marrow, "main.blood", "1:7")
        assert [e["query"] for e in events(work, "workspace_symbols")] == ["", "workspace"]
        marrow.send(b"K")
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
    parser.add_argument("--occurrences-only", action="store_true", help="run just the same-symbol workflow")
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
            for run in (occurrences, rust_occurrences, python_occurrences):
                with harness.pty.isolated_case(root, run.__name__ + "-state"):
                    run(harness.Pty, binary, root)
            if args.occurrences_only:
                print("Blood same-symbol occurrences PTY passed")
                return
            for run in (python_lint, blood_navigation, blood_exclusion, navigation, inspection, ts_diagnostics, quickfix_pins,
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
