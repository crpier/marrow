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


def visible(marrow, text):
    return any(text in row for row in marrow.screen.display)


def hide(marrow, title="Rename review"):
    marrow.send(ESC)
    marrow.wait(lambda: not visible(marrow, title), f"{title} dismissed")


def rename(marrow, name, *, tail=b""):
    marrow.send(b"0fogrn")
    marrow.see("Rename: old")
    marrow.send(b"\x15" + name.encode() + b"\r" + tail)


def apply(marrow, *, tail=b""):
    marrow.see("Rename preview · 5 edits")
    marrow.see("− old")
    marrow.send(b"\r" + tail)
    marrow.see("Rename review · 3 buffers")


def reopen(marrow):
    marrow.send(b":renamereview\r")
    marrow.see("Rename review · 3 buffers")


def selected(marrow, text):
    marrow.wait(lambda: any(text in row and any(cell.bg == "494d64" for cell in marrow.screen.buffer[i].values())
                         for i, row in enumerate(marrow.screen.display)), f"selected {text!r}")


def finish(marrow, root):
    marrow.send(QUIT)
    marrow.finish()
    assert not wire.events(root, "unexpected")
    assert wire.events(root, "exit"), "stdio peer did not shut down cleanly"


def group_roundtrip(Pty, binary, root):
    paths = main, companion, unopened = fixture(root)
    with Pty(binary, root, main.name, columns=112, rows=20) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        marrow.send(b":vsplit " + companion.name.encode() + b"\r")
        marrow.status("NORMAL", dirty=False, buffer=companion.name)
        marrow.send(b"A prior" + ESC)
        marrow.status("NORMAL", dirty=True, buffer=companion.name)
        marrow.send(b"\x17h")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        # Enter and edits queued with the name must not apply or edit a buffer.
        rename(marrow, "long_name", tail=b"\r\rx")
        marrow.see("Rename preview · 5 edits")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        disk_bytes(paths, MAIN, PEER, DISK)
        # Kitty's repeated Enter cannot confirm a displayed review either.
        marrow.send(b"\x1b[13;1:2u")
        marrow.read(0.1)
        assert visible(marrow, "Rename preview · 5 edits")
        apply(marrow, tail=b"su")
        marrow.see("Earlier unsaved edits · b-peer.py")
        disk_bytes(paths, MAIN, PEER, DISK)
        marrow.send(b"s")
        marrow.see("Earlier edits; review and :w separately")
        disk_bytes(paths, MAIN, PEER, DISK)
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer=companion.name, position="1:20")
        marrow.see("long_name peer prior")
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False, buffer=companion.name)
        disk_bytes(paths, MAIN, b"long_name peer prior\r\n", DISK)
        reopen(marrow)
        marrow.send(b"s")
        marrow.see("Saved rename (2 written)")
        disk_bytes(paths, MAIN.replace(b"old", b"long_name"), b"long_name peer prior\r\n", b"long_name on disk\r\n")
        reopen(marrow)
        marrow.send(b"u")
        marrow.see("Undid rename in buffers; disk unchanged")
        marrow.status("NORMAL", dirty=True, buffer=companion.name)
        marrow.see("old peer prior")
        disk_bytes(paths, MAIN.replace(b"old", b"long_name"), b"long_name peer prior\r\n", b"long_name on disk\r\n")
        marrow.send(b":wa\r")
        marrow.status("NORMAL", dirty=False, buffer=companion.name)
        disk_bytes(paths, MAIN, b"old peer prior\r\n", DISK)
        finish(marrow, root)


def cancellation(Pty, binary, root):
    paths = main, _, _ = fixture(root)
    with Pty(binary, root, main.name, columns=100, rows=16) as marrow:
        marrow.send(b"0fogrn")
        marrow.see("Rename: old")
        hide(marrow, "Rename: old")
        assert not wire.events(root, "rename")
        rename(marrow, "held")
        wire.await_event(marrow, root, "rename")
        # The burst exceeds one frontend read; none may leak into Normal.
        marrow.send(b"\x03" + b"x" * 9000 + b"\r")
        marrow.see("Refactor canceled")
        wire.await_event(marrow, root, "cancel")
        rename(marrow, "second")
        marrow.see("Rename preview · 5 edits")
        before = len(marrow.output)
        marrow.resize(15, 3)
        marrow.wait(lambda: len(marrow.output) > before and visible(marrow, "old + old"),
                 "document redraw under an unfittable preview")
        marrow.send(b"\r")
        marrow.resize(100, 16)
        marrow.see("Rename preview · 5 edits")
        hide(marrow, "Rename preview")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        rename(marrow, "blurred")
        marrow.see("Rename preview · 5 edits")
        marrow.send(b"\x1b[O\r")
        marrow.see("Rename review · 3 buffers")
        disk_bytes(paths, MAIN, PEER, DISK)
        marrow.send(b"\x1b[Iu")
        marrow.see("Undid rename in buffers; disk unchanged")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        marrow.send(b":wa\r")
        marrow.see("Wrote 0 buffer(s)")
        disk_bytes(paths, MAIN, PEER, DISK)
        finish(marrow, root)


def refusal(Pty, binary, root, reason):
    if reason == "workspace":
        (root / "subdir").mkdir()
    paths = main, companion, unopened = fixture(root)
    with Pty(binary, root, main.name, columns=112, rows=18) as marrow:
        if reason == "live-disk":
            marrow.send(b":e " + companion.name.encode() + b"\r")
            marrow.status("NORMAL", dirty=False, buffer=companion.name)
            marrow.send(b"A prior" + ESC)
            marrow.status("NORMAL", dirty=True, buffer=companion.name)
            marrow.send(b":e " + main.name.encode() + b"\r")
            marrow.status("NORMAL", dirty=False, buffer=main.name)
        rename(marrow, "renamed")
        marrow.see("Rename preview · 5 edits")
        if reason in ("preview-disk", "live-disk", "workspace"):
            changed = b"outside change\r\n"
            if reason in ("preview-disk", "live-disk"):
                (unopened if reason == "preview-disk" else companion).write_bytes(changed)
                problem = "Disk changed; save refused"
            else:
                (unopened.parent / "pyproject.toml").touch()
                problem = "edit target belongs to another workspace"
            marrow.send(b"\r")
            marrow.see(problem)
            marrow.status("NORMAL", dirty=False, buffer=main.name)
            disk_bytes(paths, MAIN, changed if reason == "live-disk" else PEER,
                       changed if reason == "preview-disk" else DISK)
            if reason == "live-disk":
                marrow.send(b":e " + companion.name.encode() + b"\r")
                marrow.status("NORMAL", dirty=True, buffer=companion.name)
                marrow.see("old peer prior")
        else:
            apply(marrow)
            if reason == "group-disk":
                # Even a clean, individually saved member stays in preflight.
                hide(marrow)
                marrow.send(b":w\r")
                marrow.status("NORMAL", dirty=False, buffer=main.name)
                main.write_bytes(b"outside change\r\n")
                reopen(marrow)
                marrow.send(b"s")
                marrow.see("Disk changed; save refused")
                disk_bytes(paths, b"outside change\r\n", PEER, DISK)
                marrow.send(b"j")
                selected(marrow, "b-peer.py")
                marrow.send(b"u")
                marrow.see("Disk changed; save refused")
                hide(marrow)
                marrow.see("renamed + renamed")
            else:
                # j/k and a separate Enter visit the selected hidden buffer.
                marrow.send(b"j")
                selected(marrow, "b-peer.py")
                marrow.send(b"\r")
                marrow.status("NORMAL", dirty=True, buffer=companion.name)
                if reason == "edit":
                    # Even editing and then undoing back to the same head is stale.
                    marrow.send(b"xu")
                    marrow.see("renamed peer")
                    expected = "Changed since rename"
                elif reason == "reload":
                    marrow.send(b":e!\r")
                    marrow.status("NORMAL", dirty=False, buffer=companion.name)
                    expected = "Changed since rename"
                else:
                    marrow.send(b":bd!\r")
                    marrow.status("NORMAL", dirty=True, buffer=main.name)
                    expected = "Closed or reopened"
                reopen(marrow)
                # The refusal appears in feedback as well as the member row.
                marrow.send(b"s")
                marrow.wait(lambda: expected in marrow.screen.display[0], expected + " save refusal")
                marrow.send(b"k")
                selected(marrow, main.name)
                marrow.send(b"u")
                marrow.wait(lambda: expected in marrow.screen.display[0], expected + " undo refusal")
                disk_bytes(paths, MAIN, PEER, DISK)
                hide(marrow)
                marrow.send(b":e " + main.name.encode() + b"\r")
                marrow.status("NORMAL", dirty=True, buffer=main.name)
                marrow.see("renamed + renamed")
        finish(marrow, root)


def partial_save(Pty, binary, root):
    folder = root / "subdir"  # Sorted last, readable but unable to stage a replacement.
    folder.mkdir()
    paths = main, _, _ = fixture(root)
    with Pty(binary, root, main.name, columns=112, rows=18) as marrow:
        rename(marrow, "renamed")
        apply(marrow)
        folder.chmod(0o500)
        try:
            marrow.send(b"s")
            marrow.see("Rename stopped after 2 writes")
            disk_bytes(paths, MAIN.replace(b"old", b"renamed"), b"renamed peer\r\n", DISK)
        finally:
            folder.chmod(0o700)
        reopen(marrow)
        marrow.see("Unsaved rename · subdir/c-disk.py")
        marrow.send(b"s")
        marrow.see("Saved rename (1 written)")
        disk_bytes(paths, MAIN.replace(b"old", b"renamed"), b"renamed peer\r\n", b"renamed on disk\r\n")
        finish(marrow, root)


def unsafe_plans(Pty, binary, root):
    paths = main, _, unopened = fixture(root)
    (root / "nested").mkdir()
    (root / "nested" / "pyproject.toml").touch()
    (root / "nested" / "other.py").write_bytes(DISK)
    (root / "alias.py").symlink_to(unopened)
    with Pty(binary, root, main.name, columns=112, rows=16) as marrow:
        for name, message in [("outdated", "stale rename document version"), ("nested", "another workspace"),
                              ("alias", "unsupported edit target"), ("resource", "Unsupported refactor reply"),
                              ("boundary", "unsupported rename edit"), ("control", "unsupported rename edit")]:
            rename(marrow, name)
            marrow.see(message)
            marrow.status("NORMAL", dirty=False, buffer=main.name)
            assert not visible(marrow, "Rename preview")
        disk_bytes(paths, MAIN, PEER, DISK)
        assert not (root / "created.py").exists()
        assert b"\x1b]52;c;DANGEROUS" not in marrow.output
        finish(marrow, root)


def code_actions(Pty, binary, root):
    paths = main, _, _ = fixture(root)
    with Pty(binary, root, main.name, columns=102, rows=18) as marrow:
        marrow.see("Fixture issue")
        marrow.send(b"0fogra\r")
        marrow.see("Code actions · 2")
        marrow.see("2. Fix with text edits")
        for label in ("Command only", "Command plus edit", "Cross buffer", "Create a file", "DANGEROUS"):
            assert not visible(marrow, label)
        hide(marrow, "Code actions")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        marrow.send(b"gra")
        marrow.see("Code actions · 2")
        marrow.send(b"\x1b[B")
        selected(marrow, "2. Fix with text edits")
        marrow.send(b"\r")
        marrow.see("Applied code action; disk unchanged")
        marrow.see("old + action")
        disk_bytes(paths, MAIN, PEER, DISK)
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        disk_bytes(paths, "# 😀 fixed\r\nold + action\r\nnext\r\n".encode(), PEER, DISK)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=True, buffer=main.name)
        marrow.see("old + old")
        marrow.send(b":w\r")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        disk_bytes(paths, MAIN, PEER, DISK)
        finish(marrow, root)


def other_languages(Pty, binary, root, suffix):
    paths = main, _, _ = fixture(root, suffix)
    with Pty(binary, root, main.name, columns=100, rows=18) as marrow:
        rename(marrow, "other_name")
        apply(marrow)
        hide(marrow)
        marrow.send(b"u")
        marrow.status("NORMAL", dirty=False, buffer=main.name)
        marrow.see("old + old")
        marrow.send(b":wa\r")
        marrow.see("Wrote 2 buffer(s)")
        disk_bytes(paths, MAIN, b"other_name peer\r\n", b"other_name on disk\r\n")
        finish(marrow, root)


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
