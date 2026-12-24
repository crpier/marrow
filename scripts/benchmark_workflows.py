#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Compare release Marrow editing and persistent undo in local, isolated PTYs."""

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


@dataclass(frozen=True)
class Workload:
    lines: tuple[str, ...]
    anchor: int  # zero-based
    keys: str  # ASCII; caret columns are also byte offsets in these fixtures
    transactions: int  # one Insert group, then one put on each later target row
    filename: str = bench.FILE
    column: int = 0
    stride: int = 1

    def row_at(self, put):
        return self.anchor + put * self.stride

    def inserted(self, row, prefix):
        line = self.lines[row]
        return line[:self.column] + prefix + line[self.column:]

    def bytes_after(self, transactions=0):
        # Construct bytes directly, independently of PTY keys and editor state.
        lines = list(self.lines)
        for i in range(transactions):
            row = self.row_at(i)
            lines[row] = self.inserted(row, self.keys if i == 0 else self.keys[0])
        return ("\n".join(lines) + "\n").encode()


def plain(transactions):
    sample = bench.Fixture.generate(1 << 20, False)
    return Workload(sample.lines, sample.anchor, sample.keys, transactions)


def lua():
    lines = ["-- Dispatch routing policies", "local routes = {"]
    depots = ("north", "south", "east")
    size = sum(len(line) + 1 for line in lines) + len("}\nreturn routes\n")
    entries = 0
    while size < 48 << 10:
        depot = depots[entries % len(depots)]
        entries += 1
        comment = f"  -- policy note {entries:04d}: verify dock hours before dispatch"
        enabled = "true" if entries % 5 else "false"
        data = (f'  {{ id = "r{entries:04d}", depot = "{depot}", slots = {entries % 12 + 1}, '
                f'enabled = {enabled} }},')
        lines.extend((comment, data))
        size += len(comment) + len(data) + 2
    lines.extend(("}", "return routes"))
    transactions = bench.OPS + 1
    anchor = 2 + 2 * min(entries // 2, entries - transactions)
    # Only comment bodies change: every checkpoint leaves valid Lua source.
    return Workload(tuple(lines), anchor, "reviewed: depot hours unchanged ", transactions,
                    filename="routes.lua", column=len("  -- "), stride=2)


CASES = {"lua-48k": lua, "plain-1m-32": lambda: plain(32), "plain-1m-193": lambda: plain(bench.OPS + 1)}


class WorkflowPty(bench.Pty):
    def __init__(self, binary, work, env, timeout, filename):
        self.filename = filename
        super().__init__(binary, work, env, timeout)

    def status(self, mode, dirty):
        # The base driver opens records.txt. Both editors resolve that local
        # symlink for Lua to the backing name, which must appear in the status.
        row = self.row(bench.ROWS - 1)
        return row.lstrip().startswith(mode + " ") and self.filename in row and ("[+]" in row) == dirty

    def document_row(self, y, text):
        if self.filename.endswith(".lua") and text.startswith("  "):
            # Both editors can replace a leading space with an indent guide.
            # Match full comment/record text and include both indent cells in
            # the cursor oracle, regardless of guide appearance.
            row = self.row(y)
            start = len(row) - len(text)
            if (start > 0 and bench.GUTTER.fullmatch(row[:start]) and row[start + 2:] == text[2:]
                    and all(cell in " ▎" for cell in row[start:start + 2])):
                return start
            return None
        return super().document_row(y, text)

    def ready(self, *lines):
        return ((1049 << 5) in self.screen.mode and any(self.frame(line, "NORMAL", False) for line in lines)
                and not termios.tcgetattr(self.slave)[3] & termios.ICANON)

    def close_slave(self):
        os.close(self.slave)  # See real PTY hangup when the editor exits.
        self.slave = None

    def history_write_warning(self):
        return any("Undo history not written" in self.row(y) for y in range(bench.ROWS))


def ms(start, end):
    return (end - start) * 1000


def position(row):
    return f"{row + 1}G0".encode()


def measure_edit(marrow, path, fixture, batch_size, expected):
    lines, keys = fixture.lines, fixture.keys
    startup = marrow.observe(lambda: marrow.ready(lines[0]) and marrow.screen.cursor.y == 0
                          and marrow.document_row(1, lines[1]) is not None, "initial file in raw alternate screen")
    rss = {"startup": bench.peak_rss_kib(marrow.child.pid)}
    marrow.close_slave()
    syntax_ms = None
    if fixture.filename.endswith(".lua"):
        def keyword_styled():
            start = marrow.document_row(1, lines[1])
            if start is None:
                return False
            cells = marrow.screen.buffer[1]
            return cells[start].fg != cells[start + len("local ")].fg

        # The initial frame and syntax-ready frame are separate checkpoints.
        styled = startup if keyword_styled() else marrow.observe(keyword_styled, "Lua keyword and identifier colors")
        syntax_ms = ms(marrow.started, styled)

    anchor, col = fixture.anchor, fixture.column
    column_motion = f"{col}l".encode() if col else b""
    jump = position(anchor) if col else f"{anchor + 1}G".encode()
    marrow.step(jump + column_motion + b"i", lambda: marrow.frame(lines[anchor], "INSERT", False, col),
             "Insert at the edit anchor")
    latency = []
    for i, key in enumerate(keys, 1):
        line = fixture.inserted(anchor, keys[:i])
        start, end = marrow.step(key.encode(), lambda: marrow.frame(line, "INSERT", True, col + i),
                              f"visible Insert key {i}")
        latency.append(ms(start, end))
    rss["after_latency"] = bench.peak_rss_kib(marrow.child.pid)
    marrow.step(b"\x1b", lambda: marrow.frame(line, "NORMAL", True), "leave Insert")
    marrow.step(b"0" + column_motion + b"yll", lambda: marrow.frame(line, "NORMAL", True, col + 1),
             "yank first inserted character and move right")

    puts = fixture.transactions - 1
    down = b"j" if fixture.stride == 1 else f"{fixture.stride}j".encode()
    put = down + b"0" + column_motion + b"P"
    before_output = marrow.bytes_read
    batch_times = []
    for offset in range(0, puts, batch_size):
        count = min(batch_size, puts - offset)
        row = fixture.row_at(offset + count)
        line = fixture.inserted(row, keys[0])
        start, end = marrow.step(put * count, lambda: marrow.frame(line, "NORMAL", True, col),
                              f"visible edit on row {row + 1}")
        if offset == 0:
            edit_start = start
        batch_times.append(ms(start, end))
    edit_s = end - edit_start
    edit_output = marrow.bytes_read - before_output
    rss["after_throughput"] = bench.peak_rss_kib(marrow.child.pid)

    start, end = marrow.step(b":w\r", lambda: marrow.frame(line, "NORMAL", False), "saved document frame")
    rss["after_save"] = bench.peak_rss_kib(marrow.child.pid)
    warning = marrow.history_write_warning()
    bench.verify_bytes(path, expected)
    quit_ms = marrow.finish()
    usage = marrow.usage
    return {"startup_ms": ms(marrow.started, startup), "first_lua_syntax_ms": syntax_ms, "key_latency_ms": latency,
            "edit_elapsed_ms": edit_s * 1000, "batch_ms": batch_times, "edit_ops_per_s": puts / edit_s,
            "edit_pty_output_bytes": edit_output, "save_ms": ms(start, end), "quit_ms": quit_ms,
            "cpu_user_ms": usage.ru_utime * 1000, "cpu_system_ms": usage.ru_stime * 1000,
            "cpu_total_ms": (usage.ru_utime + usage.ru_stime) * 1000,
            "peak_rss_kib": max((value for value in rss.values() if value is not None), default=None),
            "vmhwm_samples_kib": rss, "saved_bytes_verified": len(expected), "history_write_warning_visible": warning}


def check_reopened_undo(marrow, path, fixture, saved, undone):
    last = fixture.row_at(fixture.transactions - 1)
    edited_line = fixture.inserted(last, fixture.keys[0])
    old_line = fixture.lines[last]
    startup = marrow.observe(lambda: marrow.ready(fixture.lines[0], edited_line), "reopened saved file in raw alternate screen")
    marrow.close_slave()
    if not marrow.frame(edited_line, "NORMAL", False, 1):
        marrow.step(position(last) + b"l", lambda: marrow.frame(edited_line, "NORMAL", False, 1),
                 "saved final edit and distinct caret before undo")

    # The column-zero command comes after undo and changes the visible caret
    # even if undo did nothing. Neither a stale frame nor timeout is a miss.
    marrow.step(b"u0", lambda: marrow.frame(old_line, "NORMAL", True, 0) or marrow.frame(edited_line, "NORMAL", False, 0),
             "post-undo caret (restored edit or confirmed no-op)")
    restored = marrow.frame(old_line, "NORMAL", True, 0)
    bench.verify_bytes(path, saved)  # Undo itself must not write the file.
    result = undone if restored else saved
    result_line = old_line if restored else edited_line
    # Observe the command prompt before Enter so even a clean no-op save has a
    # distinct completion frame. Verify the entire file both now and after exit.
    marrow.step(b":w", lambda: any(":w" in marrow.row(y) for y in range(bench.ROWS)), "reopened write prompt")
    marrow.step(b"\r", lambda: marrow.frame(result_line, "NORMAL", False), "clean frame after reopened save")
    bench.verify_bytes(path, result)
    marrow.finish()
    return {"outcome": "restored" if restored else "no-op", "reopen_startup_ms": ms(marrow.started, startup),
            "after_undo_save_bytes_verified": len(result), "after_undo_save_sha256": hashlib.sha256(result).hexdigest()}


def run_trial(binary, fixture, timeout, batch_size):
    with tempfile.TemporaryDirectory(prefix="marrow-workflow-") as directory:
        root = Path(directory)
        env = bench.isolated_env(root)
        work = root / "work"
        work.mkdir()
        path = work / fixture.filename
        path.write_bytes(fixture.bytes_after())
        if fixture.filename != bench.FILE:
            (work / bench.FILE).symlink_to(fixture.filename)
        saved = fixture.bytes_after(fixture.transactions)
        with WorkflowPty(binary, work, env, timeout, fixture.filename) as marrow:
            result = measure_edit(marrow, path, fixture, batch_size, saved)
        bench.verify_bytes(path, saved)
        undone = fixture.bytes_after(fixture.transactions - 1)
        with WorkflowPty(binary, work, env, timeout, fixture.filename) as marrow:
            result["reopened_undo"] = check_reopened_undo(marrow, path, fixture, saved, undone)
        bench.verify_bytes(path, undone if result["reopened_undo"]["outcome"] == "restored" else saved)
        return result


def report_case(case, fixture, options, binaries):
    initial = fixture.bytes_after()
    result = {"filename": fixture.filename, "initial_bytes": len(initial),
              "initial_sha256": hashlib.sha256(initial).hexdigest(), "lines": len(fixture.lines),
              "edit_anchor_line": fixture.anchor + 1, "edit_column": fixture.column + 1, "row_stride": fixture.stride,
              "typed_keys": fixture.keys, "batch_size": options.batch_size,
              "edit_operations": fixture.transactions - 1, "transactions": fixture.transactions,
              "runs": [], "summary": {}}
    for round_number in range(options.repeats + 1):
        order = list(binaries)
        if round_number % 2:
            order.reverse()
        for name in order:
            try:
                measured = run_trial(binaries[name], fixture, options.timeout, options.batch_size)
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(f"{case}/{name} round {round_number}: {exc}") from exc
            result["runs"].append({"editor": name, "round": round_number, "warmup": round_number == 0, **measured})
    all_restored = True
    outcomes = []
    for name in binaries:
        runs = [r for r in result["runs"] if r["editor"] == name]
        trials = [r for r in runs if not r["warmup"]]
        passes = sum(r["reopened_undo"]["outcome"] == "restored" for r in runs)
        warnings = sum(r["history_write_warning_visible"] for r in runs)
        all_restored &= passes == len(runs)
        outcomes.append(f"{name} {passes}/{len(runs)} restored, {len(runs) - passes} no-op, "
                        f"{warnings} visible write warning(s)")
        summary = bench.summarize(trials)
        summary.update(reopen_startup_ms=median(r["reopened_undo"]["reopen_startup_ms"] for r in trials),
                       first_lua_syntax_ms=(median(r["first_lua_syntax_ms"] for r in trials)
                                            if fixture.filename.endswith(".lua") else None),
                       undo_restored=passes, undo_checked=len(runs), history_write_warnings_visible=warnings)
        result["summary"][name] = summary
    if not all_restored:
        comparison = "undo persistence gap; timing is not matched persistence work"
    elif len(binaries) == 1:
        comparison = "undo persistence verified; no second editor for comparison"
    else:
        comparison = "matched edit/save workload with verified reopened undo"
    result["comparison"] = comparison
    print(f"\n{case}: {comparison}. {'; '.join(outcomes)} (includes warmups).", flush=True)
    if fixture.filename.endswith(".lua"):
        syntax = ", ".join(f"{name} {s['first_lua_syntax_ms']:.3f} ms" for name, s in result["summary"].items())
        print(f"  First Lua keyword styling: {syntax}. Highlighting implementations and refresh work may differ.")
    print(f"{'editor':<7} {'startup ms':>10} {'key p50 ms':>10} {'key p95 ms':>10} {'edit ops/s':>10} "
          f"{'edit PTY B':>10} {'save ms':>9} {'quit ms':>9} {'CPU ms':>9} {'RSS KiB':>9} {'reopen ms':>10}")
    for name, s in result["summary"].items():
        rss = f'{s["peak_rss_kib"]:.0f}' if s["peak_rss_kib"] is not None else "n/a"
        print(f'{name:<7} {s["startup_ms"]:10.3f} {s["key_latency_median_ms"]:10.3f} '
              f'{s["key_latency_p95_ms"]:10.3f} {s["edit_ops_per_s"]:10.1f} {s["edit_pty_output_bytes"]:10.0f} '
              f'{s["save_ms"]:9.3f} {s["quit_ms"]:9.3f} {s["cpu_total_ms"]:9.3f} {rss:>9} '
              f'{s["reopen_startup_ms"]:10.3f}', flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blood-binary", type=bench.binary_path, required=True)
    parser.add_argument("--rust-binary", type=bench.binary_path, help="omit for a Blood-only run")
    parser.add_argument("--case", action="append", choices=CASES, help="select cases (repeatable; default: all)")
    parser.add_argument("--repeats", type=int, default=5, help="measured repeats per case/editor (default: 5)")
    parser.add_argument("--batch-size", type=int, default=bench.DEFAULT_BATCH_SIZE,
                        help=f"puts per checked frame; use 1 to pace every edit (default: {bench.DEFAULT_BATCH_SIZE})")
    parser.add_argument("--timeout", type=float, default=30, help="seconds allowed per process (default: 30)")
    parser.add_argument("--output", type=Path, help="write raw measurements and summary as JSON")
    args = parser.parse_args()
    if args.repeats < 1 or args.batch_size < 1 or not isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--repeats, --batch-size and --timeout must be positive (timeout must also be finite)")
    binaries = {"rust": args.rust_binary, "blood": args.blood_binary} if args.rust_binary else {"blood": args.blood_binary}
    report = {"schema_version": 1, "environment": bench.environment(), "repeats": args.repeats,
              "timeout_s": args.timeout, "warmups_per_case_per_binary": 1,
              "binaries": {name: bench.fingerprint(path) for name, path in binaries.items()},
              "cpu_and_rss_scope": "initial edit/save/quit session only; reopen runs separately",
              "undo_check": "new process, same isolated state: undo final put and save; verify exact bytes",
              "cases": {}}
    for case in dict.fromkeys(args.case or CASES):
        try:
            report["cases"][case] = report_case(case, CASES[case](), args, binaries)
        except RuntimeError as exc:
            parser.exit(1, f"{exc}\n")
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
