#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Paced real-editor edits at the middle of a large file.

Each timed key must produce a new, correct screen and caret. A growing Insert
is one undo edge; `rX` then changes a byte without changing length. Verify both
edges after save and process restart, and check exact saved and restored bytes.
This measures input-to-PTY output (not display latency); no timing assertions.
"""

import argparse
import json
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import benchmark as bench
import benchmark_files as files


def verify(path, fixture, start, edit=None):
    with path.open("rb") as source:
        offset = 0
        for block in fixture.blocks():
            end = offset + len(block)
            if edit is not None and offset <= start < end:
                prefix, replacement = edit
                split = start - offset
                block = block[:split] + prefix + replacement + block[split + 1:]
            if source.read(len(block)) != block:
                raise RuntimeError(f"wrong saved bytes near byte {offset}")
            offset = end
        if source.read(1):
            raise RuntimeError("unexpected bytes at EOF")


def run_trial(binary, root, size, keys, timeout):
    fixture = files.Fixture(size)
    width = len(files.record(0))
    rows = (size + width - 1) // width + 1  # final LF leaves an editable row
    row = (rows + 1) // 2 - 1
    at = row * width
    line = files.record(row % 1024).decode().rstrip("\n")
    initial = files.FIRST_ROW
    prefix = ""
    latencies = []
    env = bench.isolated_env(root)
    path = root / bench.FILE
    fixture.write(path)

    with bench.Pty(binary, root, env, timeout) as marrow:
        marrow.observe(lambda: files.ready(marrow, initial, 0), "raw first frame")
        files.close_slave(marrow)
        marrow.step(b"50%", lambda: marrow.frame(line, "NORMAL", False, 0), "interior line")
        marrow.step(b"i", lambda: marrow.frame(line, "INSERT", False, 0), "interior Insert")
        for i in range(keys):
            glyph = "!?~+"[i % 4]
            prefix += glyph
            start, end = marrow.step(glyph.encode(), lambda: marrow.frame(prefix + line, "INSERT", True, i + 1),
                                  f"growing Insert key {i + 1}")
            if not latencies:
                edit_start = start
            latencies.append((end - start) * 1000)
        paced = keys / (end - edit_start)
        marrow.step(b"\x1b", lambda: marrow.frame(prefix + line, "NORMAL", True, keys - 1), "completed Insert edge")
        if keys > 1:
            marrow.step(b"0", lambda: marrow.frame(prefix + line, "NORMAL", True, 0), "start of edited row")
        marrow.step(f"{keys}l".encode(), lambda: marrow.frame(prefix + line, "NORMAL", True, keys), "first original byte")
        marrow.step(b"r", lambda: "replace" in marrow.row(bench.ROWS - 1), "replace prefix")
        replaced = prefix + "X" + line[1:]
        start, end = marrow.step(b"X", lambda: marrow.frame(replaced, "NORMAL", True, keys), "interior uniform replacement")
        uniform = (end - start) * 1000
        peak_live = bench.peak_rss_kib(marrow.child.pid)
        marrow.step(b":w\r", lambda: marrow.status("NORMAL", False), "backing file saved")
        marrow.finish()
        cpu = (marrow.usage.ru_utime + marrow.usage.ru_stime) * 1000
    verify(path, fixture, at, (prefix.encode(), b"X"))
    sidecars = files.undo_sidecars(Path(env["XDG_STATE_HOME"]))
    if not any(sidecars.values()):
        raise RuntimeError("missing undo sidecar")

    with bench.Pty(binary, root, env, timeout) as marrow:
        marrow.observe(lambda: marrow.status("NORMAL", False), "reopened saved editor")
        files.close_slave(marrow)
        # Do not depend on either editor's remembered-caret convention.
        if not marrow.frame(replaced, "NORMAL", False, keys):
            marrow.step(f"50%0{keys}l".encode(),
                     lambda: marrow.frame(replaced, "NORMAL", False, keys), "reopened edited row")
        start, end = marrow.step(b"u", lambda: marrow.frame(prefix + line, "NORMAL", True, keys), "undo the replacement")
        undo_replacement = (end - start) * 1000
        start, end = marrow.step(b"u", lambda: marrow.frame(line, "NORMAL", True, 0), "undo the whole Insert group")
        undo_insert = (end - start) * 1000
        verify(path, fixture, at, (prefix.encode(), b"X"))  # Undo is not a write.
        marrow.step(b":w\r", lambda: marrow.status("NORMAL", False), "write original bytes")
        marrow.finish()
    verify(path, fixture, at)
    return {"growing_ms": latencies, "paced_edits_s": paced, "uniform_ms": uniform, "cpu_ms": cpu,
            "live_peak_kib": peak_live, "undo_insert_ms": undo_insert, "undo_replacement_ms": undo_replacement}


def summarize(trials):
    keys = sorted(value for trial in trials for value in trial["growing_ms"])
    metrics = {k: median(trial[k] for trial in trials) for k in trials[0]
               if k != "growing_ms" and all(trial[k] is not None for trial in trials)}
    return {**metrics, "growing_p50_ms": median(keys), "growing_p95_ms": keys[ceil(len(keys) * .95) - 1]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", action="append", type=Path, required=True)
    parser.add_argument("--mib", type=int, default=64)
    parser.add_argument("--keys", type=int, default=24)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--temp-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mib < 1 or args.repeats < 1 or not 1 <= args.keys <= 24:
        parser.error("requires MiB >= 1, repeats >= 1 and 1–24 visible growing keys per trial")
    args.temp_dir.mkdir(exist_ok=True, parents=True)
    runs = {str(binary.resolve()): [] for binary in args.binary}
    for i in range(args.repeats + 1):
        order = list(runs) if i % 2 == 0 else list(reversed(runs))
        for path in order:
            with TemporaryDirectory(prefix="marrow-range-", dir=args.temp_dir) as root:
                sample = run_trial(path, Path(root), args.mib << 20, args.keys, args.timeout)
            if i:
                runs[path].append(sample)
    result = {path: {"trials": trials, "median": summarize(trials)} for path, trials in runs.items()}
    args.output.write_text(json.dumps({"mib": args.mib, "keys": args.keys, "runs": result}, indent=2) + "\n")
    for path, entry in result.items():
        print(path, json.dumps(entry["median"], sort_keys=True))


if __name__ == "__main__":
    main()
