#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Opt-in Linux smoke with the installed Blood 0.0.23 server and a built Marrow:

    python3 -B scripts/blood-lsp-pty.py .blood/marrow-release

Requires the Python PTY dependencies already available, /usr/bin/bwrap with
namespaces, and Blood with its packaged std-store (override with BLOOD). No builds,
installs, Git, or network. The sandbox only sees the binaries, their runtime,
fresh package and workspace fixtures, and private HOME/XDG directories under ~/.cache.
"""

import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


BWRAP = "/usr/bin/bwrap"
COMPILER = "/blood-release/blood"
HOST_ENV = {"PATH": "/usr/bin", "LANG": "C.UTF-8"}
PACKAGE = b'Package { name: "smoke" }\n'
SOURCE = b"namespace smoke;\n/// Helper docs from the tiny package.\npub fn helper() -> i64 { 1 }\n"
USAGE = 'namespace smoke;\npub fn caller() -> i64 { let note = "🚀"; smoke.helper() }\n'.encode()
DIAGNOSTIC = "rejected unbound_name: missing_value"
ESC = b"\x1b"


def sandbox(root, binary, compiler):
    args = ["--unshare-all", "--unshare-user", "--die-with-parent", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--tmpfs", "/tmp", "--dev", "/dev", "--proc", "/proc",
            "--bind", str(root), "/smoke", "--ro-bind", str(binary), "/marrow",
            "--ro-bind", str(compiler), COMPILER,
            "--ro-bind", str(compiler.parent / "std-store"), "/blood-release/std-store",
            "--chdir", "/smoke/project"]
    for name in ("/lib", "/lib64"):
        if Path(name).is_symlink():
            args += ["--symlink", os.readlink(name), name]
        elif Path(name).is_dir():
            args += ["--ro-bind", name, name]
    env = {"PATH": "/no-tools", "LANG": "C.UTF-8", "TERM": "xterm-256color", "COLORTERM": "truecolor",
           "BLOOD": COMPILER}
    for key, name in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_CONFIG_DIRS", "config"),
                      ("XDG_STATE_HOME", "state"), ("XDG_DATA_HOME", "data"), ("XDG_DATA_DIRS", "data"),
                      ("XDG_CACHE_HOME", "cache"), ("XDG_RUNTIME_DIR", "runtime"), ("TMPDIR", "tmp")):
        (root / name).mkdir(mode=0o700, exist_ok=True)
        env[key] = f"/smoke/{name}"
    for key, value in env.items():
        args += ["--setenv", key, value]
    return [*args, "--"]


def absent(marrow, text):
    marrow.wait(lambda: all(text not in row for row in marrow.screen.display), f"{text!r} no longer visible")


def smoke(Pty, root, args):
    # bwrap inherits the harness's controlling PTY. Do not start a new session.
    with patch.dict(os.environ, HOST_ENV, clear=True), \
            Pty(BWRAP, root, *args, "/marrow", "usage.blood", columns=112, rows=20) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="usage.blood")
        marrow.send(b":e helper.blood\r")
        marrow.status("NORMAL", dirty=False, buffer="helper.blood")
        marrow.send(b"3G:s/helper/live_helper/\r")
        marrow.see("pub fn live_helper() -> i64 { 1 }")
        marrow.send(b"ggO// shift the unsaved definition" + ESC)
        marrow.see("shift the unsaved definition")
        marrow.status("NORMAL", dirty=True, buffer="helper.blood")
        marrow.send(b":e usage.blood\r")
        marrow.status("NORMAL", dirty=False, buffer="usage.blood")
        marrow.send(b"2G:s/helper/live_helper/\r")
        marrow.see("smoke.live_helper()")
        marrow.send(b"/live_helper\r")
        marrow.cursor_on("l")  # The use site follows an emoji on the same line.
        marrow.send(b"K")
        marrow.see("pub fn live_helper() -> i64")
        marrow.see("Helper docs from the tiny package.")
        marrow.send(ESC)
        absent(marrow, "Helper docs from the tiny package.")
        marrow.send(b"gd")
        marrow.status("NORMAL", dirty=True, buffer="helper.blood", position="4:8")
        marrow.send(b"\x14")  # Ctrl-t returns to the unsaved call site.
        marrow.status("NORMAL", dirty=True, buffer="usage.blood")
        marrow.cursor_on("l")
        marrow.send(b"gd")
        marrow.status("NORMAL", dirty=True, buffer="helper.blood", position="4:8")
        marrow.send(b"grs")
        marrow.see("Document Symbols")
        marrow.see("live_helper")
        marrow.send(b"\r")
        marrow.status("NORMAL", dirty=True, buffer="helper.blood", position="4:8")
        print("Unsaved cross-file hover, definition, definition return and document outline passed.", flush=True)

        marrow.send(b"4G:s/{ 1 }/{ missing_value }/\r")
        marrow.see(DIAGNOSTIC)
        marrow.send(b"g;")
        marrow.see("Error (blood): " + DIAGNOSTIC)
        marrow.send(ESC)
        absent(marrow, "Error (blood):")
        marrow.send(b"u")
        absent(marrow, DIAGNOSTIC)
        marrow.send(b"g;")
        marrow.see("No diagnostics on this line")
        marrow.send(b":qa!\r")
        marrow.finish()
        print("Versioned unsaved diagnostics and empty clear passed; terminal state restored.", flush=True)


def workspace(Pty, root, args):
    # Start outside both members. Only the enclosing workspace declares both.
    project = root / "workspace"
    files = {
        "workspace.blood": b'Workspace { members: ["app", "shared"] }\n',
        "app/package.blood": b'Package { name: "app", deps: [Dep { name: "shared" }] }\n',
        "app/usage.blood": b'namespace app;\npub fn caller() -> i64 { shared.helper() }\n',
        "shared/extra.blood": b"namespace shared;\npub fn extra_target() -> i64 { 2 }\n",
        "shared/package.blood": b'Package { name: "shared" }\n',
        "shared/helper.blood": b'namespace shared;\n/// Shared helper.\npub fn helper() -> i64 { 1 }\n',
    }
    for name, body in files.items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_bytes(body)
    with patch.dict(os.environ, HOST_ENV, clear=True), \
            Pty(BWRAP, root, *args, "/marrow", "/smoke/workspace/app/usage.blood", columns=112, rows=20) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="usage.blood")
        marrow.send(b"/helper\r")
        marrow.status("NORMAL", dirty=False, buffer="usage.blood", position="2:33")
        marrow.send(b"gd")
        marrow.status("NORMAL", dirty=False, buffer="helper.blood", position="3:8")
        marrow.see("namespace shared;")
        marrow.send(b"\x14")  # Ctrl-t
        marrow.status("NORMAL", dirty=False, buffer="usage.blood", position="2:33")

        # A declaration not referenced by the caller, in an unopened member file.
        marrow.send(b"grs")
        marrow.see("Document Symbols")
        assert not any("extra_target" in row for row in marrow.screen.display)
        marrow.send(b"\x03")
        absent(marrow, "Document Symbols")
        marrow.send(b"grSextra\r")
        marrow.see("Workspace Symbols")
        marrow.see("extra_target")
        marrow.send(b"target\r")
        marrow.status("NORMAL", dirty=False, buffer="extra.blood", position="2:8")
        marrow.see("namespace shared;")
        marrow.send(b"\x0f")  # Ctrl-O uses ordinary jump history.
        marrow.status("NORMAL", dirty=False, buffer="usage.blood", position="2:33")
        marrow.send(b":qa\r")
        marrow.finish()
    for name, body in files.items():
        assert (project / name).read_bytes() == body, f"LSP smoke changed saved {name}"
    print("Cross-package definition, workspace symbol and returns passed; workspace files unchanged.", flush=True)


def standalone(Pty, root, args):
    # A Git marker alone is not a Blood manifest, even when cwd is a package.
    (root / "repo/.git").mkdir(parents=True)
    (root / "repo/standalone.blood").write_bytes(SOURCE)
    with patch.dict(os.environ, HOST_ENV, clear=True), \
            Pty(BWRAP, root, *args, "/marrow", "/smoke/repo/standalone.blood", columns=112, rows=20) as marrow:
        marrow.status("NORMAL", dirty=False, buffer="standalone.blood")
        marrow.send(b"gd")
        marrow.see("Blood language server requires package.blood or workspace.blood")
        marrow.send(b":qa\r")
        marrow.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("binary", type=Path, help="built Marrow executable, preferably the release build")
    binary = parser.parse_args().binary.resolve(strict=True)
    if sys.platform != "linux":
        raise SystemExit("This smoke test requires Linux and bubblewrap namespaces.")
    pinned = Path.home() / ".blood/toolchains/v0.0.23/blood"
    compiler = Path(os.environ.get("BLOOD") or (pinned if pinned.is_file() else Path.home() / ".blood/bin/blood")).resolve(strict=True)
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)

    with tempfile.TemporaryDirectory(prefix="marrow-blood-lsp-smoke-", dir=Path.home() / ".cache") as temporary:
        root = Path(temporary).resolve()
        project = root / "project"
        project.mkdir(mode=0o700)
        files = {"package.blood": PACKAGE, "helper.blood": SOURCE, "usage.blood": USAGE}
        for name, body in files.items():
            (project / name).write_bytes(body)
        args = sandbox(root, binary, compiler)
        version = subprocess.run([BWRAP, *args, COMPILER, "--version"], cwd=root, env=HOST_ENV,
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=True)
        if version.stdout.split()[:2] != ["blood", "0.0.23"]:
            raise SystemExit(f"Expected Blood 0.0.23, found {version.stdout.strip()!r}")
        print(version.stdout.strip(), flush=True)
        smoke(harness.Pty, root, args)
        workspace(harness.Pty, root, args)
        standalone(harness.Pty, root, args)
        for name, body in files.items():
            assert (project / name).read_bytes() == body, f"LSP smoke changed saved {name}"
        print("Package files are byte-identical to their saved baseline.")


if __name__ == "__main__":
    main()
