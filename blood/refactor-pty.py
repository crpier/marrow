#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise refactoring through a controlling PTY and private stdio peers only."""

import argparse
import importlib.util
import os
from pathlib import Path
import shlex
import sys
import tempfile
from unittest.mock import patch


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wire = load("lsp-pty")
ESC = b"\x1b"
QUIT = b":qa!\r"
MAIN = "# 😀 old\r\nold + old\r\n".encode()
PEER = b"old peer\r\n"
DISK = b"old on disk\r\n"
MARKERS = {"py": ("pyproject.toml", "ty"), "rs": ("Cargo.toml", "rust-analyzer"),
           "ts": ("package.json", "typescript-language-server")}


def span(row, start, end):
    return {"start": {"line": row, "character": start}, "end": {"line": row, "character": end}}


def edit(row, start, end, text):
    return {"range": span(row, start, end), "newText": text}


def peer(program, argv):
    root = Path.cwd()
    if program == "cargo":
        wire.peer(program, argv)
        return
    suffix, = [suffix for suffix, (_, tool) in MARKERS.items() if program == tool]
    assert argv == {"py": ["server"], "rs": [], "ts": ["--stdio"]}[suffix], argv
    uri = (root / f"a-main.{suffix}").as_uri()
    companion = (root / f"b-peer.{suffix}").as_uri()
    disk = disk_target(root, suffix).as_uri()
    docs = {}
    held = {}

    def diagnostic_range():
        return span(0, 5, 8)

    while (request := wire.read_message()) is not None:
        method, p, req = request["method"], request.get("params"), request.get("id")
        if method == "initialize":
            assert p["rootUri"] == root.as_uri()
            wire.respond(request, {"capabilities": {
                "positionEncoding": "utf-16", "textDocumentSync": 1,
                "renameProvider": {"prepareProvider": True}, "codeActionProvider": True,
            }})
        elif method == "initialized":
            pass
        elif method in ("textDocument/didOpen", "textDocument/didChange"):
            doc = p["textDocument"]
            synced = doc["text"] if method.endswith("Open") else p["contentChanges"][0]["text"]
            docs[doc["uri"]] = (doc["version"], synced)
            wire.note(root, "synced", uri=doc["uri"], text=synced)
            if doc["uri"] == uri and "old" in synced.splitlines()[0]:
                wire.send_message(method="textDocument/publishDiagnostics", params={"uri": uri, "version": doc["version"],
                    "diagnostics": [{"range": diagnostic_range(), "severity": 2, "message": "Fixture issue", "code": 42}]})
        elif method == "textDocument/didClose":
            docs.pop(p["textDocument"]["uri"], None)
        elif method == "textDocument/rename":
            assert p["textDocument"]["uri"] == uri and p["position"] == {"line": 0, "character": 5}, p
            name = p["newName"]
            version, source = docs[uri]
            assert source.startswith(MAIN.decode())
            destinations = [
                {"textDocument": {"uri": uri, "version": version},
                 "edits": [edit(1, 6, 9, name), edit(0, 5, 8, name), edit(1, 0, 3, name)]},
                {"textDocument": {"uri": companion, "version": docs.get(companion, (None,))[0]},
                 "edits": [edit(0, 0, 3, name)]},
                {"textDocument": {"uri": disk}, "edits": [edit(0, 0, 3, name)]},
            ]
            if name == "outdated":
                destinations[0]["textDocument"]["version"] = version - 1
            elif name == "nested":
                destinations[-1]["textDocument"]["uri"] = (root / "nested" / f"other.{suffix}").as_uri()
            elif name == "alias":
                destinations[-1]["textDocument"]["uri"] = (root / f"alias.{suffix}").as_uri()
            elif name == "resource":
                destinations.append({"kind": "create", "uri": (root / f"created.{suffix}").as_uri()})
            elif name == "boundary":
                destinations[0]["edits"] = [edit(0, 3, 5, name)]  # inside the emoji's UTF-16 pair
            elif name == "control":
                destinations[-1]["edits"] = [edit(0, 0, 3, "\x1b]52;c;DANGEROUS\x07")]
            result = {"documentChanges": destinations}
            wire.note(root, "rename", name=name)
            if name == "held":
                held[req] = result
            else:
                wire.respond(request, result)
        elif method == "$/cancelRequest":
            canceled = p["id"]
            if canceled in held:
                wire.note(root, "cancel", id=canceled)
                wire.send_message(id=canceled, result=held.pop(canceled))
        elif method == "textDocument/codeAction":
            assert p["textDocument"]["uri"] == uri and p["range"] == span(0, 5, 5), p
            context = p["context"]
            assert context["only"] == ["quickfix"] and context["triggerKind"] == 1, p
            assert [d["code"] for d in context["diagnostics"]] == [42], p
            safe = {"changes": {uri: [edit(0, 5, 8, "fixed"), edit(1, 6, 9, "action\nnext")]}}
            wire.respond(request, [
                {"title": "Command only", "command": "never.execute"},
                {"title": "Command plus edit", "kind": "quickfix", "edit": safe, "command": {"command": "never.execute"}},
                {"title": "Cross buffer", "kind": "quickfix", "edit": {"changes": {companion: [edit(0, 0, 3, "bad")]}}},
                {"title": "Create a file", "kind": "quickfix", "edit": {"documentChanges": [{"kind": "create", "uri": disk}]}},
                {"title": "\u001b]52;c;DANGEROUS\u0007", "kind": "quickfix", "edit": safe},
                {"title": "Alternative edit", "kind": "quickfix", "edit": {"changes": {uri: [edit(0, 5, 8, "other")]}}},
                {"title": "Fix with text edits", "kind": "quickfix", "edit": safe},
            ])
            wire.note(root, "actions")
        elif method == "textDocument/diagnostic":
            wire.respond(request, {"kind": "full", "items": []})
        elif method == "shutdown":
            wire.respond(request, None)
        elif method == "exit":
            wire.note(root, "exit")
            return
        else:
            wire.note(root, "unexpected", method=method)
            raise AssertionError(request)


def disk_target(root, suffix):
    nested = root / "subdir"
    return (nested if nested.is_dir() else root) / f"c-disk.{suffix}"


def fixture(root, suffix="py"):
    marker, _ = MARKERS[suffix]
    (root / marker).write_text({"py": "[project]\nname = 'fixture'\n", "rs": "[workspace]\n", "ts": "{}\n"}[suffix])
    names = (root / f"a-main.{suffix}", root / f"b-peer.{suffix}", disk_target(root, suffix))
    for path, data in zip(names, (MAIN, PEER, DISK)):
        path.write_bytes(data)
    return names


def disk_bytes(paths, *expected):
    assert tuple(path.read_bytes() for path in paths) == expected


def visible(den, text):
    return any(text in row for row in den.screen.display)


def hide(den, title="Rename review"):
    den.send(ESC)
    den.wait(lambda: not visible(den, title), f"{title} dismissed")


def rename(den, name, *, tail=b""):
    den.send(b"0fogrn")
    den.see("Rename: old")
    den.send(b"\x15" + name.encode() + b"\r" + tail)


def apply(den, *, tail=b""):
    den.see("Rename preview · 5 edits")
    den.see("− old")
    den.send(b"\r" + tail)
    den.see("Rename review · 3 buffers")


def reopen(den):
    den.send(b":renamereview\r")
    den.see("Rename review · 3 buffers")


def selected(den, text):
    den.wait(lambda: any(text in row and any(cell.bg == "494d64" for cell in den.screen.buffer[i].values())
                         for i, row in enumerate(den.screen.display)), f"selected {text!r}")


def finish(den, root):
    den.send(QUIT)
    den.finish()
    assert not wire.events(root, "unexpected")
    assert wire.events(root, "exit"), "stdio peer did not shut down cleanly"


def group_roundtrip(Pty, binary, root):
    paths = main, companion, unopened = fixture(root)
    with Pty(binary, root, main.name, columns=112, rows=20) as den:
        den.status("NORMAL", dirty=False, buffer=main.name)
        den.send(b":vsplit " + companion.name.encode() + b"\r")
        den.status("NORMAL", dirty=False, buffer=companion.name)
        den.send(b"A prior" + ESC)
        den.status("NORMAL", dirty=True, buffer=companion.name)
        den.send(b"\x17h")
        den.status("NORMAL", dirty=False, buffer=main.name)
        # Enter and edits queued with the name must not apply or edit a buffer.
        rename(den, "long_name", tail=b"\r\rx")
        den.see("Rename preview · 5 edits")
        den.status("NORMAL", dirty=False, buffer=main.name)
        disk_bytes(paths, MAIN, PEER, DISK)
        # Kitty's repeated Enter cannot confirm a displayed review either.
        den.send(b"\x1b[13;1:2u")
        den.read(0.1)
        assert visible(den, "Rename preview · 5 edits")
        apply(den, tail=b"su")
        den.see("Earlier unsaved edits · b-peer.py")
        disk_bytes(paths, MAIN, PEER, DISK)
        den.send(b"s")
        den.see("Earlier edits; review and :w separately")
        disk_bytes(paths, MAIN, PEER, DISK)
        den.send(b"\r")
        den.status("NORMAL", dirty=True, buffer=companion.name, position="1:20")
        den.see("long_name peer prior")
        den.send(b":w\r")
        den.status("NORMAL", dirty=False, buffer=companion.name)
        disk_bytes(paths, MAIN, b"long_name peer prior\r\n", DISK)
        reopen(den)
        den.send(b"s")
        den.see("Saved rename (2 written)")
        disk_bytes(paths, MAIN.replace(b"old", b"long_name"), b"long_name peer prior\r\n", b"long_name on disk\r\n")
        reopen(den)
        den.send(b"u")
        den.see("Undid rename in buffers; disk unchanged")
        den.status("NORMAL", dirty=True, buffer=companion.name)
        den.see("old peer prior")
        disk_bytes(paths, MAIN.replace(b"old", b"long_name"), b"long_name peer prior\r\n", b"long_name on disk\r\n")
        den.send(b":wa\r")
        den.status("NORMAL", dirty=False, buffer=companion.name)
        disk_bytes(paths, MAIN, b"old peer prior\r\n", DISK)
        finish(den, root)


def cancellation(Pty, binary, root):
    paths = main, _, _ = fixture(root)
    with Pty(binary, root, main.name, columns=100, rows=16) as den:
        den.send(b"0fogrn")
        den.see("Rename: old")
        hide(den, "Rename: old")
        assert not wire.events(root, "rename")
        rename(den, "held")
        wire.await_event(den, root, "rename")
        # The burst exceeds one frontend read; none may leak into Normal.
        den.send(b"\x03" + b"x" * 9000 + b"\r")
        den.see("Refactor canceled")
        wire.await_event(den, root, "cancel")
        rename(den, "second")
        den.see("Rename preview · 5 edits")
        before = len(den.output)
        den.resize(15, 3)
        den.wait(lambda: len(den.output) > before and visible(den, "old + old"),
                 "document redraw under an unfittable preview")
        den.send(b"\r")
        den.resize(100, 16)
        den.see("Rename preview · 5 edits")
        hide(den, "Rename preview")
        den.status("NORMAL", dirty=False, buffer=main.name)
        rename(den, "blurred")
        den.see("Rename preview · 5 edits")
        den.send(b"\x1b[O\r")  # focus lost with an Enter queued
        den.wait(lambda: not visible(den, "Rename preview"), "review canceled on focus loss")
        den.send(b"\x1b[I")
        den.status("NORMAL", dirty=False, buffer=main.name)
        den.send(b":wa\r")
        den.see("Wrote 0 buffer(s)")
        disk_bytes(paths, MAIN, PEER, DISK)
        finish(den, root)


def refusal(Pty, binary, root, reason):
    if reason == "workspace":
        (root / "subdir").mkdir()
    paths = main, companion, unopened = fixture(root)
    with Pty(binary, root, main.name, columns=112, rows=18) as den:
        if reason == "live-disk":
            den.send(b":e " + companion.name.encode() + b"\r")
            den.status("NORMAL", dirty=False, buffer=companion.name)
            den.send(b"A prior" + ESC)
            den.status("NORMAL", dirty=True, buffer=companion.name)
            den.send(b":e " + main.name.encode() + b"\r")
            den.status("NORMAL", dirty=False, buffer=main.name)
        rename(den, "renamed")
        den.see("Rename preview · 5 edits")
        if reason in ("preview-disk", "live-disk", "workspace"):
            changed = b"outside change\r\n"
            if reason in ("preview-disk", "live-disk"):
                (unopened if reason == "preview-disk" else companion).write_bytes(changed)
                problem = "Disk changed; save refused"
            else:
                (unopened.parent / "pyproject.toml").touch()
                problem = "edit target belongs to another workspace"
            den.send(b"\r")
            den.see(problem)
            den.status("NORMAL", dirty=False, buffer=main.name)
            disk_bytes(paths, MAIN, changed if reason == "live-disk" else PEER,
                       changed if reason == "preview-disk" else DISK)
            if reason == "live-disk":
                den.send(b":e " + companion.name.encode() + b"\r")
                den.status("NORMAL", dirty=True, buffer=companion.name)
                den.see("old peer prior")
        else:
            apply(den)
            if reason == "group-disk":
                # Even a clean, individually saved member stays in preflight.
                hide(den)
                den.send(b":w\r")
                den.status("NORMAL", dirty=False, buffer=main.name)
                main.write_bytes(b"outside change\r\n")
                reopen(den)
                den.send(b"s")
                den.see("Disk changed; save refused")
                disk_bytes(paths, b"outside change\r\n", PEER, DISK)
                den.send(b"j")
                selected(den, "b-peer.py")
                den.send(b"u")
                den.see("Disk changed; save refused")
                hide(den)
                den.see("renamed + renamed")
            else:
                # j/k and a separate Enter visit the selected hidden buffer.
                den.send(b"j")
                selected(den, "b-peer.py")
                den.send(b"\r")
                den.status("NORMAL", dirty=True, buffer=companion.name)
                if reason == "edit":
                    # Even editing and then undoing back to the same head is stale.
                    den.send(b"xu")
                    den.see("renamed peer")
                    expected = "Changed since rename"
                elif reason == "reload":
                    den.send(b":e!\r")
                    den.status("NORMAL", dirty=False, buffer=companion.name)
                    expected = "Changed since rename"
                else:
                    den.send(b":bd!\r")
                    den.status("NORMAL", dirty=True, buffer=main.name)
                    expected = "Closed or reopened"
                reopen(den)
                # The refusal appears in feedback as well as the member row.
                den.send(b"s")
                den.wait(lambda: expected in den.screen.display[0], expected + " save refusal")
                den.send(b"k")
                selected(den, main.name)
                den.send(b"u")
                den.wait(lambda: expected in den.screen.display[0], expected + " undo refusal")
                disk_bytes(paths, MAIN, PEER, DISK)
                hide(den)
                den.send(b":e " + main.name.encode() + b"\r")
                den.status("NORMAL", dirty=True, buffer=main.name)
                den.see("renamed + renamed")
        finish(den, root)


def partial_save(Pty, binary, root):
    folder = root / "subdir"  # Sorted last, readable but unable to stage a replacement.
    folder.mkdir()
    paths = main, _, _ = fixture(root)
    with Pty(binary, root, main.name, columns=112, rows=18) as den:
        rename(den, "renamed")
        apply(den)
        folder.chmod(0o500)
        try:
            den.send(b"s")
            den.see("Rename stopped after 2 writes")
            disk_bytes(paths, MAIN.replace(b"old", b"renamed"), b"renamed peer\r\n", DISK)
        finally:
            folder.chmod(0o700)
        reopen(den)
        den.see("Unsaved rename · subdir/c-disk.py")
        den.send(b"s")
        den.see("Saved rename (1 written)")
        disk_bytes(paths, MAIN.replace(b"old", b"renamed"), b"renamed peer\r\n", b"renamed on disk\r\n")
        finish(den, root)


def unsafe_plans(Pty, binary, root):
    paths = main, _, unopened = fixture(root)
    (root / "nested").mkdir()
    (root / "nested" / "pyproject.toml").touch()
    (root / "nested" / "other.py").write_bytes(DISK)
    (root / "alias.py").symlink_to(unopened)
    with Pty(binary, root, main.name, columns=112, rows=16) as den:
        for name, message in [("outdated", "stale rename document version"), ("nested", "another workspace"),
                              ("alias", "unsupported edit target"), ("resource", "Unsupported refactor reply"),
                              ("boundary", "unsupported rename edit"), ("control", "unsupported rename edit")]:
            rename(den, name)
            den.see(message)
            den.status("NORMAL", dirty=False, buffer=main.name)
            assert not visible(den, "Rename preview")
        disk_bytes(paths, MAIN, PEER, DISK)
        assert not (root / "created.py").exists()
        assert b"\x1b]52;c;DANGEROUS" not in den.output
        finish(den, root)


def code_actions(Pty, binary, root):
    paths = main, _, _ = fixture(root)
    with Pty(binary, root, main.name, columns=102, rows=18) as den:
        den.see("Fixture issue")
        den.send(b"0fogra\r")
        den.see("Code actions · 2")
        den.see("2. Fix with text edits")
        for label in ("Command only", "Command plus edit", "Cross buffer", "Create a file", "DANGEROUS"):
            assert not visible(den, label)
        hide(den, "Code actions")
        den.status("NORMAL", dirty=False, buffer=main.name)
        den.send(b"gra")
        den.see("Code actions · 2")
        den.send(b"\x1b[B")
        selected(den, "2. Fix with text edits")
        den.send(b"\r")
        den.see("Applied code action; disk unchanged")
        den.see("old + action")
        disk_bytes(paths, MAIN, PEER, DISK)
        den.send(b":w\r")
        den.status("NORMAL", dirty=False, buffer=main.name)
        disk_bytes(paths, "# 😀 fixed\r\nold + action\r\nnext\r\n".encode(), PEER, DISK)
        den.send(b"u")
        den.status("NORMAL", dirty=True, buffer=main.name)
        den.see("old + old")
        den.send(b":w\r")
        den.status("NORMAL", dirty=False, buffer=main.name)
        disk_bytes(paths, MAIN, PEER, DISK)
        finish(den, root)


def other_languages(Pty, binary, root, suffix):
    paths = main, _, _ = fixture(root, suffix)
    with Pty(binary, root, main.name, columns=100, rows=18) as den:
        rename(den, "other_name")
        apply(den)
        hide(den)
        den.send(b"u")
        den.status("NORMAL", dirty=False, buffer=main.name)
        den.see("old + old")
        den.send(b":wa\r")
        den.see("Wrote 2 buffer(s)")
        disk_bytes(paths, MAIN, b"other_name peer\r\n", b"other_name on disk\r\n")
        finish(den, root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--case", action="append", default=[])
    args = parser.parse_args()
    binary = str(args.binary.resolve(strict=True))
    harness = load("windows-pty")
    cases = {test.__name__: (test, ()) for test in (group_roundtrip, cancellation, unsafe_plans, code_actions, partial_save)}
    cases.update({reason: (refusal, (reason,)) for reason in
                  ("preview-disk", "live-disk", "workspace", "group-disk", "edit", "reload", "close")})
    cases.update({suffix: (other_languages, (suffix,)) for suffix in ("rs", "ts")})
    if bad := set(args.case) - cases.keys():
        parser.error(f"unknown cases: {', '.join(sorted(bad))}")
    with tempfile.TemporaryDirectory(prefix="blood-refactor-") as temporary:
        root = Path(temporary).resolve()
        tools = root / "bin"
        tools.mkdir(mode=0o700)
        for program in ("cargo", *(tool for _, tool in MARKERS.values())):
            cmd = " ".join(map(shlex.quote, [sys.executable, "-I", "-B", "-u", str(Path(__file__).resolve()), "--peer", program]))
            script = tools / program
            script.write_text(f'#!/bin/sh\nexec {cmd} "$@"\n')
            script.chmod(0o700)
        env = {"PATH": str(tools), "LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CEILING_DIRECTORIES": str(root)}
        with patch.dict(os.environ, env, clear=True):
            for name in args.case or cases:
                if name == "partial_save" and os.geteuid() == 0:
                    print("refactor PTY: mid-save permission fault skipped as root", flush=True)
                    continue
                test, extra = cases[name]
                work = root / name
                work.mkdir(mode=0o700)
                with harness.pty.isolated_case(root, name + "-state"):
                    test(harness.Pty, binary, work, *extra)
                print(f"refactor PTY: {name} passed", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--peer":
        peer(sys.argv[2], sys.argv[3:])
    else:
        main()
