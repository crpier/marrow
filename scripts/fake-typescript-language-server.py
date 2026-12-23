"""Scripted LSP peer for mixed JS/TS projects; needs neither Node nor TypeScript."""
import json
from pathlib import Path
import sys


def send(**message):
    body = json.dumps({"jsonrpc": "2.0", **message}).encode()
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    sys.stdout.buffer.flush()


assert sys.argv[1:] == ["--stdio"], sys.argv
root = Path.cwd()
assert (root / "package-lock.json").is_file()
app = (root / "src/app.tsx").as_uri()
model = (root / "src/model.ts").as_uri()
ids = {app: "typescriptreact", model: "typescript",
       (root / "src/view.jsx").as_uri(): "javascriptreact",
       (root / "src/util.js").as_uri(): "javascript"}
latest = None
util_version = None
util = (root / "src/util.js").as_uri()
problem = {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 4}}
while header := sys.stdin.buffer.readline():
    assert header.startswith(b"Content-Length: ") and sys.stdin.buffer.readline() == b"\r\n"
    message = json.loads(sys.stdin.buffer.read(int(header.split(b":")[1])))
    method, params, request = message.get("method"), message.get("params"), message.get("id")
    if method == "initialize":
        assert params["rootUri"] == root.as_uri()
        assert params["initializationOptions"] == {"hostInfo": "den"}
        send(id=request, result={"capabilities": {
            "definitionProvider": True, "textDocumentSync": 1, "codeActionProvider": True,
            "executeCommandProvider": {"commands": ["typescript.tsserverRequest"]},
        }})
    elif method == "initialized":
        with (root / "ts-started").open("a") as log:
            log.write("started\n")
    elif method in ("textDocument/didOpen", "textDocument/didChange"):
        doc = params["textDocument"]
        assert doc["uri"] in ids, doc["uri"]  # Must not sync the nested Deno buffer.
        opened = method == "textDocument/didOpen"
        if opened:
            assert doc["languageId"] == ids[doc["uri"]]
            (root / f"opened-{doc['languageId']}").touch()
        if doc["uri"] == util:
            text = doc["text"] if opened else params["contentChanges"][0]["text"]
            if "REOPENED" in text:
                assert util_version is not None and doc["version"] > util_version
                (root / "js-reopened").touch()
            util_version = doc["version"]
            if text.startswith("oops"):
                # No version: this could have been computed before the last edit.
                send(method="textDocument/publishDiagnostics", params={"uri": util, "diagnostics": [
                    {"range": problem, "message": "STALE_PUSH", "severity": 1, "code": 9999}]})
        if doc["uri"] == app:
            latest = doc["text"] if opened else params["contentChanges"][0]["text"]
    elif method == "workspace/executeCommand":
        assert params["command"] == "typescript.tsserverRequest"
        command, args = params["arguments"]
        assert command in ("syntacticDiagnosticsSync", "semanticDiagnosticsSync", "suggestionDiagnosticsSync")
        assert args["file"] in ids and args["includeLinePosition"] is True
        issues = []
        if command == "semanticDiagnosticsSync" and args["file"] == util and text.startswith("oops"):
            issues.append({"message": "FRESH_CHECK", "category": "error", "code": 2304,
                           "startLocation": {"line": 1, "offset": 1}, "endLocation": {"line": 1, "offset": 5}})
        send(id=request, result={"command": command, "success": True, "body": issues})
    elif method == "textDocument/codeAction":
        assert params["textDocument"]["uri"] == util
        assert [d["code"] for d in params["context"]["diagnostics"]] == [2304]
        send(id=request, result=[{"title": "Repair typo", "kind": "quickfix", "edit": {
            "changes": {util: [{"range": problem, "newText": "/*FIXED*/"}]}}}])
    elif method == "textDocument/definition":
        assert params["textDocument"]["uri"] == app and latest.startswith("// unsaved"), latest
        p = {"line": 0, "character": 13}
        send(id=request, result={"uri": model, "range": {"start": p, "end": p}})
    elif method == "textDocument/didClose":
        pass
    elif method == "shutdown":
        send(id=request, result=None)
    elif method == "exit":
        (root / "ts-stopped").touch()
        break
    else:
        raise AssertionError(message)
