#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Opt-in Linux smoke with the installed Blood 0.0.22 server and a built Den:

    python3 -B scripts/blood-lsp-pty.py .blood/den-release

Requires the Python PTY dependencies already available, /usr/bin/bwrap with
namespaces, and ~/.blood/bin/blood with its packaged std-store. No builds,
installs, Git, or network. The sandbox only sees the binaries, their runtime,
and a fresh two-file package and private HOME/XDG directories under ~/.cache.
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
            "--bind", str(root), "/smoke", "--ro-bind", str(binary), "/den",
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


def absent(den, text):
    den.wait(lambda: all(text not in row for row in den.screen.display), f"{text!r} no longer visible")


def smoke(Pty, root, args):
    # bwrap inherits the harness's controlling PTY. Do not start a new session.
    with patch.dict(os.environ, HOST_ENV, clear=True), \
            Pty(BWRAP, root, *args, "/den", "usage.blood", columns=112, rows=20) as den:
        den.status("NORMAL", dirty=False, buffer="usage.blood")
        den.send(b":e helper.blood\r")
        den.status("NORMAL", dirty=False, buffer="helper.blood")
        den.send(b"3G:s/helper/live_helper/\r")
        den.see("pub fn live_helper() -> i64 { 1 }")
        den.send(b"ggO// shift the unsaved definition" + ESC)
        den.see("shift the unsaved definition")
        den.status("NORMAL", dirty=True, buffer="helper.blood")
        den.send(b":e usage.blood\r")
        den.status("NORMAL", dirty=False, buffer="usage.blood")
        den.send(b"2G:s/helper/live_helper/\r")
        den.see("smoke.live_helper()")
        den.send(b"/live_helper\r")
        den.cursor_on("l")  # The use site follows an emoji on the same line.
        den.send(b"K")
        den.see("pub fn live_helper() -> i64")
        den.see("Helper docs from the tiny package.")
        den.send(ESC)
        absent(den, "Helper docs from the tiny package.")
        den.send(b"gd")
        den.status("NORMAL", dirty=True, buffer="helper.blood", position="4:8")
        den.send(b"\x14")  # Ctrl-t returns to the unsaved call site.
        den.status("NORMAL", dirty=True, buffer="usage.blood")
        den.cursor_on("l")
        den.send(b"gd")
        den.status("NORMAL", dirty=True, buffer="helper.blood", position="4:8")
        den.send(b"grs")
        den.see("Document Symbols")
        den.see("live_helper")
        den.send(b"\r")
        den.status("NORMAL", dirty=True, buffer="helper.blood", position="4:8")
        print("Unsaved cross-file hover, definition, definition return and document outline passed.", flush=True)

        den.send(b"4G:s/{ 1 }/{ missing_value }/\r")
        den.see(DIAGNOSTIC)
        den.send(b"g;")
        den.see("Error (blood): " + DIAGNOSTIC)
        den.send(ESC)
        absent(den, "Error (blood):")
        den.send(b"u")
        absent(den, DIAGNOSTIC)
        den.send(b"g;")
        den.see("No diagnostics on this line")
        den.send(b":qa!\r")
        den.finish()
        print("Versioned unsaved diagnostics and empty clear passed; terminal state restored.", flush=True)


def standalone(Pty, root, args):
    # The package sibling has no package.blood ancestor, even though Den's cwd
    # is the synthetic package. LSP root discovery must follow the file.
    (root / "standalone.blood").write_bytes(SOURCE)
    with patch.dict(os.environ, HOST_ENV, clear=True), \
            Pty(BWRAP, root, *args, "/den", "/smoke/standalone.blood", columns=112, rows=20) as den:
        den.status("NORMAL", dirty=False, buffer="standalone.blood")
        den.send(b"gd")
        den.see("Blood language server requires package.blood")
        den.send(b":qa\r")
        den.finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("binary", type=Path, help="built Den executable, preferably the release build")
    binary = parser.parse_args().binary.resolve(strict=True)
    if sys.platform != "linux":
        raise SystemExit("This smoke test requires Linux and bubblewrap namespaces.")
    compiler = (Path.home() / ".blood/bin/blood").resolve(strict=True)
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)

    with tempfile.TemporaryDirectory(prefix="den-blood-lsp-smoke-", dir=Path.home() / ".cache") as temporary:
        root = Path(temporary).resolve()
        project = root / "project"
        project.mkdir(mode=0o700)
        files = {"package.blood": PACKAGE, "helper.blood": SOURCE, "usage.blood": USAGE}
        for name, body in files.items():
            (project / name).write_bytes(body)
        args = sandbox(root, binary, compiler)
        version = subprocess.run([BWRAP, *args, COMPILER, "--version"], cwd=root, env=HOST_ENV,
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=True)
        if version.stdout.split()[:2] != ["blood", "0.0.22"]:
            raise SystemExit(f"Expected Blood 0.0.22, found {version.stdout.strip()!r}")
        print(version.stdout.strip(), flush=True)
        smoke(harness.Pty, root, args)
        standalone(harness.Pty, root, args)
        for name, body in files.items():
            assert (project / name).read_bytes() == body, f"LSP smoke changed saved {name}"
        print("Package files are byte-identical to their saved baseline.")


if __name__ == "__main__":
    main()
