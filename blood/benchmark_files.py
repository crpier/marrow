#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Open, replace one character, save, and verify reopened undo in release Den.

Use trusted, already-built release executables. For example, from the repo root:
  uv run --no-project --no-config --no-python-downloads blood/benchmark_files.py \
    --blood-binary blood/.blood/den-io-release --rust-binary target/release/den \
    --repeats 5 --output /path/to/large-files.json
Omit --rust-binary for Blood alone, or use --baseline-blood-binary instead.
Wall timings end at receipt of the matching PTY output, not on-screen pixels.
One timed key per session measures latency, not sustained edit throughput.
"""

import argparse
from dataclasses import dataclass
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
from statistics import median
import tempfile
import termios

import benchmark as bench


MIB = 1 << 20
CASES = {"plain-8m": 8 * MIB, "plain-64m": 64 * MIB, "plain-64m-plus": 64 * MIB + 8193}
DEFAULT_CASES = ("plain-8m", "plain-64m")
REPLACEMENT = b"X"
METRICS = ("startup_ms", "key_latency_ms", "save_ms", "quit_ms", "cpu_total_ms", "peak_rss_kib")
HISTORY_NOTE = (
    "Fresh private state and no existing undo sidecar. Timings and resource metrics cover only the initial "
    "edit/save/quit, including any history persistence work. Every trial then reopens the same file and state "
    "in a new process and checks undo, :w, clean exit, and exact file bytes. A missing recognized sidecar, "
    "verified undo no-op, or visible history-write warning is a persistence gap, not comparable timing."
)
HISTORY_WRITE_WARNING = "Undo history not written"


def record(row):
    return f"arrival report {row:04d} | north dock | manifest verified for dispatch\n".encode("ascii")


# Small repeating block of individually identifiable, nonwrapping LF records.
BLOCK = b"".join(record(row) for row in range(1024))


@dataclass(frozen=True)
class Fixture:
    size_bytes: int

    def blocks(self, saved=False):
        """Produce exact byte counts with bounded memory and a final LF."""
        for offset in range(0, self.size_bytes, len(BLOCK)):
            count = min(self.size_bytes - offset, len(BLOCK))
            chunk = BLOCK if count == len(BLOCK) else BLOCK[:count]
            if offset + count == self.size_bytes and not chunk.endswith(b"\n"):
                chunk = chunk[:-1] + b"\n"
            if saved and offset == 0:
                chunk = REPLACEMENT + chunk[1:]
            yield chunk

    def write(self, path):
        with path.open("xb") as output:
            for block in self.blocks():
                output.write(block)

    def verify_saved(self, path, *, edited=True):
        offset = 0
        with path.open("rb") as source:
            for expected in self.blocks(saved=edited):
                actual = source.read(len(expected))
                if actual != expected:
                    mismatch = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b), len(actual))
                    raise RuntimeError(f"saved bytes differ at offset {offset + mismatch}")
                offset += len(expected)
            if source.read(1):
                raise RuntimeError(f"unexpected trailing bytes at offset {offset}")
        return offset


def digest(blocks):
    sha = hashlib.sha256()
    for block in blocks:
        sha.update(block)
    return sha.hexdigest()


def fingerprint(path):
    with path.open("rb") as source:
        return {"path": str(path), "size_bytes": os.fstat(source.fileno()).st_size,
                "sha256": digest(iter(lambda: source.read(MIB), b""))}


def undo_sidecars(root):
    state = root / "den"
    return {pattern: sorted(p.stat().st_size for p in state.glob(pattern) if p.is_file())
            for pattern in ("undo/*.json", "undo-blood-v1/*.bin")}


FIRST_ROW = record(0).decode("ascii").rstrip("\n")
SECOND_ROW = record(1).decode("ascii").rstrip("\n")
EDITED_ROW = REPLACEMENT.decode("ascii") + FIRST_ROW[1:]


def first_frame(den, text, dirty, col=None):
    return den.screen.cursor.y == 0 and den.frame(text, "NORMAL", dirty, col)


def ready(den, text, col=None):
    return ((1049 << 5) in den.screen.mode and first_frame(den, text, False, col)
            and den.document_row(1, SECOND_ROW) is not None
            and not termios.tcgetattr(den.slave)[3] & termios.ICANON)


def close_slave(den):
    os.close(den.slave)  # This lets the master see hangup on quit.
    den.slave = None


def clean_frame(den, prefix):
    # Save feedback may cover the remainder of row one. Require the clean
    # file status and visible document text through the same caret cell.
    cursor = den.screen.cursor
    return (cursor.y == 0 and not cursor.hidden and cursor.x == len(prefix) - 1
            and den.status("NORMAL", False) and den.row(0).startswith(prefix))


def has_feedback(den, *messages, rows=bench.ROWS):
    return any(any(message in row for message in messages) for row in map(den.row, range(rows)))


def measure(den):
    startup = den.observe(lambda: ready(den, FIRST_ROW, 0), "initial file and Normal caret in raw alternate screen")
    rss = {"startup": bench.peak_rss_kib(den.child.pid)}
    close_slave(den)
    col = den.document_row(0, FIRST_ROW)
    den.step(b"r", lambda: first_frame(den, FIRST_ROW, False, 0)
             and "· replace" in den.row(bench.ROWS - 1), "waiting for the replacement key")
    start, end = den.step(REPLACEMENT, lambda: first_frame(den, EDITED_ROW, True, 0),
                          "first character visibly replaced")
    key_ms = (end - start) * 1000
    rss["after_edit"] = bench.peak_rss_kib(den.child.pid)

    edited_prefix = den.row(0)[:col + 1]
    start, end = den.step(b":w\r", lambda: clean_frame(den, edited_prefix), "clean file frame after :w")
    rss["after_save"] = bench.peak_rss_kib(den.child.pid)
    warning = has_feedback(den, HISTORY_WRITE_WARNING)
    quit_ms = den.finish()
    usage = den.usage
    return {"startup_ms": (startup - den.started) * 1000, "key_latency_ms": key_ms,
            "save_ms": (end - start) * 1000, "quit_ms": quit_ms,
            "cpu_user_ms": usage.ru_utime * 1000, "cpu_system_ms": usage.ru_stime * 1000,
            "cpu_total_ms": (usage.ru_utime + usage.ru_stime) * 1000,
            "peak_rss_kib": rss["after_save"],  # VmHWM is cumulative within this process.
            "vmhwm_samples_kib": rss, "history_warning_visible_at_save": warning}


def command_frame(den, text):
    caret = den.screen.cursor
    # Check the draft at the actual prompt caret, not in command suggestions.
    return (not caret.hidden and den.row(bench.ROWS - 1).lstrip().startswith("COMMAND ")
            and den.row(caret.y)[:caret.x].endswith(text))


def check_reopened_undo(den, path, fixture):
    startup = den.observe(lambda: ready(den, EDITED_ROW), "reopened saved file in raw alternate screen")
    close_slave(den)
    # The first session exits on row one. Respect a remembered column at
    # startup but use a distinct pre-undo caret to test Undo's actual landing.
    if not first_frame(den, EDITED_ROW, False, 1):
        den.step(b"0l", lambda: first_frame(den, EDITED_ROW, False, 1), "saved edit with caret on second character")

    def restored():
        return first_frame(den, FIRST_ROW, True, 0)

    def no_op():
        return first_frame(den, EDITED_ROW, False, 1)

    # A history miss can produce no output. Open and dismiss a prompt after
    # u to require a fresh frame without moving (or masking) the document caret.
    den.step(b"u:", lambda: command_frame(den, ":"), "command prompt after u")
    den.step(b"\x03", lambda: restored() or no_op(), "post-undo document and caret (restored or confirmed no-op)")
    did_restore = restored()
    prefix = den.row(0)[:den.screen.cursor.x + 1]
    fixture.verify_saved(path)  # Undo must not implicitly write the file.

    den.step(b":w", lambda: command_frame(den, ":w"), "reopened write prompt")
    def write_completed():
        # Clean status alone can't distinguish an already-clean buffer from
        # completed I/O. Look for save feedback, not words in the status path.
        return clean_frame(den, prefix) and has_feedback(den, "Wrote ", "Written", HISTORY_WRITE_WARNING,
                                                         rows=bench.ROWS - 1)

    den.step(b"\r", write_completed, "clean document caret and write feedback after reopened :w")
    warning = has_feedback(den, HISTORY_WRITE_WARNING)
    den.finish()
    try:
        verified = fixture.verify_saved(path, edited=not did_restore)
    except RuntimeError as exc:
        raise RuntimeError(f"after reopened save and quit: {exc}") from exc
    return {"outcome": "restored" if did_restore else "no-op", "reopen_startup_ms": (startup - den.started) * 1000,
            "after_undo_save_bytes_verified": verified, "history_warning_visible_at_save": warning}


def run_trial(binary, fixture, timeout, temp_dir):
    with tempfile.TemporaryDirectory(prefix="den-file-trial-", dir=temp_dir) as directory:
        root = Path(directory)
        env = bench.isolated_env(root)
        work = root / "work"
        work.mkdir()
        path = work / bench.FILE
        fixture.write(path)
        with bench.Pty(binary, work, env, timeout) as den:
            result = measure(den)
        result["saved_bytes_verified"] = fixture.verify_saved(path)
        result["undo_sidecar_sizes_bytes"] = undo_sidecars(Path(env["XDG_STATE_HOME"]))
        with bench.Pty(binary, work, env, timeout) as den:
            result["reopened_undo"] = check_reopened_undo(den, path, fixture)
        return result


def summarize(trials):
    summary = {}
    for metric in METRICS:
        values = [trial[metric] for trial in trials]
        summary[metric] = None if None in values else median(values)
    summary["runs_with_undo_sidecar"] = sum(any(trial["undo_sidecar_sizes_bytes"].values()) for trial in trials)
    summary["runs_with_visible_history_warning"] = sum(trial["history_warning_visible_at_save"] for trial in trials)
    return summary


def report_case(case, options, binaries):
    fixture = Fixture(CASES[case])
    result = {"file": bench.FILE, "size_bytes": fixture.size_bytes,
              "initial_sha256": digest(fixture.blocks()), "saved_sha256": digest(fixture.blocks(saved=True)),
              "runs": [], "summary": {}}
    for round_number in range(options.repeats + 1):
        order = list(binaries)
        if round_number % 2:
            order.reverse()
        for name in order:
            try:
                measurement = run_trial(binaries[name], fixture, options.timeout, options.temp_dir)
            except (RuntimeError, OSError) as exc:
                raise RuntimeError(f"{case}/{name} round {round_number}: {exc}") from exc
            result["runs"].append({"editor": name, "round": round_number, "warmup": round_number == 0, **measurement})
    gap = False
    outcomes = []
    for name in binaries:
        runs = [r for r in result["runs"] if r["editor"] == name]
        trials = [r for r in runs if not r["warmup"]]
        summary = summarize(trials)
        restored = sum(r["reopened_undo"]["outcome"] == "restored" for r in runs)
        missing = sum(not any(r["undo_sidecar_sizes_bytes"].values()) for r in runs)
        warnings = sum(r["history_warning_visible_at_save"] or r["reopened_undo"]["history_warning_visible_at_save"]
                       for r in runs)
        no_ops = len(runs) - restored
        gap |= bool(no_ops or missing or warnings)
        summary.update(undo_checked=len(runs), undo_restored=restored, undo_no_ops=no_ops,
                       undo_sidecar_missing=missing, undo_write_warning_runs=warnings)
        result["summary"][name] = summary
        values = ("n/a" if summary[m] is None else f"{summary[m]:.3f}" for m in METRICS)
        sidecars = f"{summary['runs_with_undo_sidecar']}/{len(trials)}"
        print(f"{case:<15} {name:<12} " + " ".join(f"{v:>10}" for v in values) + f" {sidecars:>9}", flush=True)
        outcomes.append(f"{name} {restored}/{len(runs)} restored, {no_ops} no-op, {missing} missing recognized sidecar, "
                        f"{warnings} run(s) with visible write warning")
    if gap:
        result["comparison"] = "undo persistence gap; timing is not matched persistence work"
    elif len(binaries) == 1:
        result["comparison"] = "undo persistence verified; no second editor for comparison"
    else:
        result["comparison"] = "matched edit/save workload with verified reopened undo"
    print(f"{case}: {result['comparison']}. {'; '.join(outcomes)} (includes warmups).", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blood-binary", type=bench.binary_path, required=True)
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument("--rust-binary", type=bench.binary_path, help="optional release Rust Den comparison")
    comparison.add_argument("--baseline-blood-binary", type=bench.binary_path, help="optional earlier Blood release build")
    parser.add_argument("--case", action="append", choices=CASES,
                        help="repeatable; default: plain-8m and plain-64m; plain-64m-plus adds 8193 bytes to 64 MiB")
    parser.add_argument("--repeats", type=int, default=5, help="measured repeats per case/editor, 1–30 (default: 5)")
    parser.add_argument("--timeout", type=float, default=30, help="seconds allowed per process (default: 30)")
    parser.add_argument("--temp-dir", type=Path, default=Path.home() / ".cache",
                        help="parent of disposable trial directories (default: ~/.cache; allow >2× largest fixture)")
    parser.add_argument("--output", type=Path, help="write raw measurements and summary as JSON")
    args = parser.parse_args()
    if not 1 <= args.repeats <= 30 or not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--repeats must be 1–30 and --timeout must be positive and finite")
    args.temp_dir = args.temp_dir.resolve()
    binaries = {}
    if args.rust_binary:
        binaries["rust"] = args.rust_binary
    if args.baseline_blood_binary:
        binaries["blood-before"] = args.baseline_blood_binary
    binaries["blood"] = args.blood_binary
    try:
        args.temp_dir.mkdir(exist_ok=True)
        report = {"schema_version": 1, "environment": bench.environment(), "repeats": args.repeats,
                  "timeout_s": args.timeout, "temp_dir": str(args.temp_dir), "warmups_per_case_per_binary": 1,
                  "binaries": {name: fingerprint(path) for name, path in binaries.items()},
                  "workload": {"launch": "open local ASCII .txt on argv", "fixture": "LF records repeating every 1024 rows",
                               "edit": "rX at line 1 column 1, measure X only after visible replace prompt",
                               "save": ":w to clean frame; verify every byte after :q",
                               "cache": "fresh files are generated before launch; not cold-cache I/O",
                               "cpu_scope": "editor process startup through quit (wait4 user + system)",
                               "rss_scope": "editor Linux VmHWM through saved frame; null if unavailable",
                               "undo": HISTORY_NOTE}, "cases": {}}
        print(HISTORY_NOTE, flush=True)
        print(f"{'case':<15} {'editor':<12} {'startup ms':>10} {'key ms':>10} {'save ms':>10} {'quit ms':>10} "
              f"{'CPU ms':>10} {'RSS KiB':>10} {'sidecars':>9}", flush=True)
        for case in dict.fromkeys(args.case or DEFAULT_CASES):
            report["cases"][case] = report_case(case, args, binaries)
        if args.output:
            args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except (RuntimeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
