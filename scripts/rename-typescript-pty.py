#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Opt-in Linux smoke test. From the repo root, with the PTY deps already available:

    python3 -B scripts/rename-typescript-pty.py

Uses the existing .blood/marrow-release, /usr/bin/bwrap with namespaces,
and the installed /usr/bin/{node,tsc,typescript-language-server}. The fixture uses
/usr/lib/node_modules/typescript. No builds, installs, Git, or network; the
sandbox gets a fresh project, HOME and XDG directories for each case. Tests
renaming with both files open and with only the declaration's file open.
"""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import termios
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
BWRAP = "/usr/bin/bwrap"
TOOLS = ("node", "tsc", "typescript-language-server")
HOST_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
PREVIEW = "Rename preview · 3 edits"
REVIEW = "Rename review · 2 buffers"
ORIGINAL = (
    b'export function originalName() { return "originalName"; }\n',
    b'import { originalName } from "./source";\nexport const result = originalName();\n',
)
RENAMED = (
    b'export function renamedSymbol() { return "originalName"; }\n',
    b'import { renamedSymbol } from "./source";\nexport const result = renamedSymbol();\n',
)


def sandbox(root, binary):
    args = [
        "--unshare-all", "--unshare-user", "--die-with-parent", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib", "/lib64", "--symlink", "usr/bin", "/bin",
        "--tmpfs", "/tmp", "--dev", "/dev", "--proc", "/proc",
        "--bind", str(root), "/smoke", "--ro-bind", str(binary), "/marrow",
        "--chdir", "/smoke/project",
    ]
    # The env shebangs need node; Marrow needs the real server. Do not expose Git
    # or npm on PATH. The tool links point only into the read-only system mount.
    for tool in TOOLS:
        args += ["--symlink", f"/usr/bin/{tool}", f"/tools/{tool}"]
    env = {"PATH": "/tools", "LANG": "C.UTF-8", "TERM": "xterm-256color", "COLORTERM": "truecolor"}
    for key, name in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                      ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                      ("XDG_RUNTIME_DIR", "runtime"), ("TMPDIR", "tmp")):
        (root / name).mkdir(mode=0o700)
        env[key] = f"/smoke/{name}"
    for key, value in env.items():
        args += ["--setenv", key, value]
    return [*args, "--"]


def run_tool(root, args, tool, *options):
    result = subprocess.run([BWRAP, *args, f"/usr/bin/{tool}", *options], cwd=root,
                            env=HOST_ENV, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=15)
    if result.returncode:
        raise RuntimeError(f"{tool} {' '.join(options)} in bwrap exited {result.returncode}:\n"
                           f"{result.stdout}{result.stderr}")
    return result.stdout.strip()


def check_bytes(paths, expected):
    for path, want in zip(paths, expected):
        actual = path.read_bytes()
        assert actual == want, f"{path.name}: expected {want!r}, got {actual!r}"


def preview(marrow, new_name, source):
    marrow.send(b"0wwgrn")  # First symbol in `export function originalName`.
    marrow.see("Rename: originalName")
    marrow.send(b"\x15" + new_name.encode("ascii") + b"\r")
    marrow.see(PREVIEW)
    for location in ("source.ts:1", "use.ts:1", "use.ts:2"):
        marrow.see(f"{location}   − originalName   + {new_name}")
    marrow.status("NORMAL", dirty=False, buffer=source.name)


def smoke(Pty, root, args, paths, *, open_consumer):
    source, usage = paths
    first = usage if open_consumer else source
    # bwrap inherits the harness's controlling PTY. Do not use --new-session.
    with patch.dict(os.environ, HOST_ENV, clear=True), \
            Pty(BWRAP, root, *args, "/marrow", first.name, columns=112, rows=18) as marrow:
        marrow.status("NORMAL", dirty=False, buffer=first.name)
        assert not termios.tcgetattr(marrow.slave)[3] & termios.ICANON, "PTY did not enter raw mode"
        if open_consumer:
            marrow.send(b":e source.ts\r")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
        # In the source-only case, rename is the first tooling action. Never warm
        # the server with another lookup or open the consumer to get the edits.

        preview(marrow, "canceledName", source)
        check_bytes(paths, ORIGINAL)
        marrow.send(b"\x1b")
        marrow.see("Refactor canceled")
        marrow.wait(lambda: all(PREVIEW not in row for row in marrow.screen.display), "rename preview dismissed")
        marrow.send(b":wa\r")
        marrow.see("Wrote 0 buffer(s)")
        check_bytes(paths, ORIGINAL)
        if not open_consumer:
            marrow.send(b":buffers\r")
            marrow.see("Open Buffers")
            marrow.see("1/1")  # The preview did not leave the consumer loaded.
            marrow.send(b"\x03")
            marrow.wait(lambda: all("Open Buffers" not in row for row in marrow.screen.display), "buffer picker dismissed")
        print("Canceled the three-edit server preview without changing buffers or disk.", flush=True)

        preview(marrow, "renamedSymbol", source)
        check_bytes(paths, ORIGINAL)
        marrow.send(b"\r")
        marrow.see(REVIEW)
        marrow.see(f"Unsaved rename · {source.name}")
        marrow.see(f"Unsaved rename · {usage.name}")
        check_bytes(paths, ORIGINAL)
        marrow.send(b"s")
        marrow.see("Saved rename (2 written)")
        check_bytes(paths, RENAMED)
        run_tool(root, args, "tsc", "--project", "tsconfig.json")
        print("Applied the server rename in memory; explicit group save wrote two compiling files.", flush=True)

        marrow.send(b":renamereview\r")
        marrow.see(REVIEW)
        marrow.send(b"u")
        marrow.see("Undid rename in buffers; disk unchanged")
        check_bytes(paths, RENAMED)
        marrow.send(b":wa\r")
        marrow.see("Wrote 2 buffer(s)")
        check_bytes(paths, ORIGINAL)
        marrow.send(b":qa\r")
        marrow.finish()  # Includes cooked termios and terminal-mode reset checks.
        check_bytes(paths, ORIGINAL)
        print("Group undo plus :wa restored both original byte strings; terminal restored.")


def fixture(root):
    project = root / "project"
    project.mkdir(mode=0o700, parents=True)
    modules = project / "node_modules"
    modules.mkdir()
    (modules / "typescript").symlink_to("/usr/lib/node_modules/typescript")
    paths = (project / "source.ts", project / "use.ts")
    for path, content in zip(paths, ORIGINAL):
        path.write_bytes(content)
    (project / "tsconfig.json").write_text(
        '{"compilerOptions":{"strict":true,"noEmit":true,"types":[]},'
        '"typeAcquisition":{"enable":false},"files":["source.ts","use.ts"]}\n', encoding="utf-8"
    )
    return paths


def main():
    if sys.platform != "linux":
        raise SystemExit("This smoke test requires Linux and bubblewrap namespaces.")
    binary = (HERE.parent / ".blood/marrow-release").resolve(strict=True)
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("marrow_pty", HERE / "interactive-pty.py")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)

    temp_parent = os.environ.get("TMPDIR") or Path.home() / ".cache"
    with tempfile.TemporaryDirectory(prefix="marrow-rename-typescript-", dir=temp_parent) as temporary:
        for case, open_consumer in (("two-open", True), ("source-only", False)):
            root = Path(temporary).resolve() / case
            paths = fixture(root)
            args = sandbox(root, binary)
            if open_consumer:
                for tool in ("typescript-language-server", "tsc"):
                    print(f"/usr/bin/{tool}: {run_tool(root, args, tool, '--version')}", flush=True)
            print(f"TypeScript rename ({case}):", flush=True)
            run_tool(root, args, "tsc", "--project", "tsconfig.json")
            smoke(harness.Pty, root, args, paths, open_consumer=open_consumer)


if __name__ == "__main__":
    main()
