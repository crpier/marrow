"""Hermetic stdio peer for lsp_tests.blood; adapted from scripts/fake-rust-analyzer.py."""

import json
from pathlib import Path
import sys
import threading
import time


ROOT = Path.cwd()
SOURCE = (ROOT / "src Ω#%.rs").as_uri()
TARGET = (ROOT / "lib 界?%.rs").as_uri()
OLD = "😀界 e\u0301 old\r\n𝄞"
NEW = '😀界 e\u0301 new("x\\y")\r\n'


def messages():
    while header := sys.stdin.buffer.readline():
        assert header.startswith(b"Content-Length: "), header
        assert sys.stdin.buffer.readline() == b"\r\n"
        body = sys.stdin.buffer.read(int(header.split(b":")[1]))
        value = json.loads(body)
        assert value["jsonrpc"] == "2.0"
        yield value


def send(*, fragmented=False, **fields):
    body = json.dumps({"jsonrpc": "2.0", **fields}, ensure_ascii=False).encode()
    header = f"content-length: {len(body)}\r\nContent-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n".encode()
    if fragmented:
        middle = next((i + 1 for i, b in enumerate(body) if b >= 128), len(body) // 2)
        parts = (header[:11], header[11:-1], header[-1:] + body[:middle], body[middle:])
    else:
        parts = (header + body,)
    for part in parts:
        sys.stdout.buffer.write(part)
        sys.stdout.buffer.flush()
        if fragmented:
            time.sleep(0.006)


def publish(version, label, emoji_units):
    params = {
        "uri": SOURCE,
        "diagnostics": [{
            "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": emoji_units}},
            "severity": 2, "source": "fixture", "message": label,
        }],
    }
    if version is not None:
        params["version"] = version
    send(method="textDocument/publishDiagnostics", params=params)


def fixture(mode):
    first_version = version = 0
    held = None
    open_text = None
    config_answered = False
    canceled = False
    shutdown = False
    enc = "utf-8" if mode == "utf8" else "utf-16"

    def report(version, label):
        publish(version, label, 4 if enc == "utf-8" else 2)

    target_start = {"line": 1, "character": 4 if enc == "utf-8" else 2}
    target_range = {"start": target_start, "end": {"line": 1, "character": target_start["character"] + 2}}
    location = {"uri": TARGET, "range": target_range}
    for msg in messages():
        method, params, req = msg.get("method"), msg.get("params"), msg.get("id")
        if method == "initialize":
            assert params["rootUri"] == ROOT.as_uri(), params
            assert params["workspaceFolders"] == [{"uri": ROOT.as_uri(), "name": ROOT.name}]
            assert params["capabilities"]["general"]["positionEncodings"] == ["utf-16", "utf-8", "utf-32"]
            assert params["clientInfo"]["name"] == "marrow" and params["processId"] > 0
            if mode == "bad-header":
                sys.stdout.buffer.write(b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}")
                sys.stdout.buffer.flush()
                return
            if mode == "truncated":
                sys.stdout.buffer.write(b"Content-Length: 900\r\n\r\n{}")
                sys.stdout.buffer.flush()
                return
            if mode == "invalid-json":
                sys.stdout.buffer.write(b'Content-Length: 7\r\n\r\n{} null')
                sys.stdout.buffer.flush()
                return
            caps = {"textDocumentSync": 1 if enc == "utf-8" else {"openClose": True, "change": 2},
                    "definitionProvider": True, "referencesProvider": {}, "hoverProvider": True}
            if enc == "utf-8":
                caps["positionEncoding"] = enc
            send(id=req, result={"capabilities": caps}, fragmented=True)
        elif method == "initialized":
            if mode == "backpressure":
                (ROOT / "not-reading").touch()
                time.sleep(8)
                return
            if mode != "stall-shutdown":
                send(id="配置", method="workspace/configuration", params={"items": [{}, {}]})
                send(id=0, method="workspace/applyEdit", params={"edit": {}})
                send(method="experimental/serverStatus", params={"quiescent": True})
        elif method is None and req == "配置":
            assert msg["result"] == [None, None]
            config_answered = True
        elif method is None and req == 0:
            assert msg["error"]["code"] == -32601
        elif method == "textDocument/didOpen":
            doc = params["textDocument"]
            assert doc["languageId"] == "rust" and doc["uri"] == SOURCE
            assert doc["version"] > version
            version = doc["version"]
            if first_version == 0:
                first_version = version
                assert doc["text"] == OLD
            else:
                assert open_text is None and doc["text"] == NEW
                report(first_version, "pre-close stale")
            open_text = doc["text"]
            report(version, "fresh 界")
        elif method == "textDocument/didChange":
            assert params["textDocument"]["uri"] == SOURCE
            new_version = params["textDocument"]["version"]
            assert new_version > version and open_text == OLD
            change, = params["contentChanges"]
            if enc == "utf-16":
                assert change["range"] == {"start": {"line": 0, "character": 0},
                                           "end": {"line": 1, "character": 2}}, change
            else:
                assert "range" not in change
            assert change["text"] == NEW
            open_text = NEW
            report(version, "stale")
            report(None, "unversioned")
            version = new_version
            report(version, "fresh 界")
        elif method == "textDocument/didClose":
            assert params["textDocument"]["uri"] == SOURCE and open_text is not None
            open_text = None
            report(version, "closed stale")
        elif method == "$/cancelRequest":
            assert params["id"] == held, params
            canceled = True
            send(id=held, result={"uri": f"{ROOT.as_uri()}/stale.rs", "range": target_range})
        elif method == "textDocument/definition":
            assert open_text in (OLD, NEW)
            assert params["textDocument"]["uri"] == SOURCE
            assert params["position"] == {"line": 0, "character": 12 if enc == "utf-8" else 7}, params
            if open_text == OLD or mode == "timeout":
                held = req
                (ROOT / "holding").touch()
            else:
                assert canceled
                send(id=req, fragmented=True, result=[
                    {"targetUri": TARGET, "targetRange": target_range, "targetSelectionRange": target_range},
                    location,
                    {"uri": "https://example.invalid/ignore.rs", "range": target_range},
                ])
        elif method == "textDocument/references":
            assert params["context"] == {"includeDeclaration": True}
            send(id=req, result=[location])
        elif method == "textDocument/hover":
            send(id=req, result={"contents": [{"language": "rust", "value": "fn 界()"}, "**help**"]})
        elif method == "shutdown":
            shutdown = True
            if mode != "stall-shutdown":
                assert open_text is None and canceled and config_answered
                send(id=req, result=None)
        elif method == "exit":
            assert shutdown and mode != "stall-shutdown"
            (ROOT / "orderly").touch()
            return
        else:
            raise AssertionError(msg)


def span(line, start, end):
    return {"start": {"line": line, "character": start}, "end": {"line": line, "character": end}}


FEATURE_TEXT = "😀 pre + arg\r\nold = pre\r\n"


def features(language):
    ext, language_id = {"rust": ("rs", "rust"), "python": ("py", "python"), "js": ("tsx", "typescriptreact")}[language]
    path = ROOT / f"feature Ω.{ext}"
    uri = path.as_uri()
    companion = (ROOT / f"peer.{ext}").as_uri()
    docs = {}
    held = None
    canceled = False
    symbols = 0
    completion_queries = 0
    resolves = 0
    shutdown = False
    origin_range = span(0, 3, 6)
    peer_range = span(0, 0, 3)
    import_text = {"rust": "use lib::prepare;\n", "python": "from lib import prepare\n", "js": "import { prepare } from './lib';\n"}[language]

    def edit(range_, new_text):
        return {"range": range_, "newText": new_text}

    def diagnostics(version, label):
        p = {"uri": uri, "diagnostics": [
            {"range": peer_range, "message": label, "severity": 2, "source": "fixture", "code": 42, "data": {"fix": "the code"}},
            {"range": span(0, 1, 2), "message": "half an emoji"},
        ]}
        if version is not None:
            p["version"] = version
        send(method="textDocument/publishDiagnostics", params=p)

    for msg in messages():
        method, params, req = msg.get("method"), msg.get("params"), msg.get("id")
        if method == "initialize":
            assert params["rootUri"] == ROOT.as_uri()
            caps = params["capabilities"]
            assert caps["textDocument"]["documentSymbol"]["hierarchicalDocumentSymbolSupport"]
            assert caps["textDocument"]["completion"]["completionItem"]["snippetSupport"]
            assert caps["textDocument"]["signatureHelp"]["signatureInformation"]["parameterInformation"]["labelOffsetSupport"]
            assert caps["workspace"]["workspaceEdit"]["documentChanges"] and not caps["workspace"].get("applyEdit")
            if language == "js":
                assert params["initializationOptions"]["tsserver"]["useSyntaxServer"] == "never"
            send(id=req, result={"capabilities": {
                "textDocumentSync": 1, "documentSymbolProvider": True,
                "completionProvider": {"resolveProvider": True, "triggerCharacters": ["."]},
                "signatureHelpProvider": {}, "documentHighlightProvider": True,
                "renameProvider": {"prepareProvider": True}, "codeActionProvider": {"codeActionKinds": ["quickfix"]},
            }})
        elif method == "initialized":
            pass
        elif method == "textDocument/didOpen":
            doc = params["textDocument"]
            assert doc["languageId"] == language_id
            assert doc["uri"] in (uri, companion) and doc["uri"] not in docs
            docs[doc["uri"]] = (doc["version"], doc["text"])
            if doc["uri"] == uri:
                diagnostics(None, "clean first open")
                if doc["text"] != FEATURE_TEXT:
                    diagnostics(doc["version"], "fresh after reopen")
        elif method == "textDocument/didChange":
            doc = params["textDocument"]
            old = docs[doc["uri"]][0]
            assert doc["version"] > old
            change, = params["contentChanges"]
            docs[doc["uri"]] = (doc["version"], change["text"])
            if doc["uri"] == uri:
                diagnostics(old, "stale version")
                diagnostics(None, "unversioned after edit")
                diagnostics(doc["version"], "fresh after edit")
        elif method == "textDocument/didClose":
            del docs[params["textDocument"]["uri"]]
        elif method == "textDocument/documentSymbol":
            assert params == {"textDocument": {"uri": uri}}
            symbols += 1
            if symbols == 1:
                body = {"start": {"line": 0, "character": 0}, "end": {"line": 2, "character": 0}}
                children = [{"name": "pre", "kind": 12, "range": span(1, 0, 9), "selectionRange": span(1, 6, 9)},
                            {"name": "broken", "kind": 12, "range": span(1, 0, 19), "selectionRange": span(1, 6, 9)}]
                send(id=req, result=[{"name": "Module", "kind": 2, "range": body, "selectionRange": origin_range, "children": children}])
            else:
                send(id=req, result=[{"name": "flat", "kind": 12, "containerName": "Module", "location": {"uri": uri, "range": origin_range}},
                                     {"name": "foreign", "kind": 12, "location": {"uri": companion, "range": peer_range}}])
        elif method == "textDocument/completion":
            assert params["textDocument"] == {"uri": uri} and params["position"] == {"line": 0, "character": 6}
            assert docs[uri][1] == FEATURE_TEXT
            completion_queries += 1
            if completion_queries == 1:
                assert params["context"] == {"triggerKind": 2, "triggerCharacter": "."}
                held = req
                (ROOT / "holding").touch()
                continue
            assert canceled and params["context"] == {"triggerKind": 1}
            tagged = {"detail": "./lib", "sortText": "\uffff16"} if language == "js" else {
                "labelDetails": {"detail": " (use lib::prepare)" if language == "rust" else " (import lib)"}}
            ready_import = {"label": "prepare", "kind": 3, **tagged,
                            "additionalTextEdits": [edit(span(0, 0, 0), import_text)]}
            deferred = {"label": "deferred", "kind": 3, **tagged, "textEdit": {
                "insert": origin_range, "replace": span(0, 3, 11), "newText": "deferred"}}
            items = [
                {"label": "preview", "kind": 3, "insertTextFormat": 2,
                 "textEditText": "preview(${2:second}, ${1:😀})$0", "documentation": {"kind": "markdown", "value": "**preview**"}},
                ready_import, deferred,
                {"label": "hidden edit", "additionalTextEdits": ready_import["additionalTextEdits"]},
                {"label": "overlap", **tagged, "additionalTextEdits": [edit(span(0, 2, 4), "NO")]},
                {"label": "surrogate", "textEdit": edit(span(0, 1, 6), "NO")},
                {"label": "variable", "insertText": "$TM_FILENAME", "insertTextFormat": 2},
                {"label": "command", "command": {"command": "do.not.run"}},
            ]
            send(id=req, fragmented=True, result={"isIncomplete": True, "items": items,
                "itemDefaults": {"editRange": origin_range, "data": {"cacheId": 77}}})
        elif method == "$/cancelRequest":
            assert params["id"] == held
            canceled = True
            if resolves == 3:
                send(id=held, result={"label": "deferred", "additionalTextEdits": [edit(span(0, 0, 0), import_text)]})
            else:
                send(id=held, result=[{"label": "old response"}])
        elif method == "completionItem/resolve":
            assert params["label"] == "deferred" and params["data"] == {"cacheId": 77}
            resolves += 1
            fields = {"detail": "Auto import from './lib'\nfunction deferred(): void",
                      "data": {"file": str(path), "entryNames": [{"name": "deferred"}]}} if language == "js" else {}
            if resolves == 1:
                send(id=req, result={"label": "deferred", **fields,
                     "textEdit": edit(span(0, 0, 6), "do not change primary"),
                     "additionalTextEdits": [edit(span(0, 0, 0), import_text)]})
            elif resolves == 2:
                send(id=req, result={"label": "deferred", **fields, "command": {"command": "do.not.run"},
                     "additionalTextEdits": [edit(span(0, 0, 0), import_text)]})
            else:
                assert resolves == 3
                held = req
                (ROOT / "resolve-held").touch()
        elif method == "textDocument/signatureHelp":
            assert params["position"] == {"line": 0, "character": 7} and canceled
            send(id=req, result={"activeSignature": 0, "activeParameter": 1, "signatures": [
                {"label": "😀fn(界, beta)", "documentation": "function help", "activeParameter": 0,
                 "parameters": [{"label": [5, 6], "documentation": "first"}, {"label": "beta"}]},
                {"label": "f(😀)", "activeParameter": None, "parameters": [{"label": [2, 4]}]},
            ]})
        elif method == "textDocument/documentHighlight":
            assert params["textDocument"] == {"uri": uri}
            send(id=req, result=[{"range": span(1, 6, 9), "kind": 3}, {"range": span(0, 1, 2), "kind": 2},
                                 {"range": origin_range, "kind": 2}, {"range": origin_range, "kind": 2}])
        elif method == "textDocument/rename":
            assert params["position"] == {"line": 0, "character": 3}
            name = params["newName"]
            change = {"textDocument": {"uri": uri, "version": docs[uri][0]}, "edits": [edit(origin_range, name)]}
            other = {"textDocument": {"uri": companion, "version": docs[companion][0]}, "edits": [edit(peer_range, name)]}
            match name:
                case "outside": other["textDocument"] = {"uri": (ROOT.parent / f"outside.{ext}").as_uri()}
                case "unopened": other["textDocument"] = {"uri": (ROOT / f"unopened.{ext}").as_uri()}
                case "alias": other["textDocument"] = {"uri": ROOT.as_uri() + f"/dir/../peer.{ext}"}
                case "duplicate": other["textDocument"] = change["textDocument"]
                case "version": other["textDocument"]["version"] -= 1
                case "overlap": change["edits"].append(edit(span(0, 3, 4), name))
                case "surrogate": change["edits"] = [edit(span(0, 1, 3), name)]
                case "past_eol": change["edits"] = [edit(span(0, 3, 91), name)]
                case "grapheme": other["edits"] = [edit(span(0, 5, 6), name)]
                case "control": other["edits"] = [edit(peer_range, "\x1b")]
                case "resource": other = {"kind": "rename", "oldUri": uri, "newUri": companion}
                case "annotation": change["edits"][0]["annotationId"] = "confirm"
            send(id=req, result={"documentChanges": [change, other]})
        elif method == "textDocument/codeAction":
            ctx = params["context"]
            assert params["range"] == span(0, 3, 3) and ctx["only"] == ["quickfix"] and ctx["triggerKind"] == 1
            diagnostic, = ctx["diagnostics"]
            assert diagnostic["code"] == 42 and diagnostic["data"] == {"fix": "the code"}
            fix = {"kind": "quickfix", "title": "Fix in memory", "isPreferred": True,
                   "edit": {"changes": {uri: [edit(origin_range, "fixed")]}}}
            command = {"command": "not.safe"}
            if language == "js":
                wrapper = {"command": "_typescript.applyCodeActionCommand", "arguments": [{"documentUri": uri,
                           "action": {"changes": [{"fileName": str(path)}], "commands": []}}]}
                fix["command"] = wrapper
                command = {**wrapper, "arguments": [{"documentUri": uri,
                           "action": {"changes": [{"fileName": str(path)}], "commands": [{"type": "install"}]}}]}
            send(id=req, result=[fix, {**fix, "command": command}, {**fix, "disabled": {"reason": "not safe"}},
                                 {**fix, "edit": {"changes": {companion: [edit(peer_range, "outside fix")]}}},
                                 {**fix, "edit": {"changes": {uri: [edit(span(0, 1, 2), "half emoji")]}}}])
        elif method == "shutdown":
            shutdown = True
            assert not docs
            send(id=req, result=None)
        elif method == "exit":
            assert shutdown
            (ROOT / "orderly").touch()
            return
        else:
            raise AssertionError(msg)


def occurrence_peer(root, opening, note):
    """References are scripted identities, not a grep result. Deliberately
    report a few bogus identifier roles alongside the selected real stops."""
    uri = (root / "main.jsx").as_uri()
    foreign = (root / "outside.jsx").as_uri()
    text = ""
    held = {}
    send(id=opening["id"], result={"capabilities": {
        "textDocumentSync": {"openClose": True, "change": 1},
        "referencesProvider": True, "definitionProvider": True,
    }})  # default UTF-16

    def ref(row, column, end, destination=uri):
        return {"uri": destination, "range": span(row, column, end)}

    def references():
        lines = text.splitlines()
        assert len(lines) == 7 and "\r\n" in text, text
        real = [ref(0, 6, 11), ref(2, 18, 23), ref(2, 26, 31)]
        if lines[4] == "const changed = found;":
            real.append(ref(4, 16, 21))
        real.append(ref(6, 22, 27))  # expression in JSX
        ambiguous = [ref(1, 15, 20), ref(5, 2, 7), ref(5, 20, 25)]  # shorthand, comment, string
        return [real[-1], ref(0, 6, 11, foreign), *reversed(real[:-1]), real[0], *ambiguous]

    for message in messages():
        params = message.get("params", {})
        method = message["method"]
        req = message.get("id")
        if method == "initialized":
            continue
        if method in {"textDocument/didOpen", "textDocument/didChange"}:
            if params["textDocument"]["uri"] != uri:
                assert params["textDocument"]["uri"] == (root / "typed.ts").as_uri()
                note(root, "occurrence-other-sync")
                continue
            text = (params["textDocument"]["text"] if method.endswith("Open")
                    else params["contentChanges"][0]["text"])
            note(root, "occurrence-sync", text=text)
        elif method == "textDocument/references":
            typed = (root / "typed.ts").as_uri()
            if params["textDocument"]["uri"] == typed:
                assert params["context"]["includeDeclaration"]
                send(id=req, result=[ref(0, 0, 5, typed), ref(0, 8, 13, typed)])
                continue
            assert params["textDocument"] == {"uri": uri}
            if not params["context"]["includeDeclaration"]:
                note(root, "grr", position=params["position"])
                send(id=req, result=[ref(2, 18, 23)])
                continue
            mode = (root / "reply").read_text()
            note(root, "occurrence-request", id=req, mode=mode, text=text, position=params["position"])
            result = references()
            if mode == "hold":
                held[req] = result
                continue
            if mode == "empty":
                result = []
            elif mode == "foreign":
                result = [{"uri": foreign, "range": r["range"]} for r in result]
            elif mode == "surrogate":
                result.append(ref(2, 14, 15))  # starts inside the emoji
            elif mode == "overlap":
                result.append(ref(0, 7, 11))
            elif mode == "unanchored":
                result = [r for r in result if r["range"]["start"]["line"] != 0]
            elif mode == "error":
                send(id=req, error={"code": -32603, "message": "PASSIVE_MUST_NOT_LEAK"})
                continue
            else:
                assert mode == "valid", mode
            send(id=req, result=result)
        elif method == "$/cancelRequest":
            request_id = params["id"]
            if request_id in held:
                send(id=request_id, result=held.pop(request_id))
                note(root, "occurrence-late", id=request_id)
        elif method == "textDocument/definition":
            note(root, "occurrence-definition", position=params["position"])
            send(id=req, result=[ref(4, 6, 13)])
        elif method == "textDocument/didClose":
            assert params["textDocument"]["uri"] in {uri, (root / "typed.ts").as_uri()}
        elif method == "shutdown":
            send(id=req, result=None)
        elif method == "exit":
            note(root, "exit")
            return
        else:
            raise AssertionError(message)


def python_occurrence_peer(root, opening, note):
    uri = (root / "main.py").as_uri()
    send(id=opening["id"], result={"capabilities": {
        "textDocumentSync": {"openClose": True, "change": 1}, "referencesProvider": True}})
    text = ""
    for msg in messages():
        method = msg["method"]
        params = msg.get("params", {})
        if method == "textDocument/didOpen":
            text = params["textDocument"]["text"]
        elif method == "textDocument/didChange":
            text = params["contentChanges"][0]["text"]
        elif method == "textDocument/references":
            assert params["textDocument"]["uri"] == uri and params["context"]["includeDeclaration"]
            stops = [(0, 6), (1, 11)]  # Deliberately include the string.
            if "return value" in text:
                stops.append((2, 11))
            send(id=msg["id"], result=[{"uri": uri, "range": span(row, col, col + 5)} for row, col in stops])
        elif method == "shutdown":
            send(id=msg["id"], result=None)
        elif method == "exit":
            note(root, "exit")
            return
        else:
            assert method in {"initialized", "$/cancelRequest", "textDocument/didClose"}, msg


def rust_occurrence_peer(root, opening, note):
    uri = (root / "main.rs").as_uri()
    helper = (root / "helper.rs").as_uri()
    text = ""
    held = {}
    late = []
    send(id=opening["id"], result={"capabilities": {
        "textDocumentSync": {"openClose": True, "change": 1},
        "referencesProvider": True, "definitionProvider": True,
    }})
    send(method="experimental/serverStatus", params={"quiescent": False})

    def finish_index():
        while not (root / "index").exists():
            time.sleep(.005)
        send(method="experimental/serverStatus", params={"quiescent": True})
        note(root, "rust-indexed")
        while not (root / "reindex").exists():
            time.sleep(.005)
        send(method="experimental/serverStatus", params={"quiescent": False})
        note(root, "rust-reindexing")
        while not (root / "resume").exists():
            time.sleep(.005)
        send(method="experimental/serverStatus", params={"quiescent": True})

    # The PTY must be able to type while rust-analyzer is still indexing.
    threading.Thread(target=finish_index, daemon=True).start()

    def ref(row, col, width=5, document=uri):
        return {"uri": document, "range": span(row, col, col + width)}

    def references():
        rows = text.splitlines()
        assert len(rows) == 11 and text.count("\r\n") == 11, text
        assert rows[1] == "fn demo<'a>(value: &'a i32) {"
        assert rows[2] == '    take("😀", value); // value'
        # Named binding only. The identical field and unrelated function are
        # not reported. The intentionally false positives test the syntax veto.
        real = [ref(1, 12), ref(2, 15)]
        if rows[8] == "    let _ = value;":
            real.append(ref(8, 12))
        return [*reversed(real), real[0], ref(0, 3, 11, helper),
                ref(2, 26), ref(3, 19), ref(4, 15), ref(5, 19), ref(6, 17), ref(7, 15)]

    def flush_late():
        for req, result in late:
            send(id=req, result=result)
            note(root, "rust-late", id=req)
        late.clear()

    for message in messages():
        params = message.get("params", {})
        method = message["method"]
        req = message.get("id")
        if method in {"textDocument/didOpen", "textDocument/didChange"}:
            doc = params["textDocument"]
            if doc["uri"] == uri:
                if method.endswith("Open"):
                    assert doc["languageId"] == "rust"
                text = doc["text"] if method.endswith("Open") else params["contentChanges"][0]["text"]
                note(root, "rust-sync", text=text)
            else:
                assert doc["uri"] == helper
        elif method == "textDocument/references":
            assert (root / "index").exists(), "references requested during Rust indexing"
            if params["textDocument"] == {"uri": helper}:
                assert params["context"] == {"includeDeclaration": True}
                send(id=req, result=[])
                continue
            assert params["textDocument"] == {"uri": uri}
            if params["context"] == {"includeDeclaration": False}:
                note(root, "rust-grr", position=params["position"])
                send(id=req, result=[ref(0, 3, 11, helper)])
            else:
                assert params["context"] == {"includeDeclaration": True}
                mode = (root / "reply").read_text()
                note(root, "rust-request", id=req, mode=mode, position=params["position"], text=text)
                if mode == "restart":
                    # The old response arrives after the index became stale.
                    send(method="experimental/serverStatus", params={"quiescent": False})
                    send(id=req, result=references())
                    note(root, "rust-old-reply")
                    while not (root / "ready-again").exists():
                        time.sleep(.005)
                    send(method="experimental/serverStatus", params={"quiescent": True})
                    continue
                assert mode in {"valid", "empty", "hold", "hold-newer"}, mode
                result = [] if mode == "empty" else references()
                if mode.startswith("hold"):
                    held[req] = (result, mode == "hold-newer")
                    continue
                send(id=req, result=result)
            flush_late()
        elif method == "$/cancelRequest":
            canceled = params["id"]
            if canceled in held:
                result, after_newer = held.pop(canceled)
                late.append((canceled, result))
                note(root, "rust-cancel", id=canceled)
                if not after_newer:
                    flush_late()
        elif method == "textDocument/definition":
            assert params["textDocument"] == {"uri": uri}
            note(root, "rust-definition", position=params["position"])
            send(id=req, result=[ref(0, 3, 11, helper)])
            flush_late()
        elif method == "shutdown":
            assert not held and not late
            send(id=req, result=None)
        elif method == "exit":
            note(root, "exit")
            return
        elif method not in {"initialized", "textDocument/didClose"}:
            raise AssertionError(message)


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode.startswith("features-"):
        features(mode.removeprefix("features-"))
    else:
        fixture(mode)
