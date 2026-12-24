#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Measure release Marrow executables in a real PTY; see BENCHMARKS.md."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import errno
import fcntl
import hashlib
from importlib.metadata import version
import json
from math import ceil, isfinite
import os
from pathlib import Path
import platform
import re
import select
import signal
from statistics import median
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata

import pyte
from wcwidth import wcwidth


COLS, ROWS = 104, 24
FILE = "records.txt"
OPS, DEFAULT_BATCH_SIZE = 192, 24
CASES = {"plain-48k": (48 << 10, False), "plain-1m": (1 << 20, False),
         "unicode-48k": (48 << 10, True)}
GUTTER = re.compile(r" *[0-9]+ +")


@dataclass(frozen=True)
class Fixture:
    lines: tuple[str, ...]
    anchor: int  # zero-based
    keys: str

    @classmethod
    def generate(cls, minimum_bytes, use_unicode):
        places = ("nord dépôt e\u0301té 界 🙂", "sud quai a\u0308 été 東 ★", "est café Å 西 🙂") if use_unicode else (
            "north loading bay", "south packing floor", "east dispatch desk")
        states = ("awaiting review", "ready for routing", "held for inventory", "returned to sender")
        lines = []
        size = 0
        while size < minimum_bytes:
            i = len(lines)
            line = f"record {i + 1:05d} | {places[i % len(places)]} | {states[i % len(states)]}"
            lines.append(line)
            size += len(line.encode()) + 1
        keys = ("§λé猫ßøπ?" if use_unicode else "~!?@#$%&") * 4
        return cls(tuple(lines), len(lines) // 2, keys)

    def original(self):
        return ("\n".join(self.lines) + "\n").encode()

    def expected(self):
        # Independent byte oracle: direct prefix insertion, not a replay of commands.
        lines = list(self.lines)
        lines[self.anchor] = self.keys + lines[self.anchor]
        for row in range(self.anchor + 1, self.anchor + 1 + OPS):
            lines[row] = self.keys[0] + lines[row]
        return ("\n".join(lines) + "\n").encode()


def isolated_env(root):
    lang = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    env = {"LANG": lang, "TERM": "xterm-256color", "COLORTERM": "truecolor",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CEILING_DIRECTORIES": str(root), "GIT_DISCOVERY_ACROSS_FILESYSTEM": "0"}
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_CONFIG_DIRS", "XDG_STATE_HOME",
                "XDG_DATA_HOME", "XDG_DATA_DIRS", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "TMPDIR", "PATH"):
        location = root / key.lower()
        location.mkdir(mode=0o700)
        env[key] = str(location)
    return env


def controlling_terminal():
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def peak_rss_kib(pid):
    # wait4's ru_maxrss can include the high-water mark inherited across exec.
    # VmHWM describes the launched editor's mm, not the Python process.
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        pass
    return None


class Pty:
    def __init__(self, binary, work, env, timeout):
        self.screen = pyte.Screen(COLS, ROWS)
        self.stream = pyte.ByteStream(self.screen)
        self.tail = b""
        self.bytes_read = 0
        self.eof = False
        self.usage = None
        self.master, self.slave = os.openpty()
        try:
            os.set_blocking(self.master, False)
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
            self.started = time.perf_counter()
            self.deadline = self.started + timeout
            self.child = subprocess.Popen([binary, FILE], cwd=work, env=env,
                                          stdin=self.slave, stdout=self.slave, stderr=self.slave,
                                          preexec_fn=controlling_terminal)
        except BaseException:
            os.close(self.master)
            os.close(self.slave)
            raise

    def __enter__(self):
        return self

    def reap(self):
        if self.child.returncode is None:
            pid, status, usage = os.wait4(self.child.pid, os.WNOHANG)
            if pid:
                self.child.returncode = os.waitstatus_to_exitcode(status)
                self.usage = usage
        return self.child.returncode is not None

    def __exit__(self, *_):
        try:
            if not self.reap():
                try:
                    os.killpg(self.child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.child.wait(timeout=2)
        finally:
            os.close(self.master)
            if self.slave is not None:
                os.close(self.slave)

    def remaining(self):
        return max(0, self.deadline - time.perf_counter())

    def row(self, y):
        cells = self.screen.buffer[y]
        return "".join(cells[x].data for x in range(COLS)).rstrip()

    def document_row(self, y, text):
        row = self.row(y)
        gutter = GUTTER.match(row)
        if gutter and row[gutter.end():] == unicodedata.normalize("NFC", text):
            return gutter.end()
        return None

    def status(self, mode, dirty):
        row = self.row(ROWS - 1)
        return row.lstrip().startswith(mode + " ") and FILE in row and ("[+]" in row) == dirty

    def frame(self, text, mode, dirty, col=None):
        cursor = self.screen.cursor
        if cursor.hidden or cursor.y >= ROWS - 1 or not self.status(mode, dirty):
            return False
        gutter = self.document_row(cursor.y, text)
        return gutter is not None and (col is None or cursor.x == gutter + col)

    def read(self, timeout):
        if not select.select([self.master], [], [], timeout)[0]:
            return None
        try:
            chunk = os.read(self.master, 65536)
        except OSError as error:
            if error.errno != errno.EIO:  # Linux reports a revoked PTY as EIO.
                raise
            chunk = b""
        stamp = time.perf_counter()
        if chunk:
            self.bytes_read += len(chunk)
            self.tail = (self.tail + chunk)[-768:]
            self.stream.feed(chunk)
        else:
            self.eof = True
        return stamp

    def fail(self, description):
        cursor = self.screen.cursor
        raise RuntimeError(f"{description}; cursor={(cursor.x, cursor.y)}, "
                           f"row={self.row(cursor.y)!r}, status={self.row(ROWS - 1)!r}, "
                           f"PTY tail={self.tail!r}")

    def observe(self, predicate, description):
        # Check only after reading new PTY output; time the receipt of the
        # matching chunk, not Python's subsequent emulation or assertions.
        while self.remaining() and not self.eof:
            stamp = self.read(self.remaining())
            if stamp is not None and not self.eof and (2026 << 5) not in self.screen.mode and predicate():
                return stamp
        self.fail(f"did not observe {description}")

    def send(self, keys):
        started = time.perf_counter()
        while keys and self.remaining():
            if not select.select([], [self.master], [], self.remaining())[1]:
                break
            try:
                keys = keys[os.write(self.master, keys):]
            except BlockingIOError:
                continue
        if keys:
            self.fail("timed out writing keys")
        return started

    def step(self, keys, predicate, description):
        if predicate():
            self.fail(f"stale checkpoint before input: {description}")
        started = self.send(keys)
        return started, self.observe(predicate, description)

    def finish(self):
        started = self.send(b":q\r")
        ended = None
        while self.remaining() and not self.eof:
            ended = self.read(self.remaining())
        if not self.eof:
            self.fail("quit did not close the PTY")
        while self.remaining() and not self.reap():
            time.sleep(min(0.001, self.remaining()))
        if self.child.returncode != 0 or (1049 << 5) in self.screen.mode:
            self.fail(f"quit did not restore the alternate screen and exit cleanly (exit={self.child.returncode})")
        return (ended - started) * 1000


def verify_bytes(path, expected):
    actual = path.read_bytes()
    if actual != expected:
        at = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), min(len(actual), len(expected)))
        raise RuntimeError(f"saved bytes differ at offset {at} (sizes {len(actual)} vs {len(expected)}): "
                           f"actual {actual[at:at+32]!r}, expected {expected[at:at+32]!r}")


def run_trial(binary, fixture, timeout, batch_size):
    with tempfile.TemporaryDirectory(prefix="marrow-bench-", dir="/tmp") as directory:
        root = Path(directory)
        env = isolated_env(root)
        work = root / "work"
        work.mkdir()
        path = work / FILE
        path.write_bytes(fixture.original())
        expected = fixture.expected()
        lines, anchor, keys = fixture.lines, fixture.anchor, fixture.keys
        rss = {}
        with Pty(binary, work, env, timeout) as marrow:
            def first_frame():
                return ((1049 << 5) in marrow.screen.mode and marrow.screen.cursor.y == 0
                        and marrow.frame(lines[0], "NORMAL", False, 0) and marrow.document_row(1, lines[1]) is not None
                        and not termios.tcgetattr(marrow.slave)[3] & termios.ICANON)

            startup = marrow.observe(first_frame, "initial file and Normal caret in raw alternate screen")
            rss["startup"] = peak_rss_kib(marrow.child.pid)
            os.close(marrow.slave)  # See real PTY hangup on quit, with no polling interval.
            marrow.slave = None
            marrow.step(f"{anchor + 1}Gi".encode(), lambda: marrow.frame(lines[anchor], "INSERT", False, 0),
                     "Insert at the middle of the file")
            latency = []
            col = 0
            for i, key in enumerate(keys, 1):
                col += wcwidth(key)
                line = keys[:i] + lines[anchor]
                start, end = marrow.step(key.encode(), lambda: marrow.frame(line, "INSERT", True, col),
                                      f"visible Insert key {i}")
                latency.append((end - start) * 1000)
            rss["after_latency"] = peak_rss_kib(marrow.child.pid)

            marrow.step(b"\x1b", lambda: marrow.frame(line, "NORMAL", True), "leave Insert")
            marrow.step(b"0yll", lambda: marrow.frame(line, "NORMAL", True, wcwidth(keys[0])),
                     "yank first grapheme and move right")
            batch_times = []
            before_edit_output = marrow.bytes_read
            for completed in range(batch_size, OPS + 1, batch_size):
                line = keys[0] + lines[anchor + completed]
                start, end = marrow.step(b"j0P" * batch_size, lambda: marrow.frame(line, "NORMAL", True, 0),
                                      f"visible edit on row {anchor + completed + 1}")
                if completed == batch_size:
                    edit_start = start
                batch_times.append((end - start) * 1000)
            edit_s = end - edit_start
            edit_output = marrow.bytes_read - before_edit_output
            rss["after_throughput"] = peak_rss_kib(marrow.child.pid)

            start, end = marrow.step(b":w\r", lambda: marrow.frame(line, "NORMAL", False), "saved document frame")
            save_ms = (end - start) * 1000
            rss["after_save"] = peak_rss_kib(marrow.child.pid)
            verify_bytes(path, expected)
            quit_ms = marrow.finish()

        verify_bytes(path, expected)
        usage = marrow.usage
        return {"startup_ms": (startup - marrow.started) * 1000, "key_latency_ms": latency,
                "edit_elapsed_ms": edit_s * 1000, "batch_ms": batch_times, "edit_ops_per_s": OPS / edit_s,
                "edit_pty_output_bytes": edit_output,
                "save_ms": save_ms, "quit_ms": quit_ms, "cpu_user_ms": usage.ru_utime * 1000,
                "cpu_system_ms": usage.ru_stime * 1000, "cpu_total_ms": (usage.ru_utime + usage.ru_stime) * 1000,
                "peak_rss_kib": max((value for value in rss.values() if value is not None), default=None),
                "vmhwm_samples_kib": rss, "saved_bytes_verified": len(expected)}


def summarize(trials):
    keys = sorted(value for trial in trials for value in trial["key_latency_ms"])
    summary = {"key_latency_median_ms": median(keys), "key_latency_p95_ms": keys[ceil(len(keys) * .95) - 1],
               "key_latency_count": len(keys)}
    for metric in ("startup_ms", "edit_ops_per_s", "edit_pty_output_bytes", "save_ms", "quit_ms", "cpu_total_ms",
                   "peak_rss_kib"):
        values = [trial[metric] for trial in trials if trial[metric] is not None]
        summary[metric] = median(values) if len(values) == len(trials) else None
    return summary


def fingerprint(path):
    return {"path": str(path), "size_bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def environment():
    cpu = platform.processor() or platform.machine()
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        cpu = next((line.split(":", 1)[1].strip() for line in cpuinfo.read_text().splitlines()
                    if line.startswith("model name")), cpu)
    return {"utc": datetime.now(timezone.utc).isoformat(), "os": platform.platform(), "cpu": cpu,
            "cpu_count": os.cpu_count(), "cpu_affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
            "initial_load_average": os.getloadavg(), "python": platform.python_version(),
            "pyte": version("pyte"), "wcwidth": version("wcwidth"),
            "clock_resolution_s": time.get_clock_info("perf_counter").resolution,
            "pty": {"columns": COLS, "rows": ROWS, "TERM": "xterm-256color", "COLORTERM": "truecolor"}}


def binary_path(value):
    path = Path(value).resolve()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise argparse.ArgumentTypeError(f"not an executable file: {path}")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blood-binary", type=binary_path, required=True)
    parser.add_argument("--rust-binary", type=binary_path, help="omit for a Blood-only run")
    parser.add_argument("--repeats", type=int, default=5, help="measured repeats per case and binary (default: 5)")
    parser.add_argument("--case", action="append", choices=CASES, help="select cases (repeatable; default: all)")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE,
                        help=f"edits per checked frame; use 1 to pace every edit (default: {DEFAULT_BATCH_SIZE})")
    parser.add_argument("--timeout", type=float, default=30, help="seconds allowed per process (default: 30)")
    parser.add_argument("--output", type=Path, help="write raw measurements and summary as JSON")
    args = parser.parse_args()
    if args.repeats < 1 or not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--repeats and --timeout must be positive (timeout must also be finite)")
    if args.batch_size < 1 or OPS % args.batch_size:
        parser.error(f"--batch-size must be a positive divisor of {OPS}")
    binaries = {"rust": args.rust_binary, "blood": args.blood_binary} if args.rust_binary else {"blood": args.blood_binary}
    report = {"schema_version": 1, "environment": environment(), "repeats": args.repeats, "timeout_s": args.timeout,
              "warmups_per_case_per_binary": 1, "binaries": {name: fingerprint(path) for name, path in binaries.items()},
              "cases": {}}
    print(f"{'case':<13} {'editor':<7} {'startup ms':>10} {'key p50 ms':>10} {'key p95 ms':>10} "
          f"{'edit ops/s':>10} {'save ms':>9} {'quit ms':>9} {'CPU ms':>9} {'RSS KiB':>9}", flush=True)
    for case in dict.fromkeys(args.case or CASES):
        fixture = Fixture.generate(*CASES[case])
        initial = fixture.original()
        result = {"initial_bytes": len(initial), "initial_sha256": hashlib.sha256(initial).hexdigest(),
                  "lines": len(fixture.lines), "edit_anchor_line": fixture.anchor + 1,
                  "typed_keys": fixture.keys, "batch_size": args.batch_size, "edit_operations": OPS,
                  "runs": [], "summary": {}}
        for round_number in range(args.repeats + 1):
            order = list(binaries)
            if round_number % 2:
                order.reverse()
            for name in order:
                try:
                    measurements = run_trial(binaries[name], fixture, args.timeout, args.batch_size)
                except (RuntimeError, OSError) as exc:
                    parser.exit(1, f"{case}/{name} round {round_number}: {exc}\n")
                result["runs"].append({"editor": name, "round": round_number, "warmup": round_number == 0, **measurements})
        for name in binaries:
            s = summarize([run for run in result["runs"] if run["editor"] == name and not run["warmup"]])
            result["summary"][name] = s
            rss = f'{s["peak_rss_kib"]:.0f}' if s["peak_rss_kib"] is not None else "n/a"
            print(f'{case:<13} {name:<7} {s["startup_ms"]:10.3f} {s["key_latency_median_ms"]:10.3f} '
                  f'{s["key_latency_p95_ms"]:10.3f} {s["edit_ops_per_s"]:10.1f} {s["save_ms"]:9.3f} '
                  f'{s["quit_ms"]:9.3f} {s["cpu_total_ms"]:9.3f} {rss:>9}', flush=True)
        report["cases"][case] = result
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
