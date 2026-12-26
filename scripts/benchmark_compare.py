#!/usr/bin/env python3
"""Audit paired benchmark.py, benchmark_workflows.py, or benchmark_files.py JSON reports.

Usage: python3 scripts/benchmark_compare.py RESULTS.json [--min-repeats 5] [--min-margin 5]
Requires Python 3.10+ and no third-party dependencies.

Exit 0 if all metrics win in every supplied workload, 1 if not (including
unmatched work), 2 for invalid input or too few pairs. A win needs both an
aggregate improvement and a strict majority of paired rounds improving by at
least the margin (percent of Rust). This is a noise guard, not a statistical test.

Workflow and large-file reports must verify reopened undo in all rounds,
including warmups. Large-file reports also require the editor's undo sidecar and
no visible history-write warnings; one timed key per trial gives a latency median,
not throughput or a tail percentile. Basic timings do not check undo. Save latency
is time to the visible clean frame after :w. This audits reported evidence, not
save durability, physical display latency, or overall speed.
"""

import argparse
import json
from math import ceil, fsum, isclose, isfinite
from pathlib import Path
import re
from statistics import median


EDITORS = ("rust", "blood")
RSS_CHECKPOINTS = ("startup", "after_latency", "after_throughput", "after_save")
FILES_RSS_CHECKPOINTS = ("startup", "after_edit", "after_save")
WORKFLOW_REPORT_FIELDS = {"undo_check", "cpu_and_rss_scope"}
WORKFLOW_CASE_FIELDS = {"filename", "edit_column", "row_stride", "transactions"}
FILES_CASE_FIELDS = {"file", "size_bytes", "saved_sha256"}
EDIT_CASE_FIELDS = {"initial_bytes", "lines", "edit_anchor_line", "typed_keys", "edit_operations", "batch_size"}
FILE_SIDECARS = {"rust": "undo/*.json", "blood": "undo-blood-v1/*.bin"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive_int(value):
    return type(value) is int and value > 0


def positive_number(value):
    return type(value) in (int, float) and isfinite(value) and value > 0


def sha256_string(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def unique_fields(items):
    result = {}
    for key, value in items:
        require(key not in result, f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f"non-finite JSON value {value}")


def validate_saved_run(run, saved_bytes, *extra_metrics):
    saved = run["saved_bytes_verified"]
    require(positive_int(saved) and saved == saved_bytes,
            f"saved_bytes_verified must be {saved_bytes}, got {saved!r}")
    for field in ("startup_ms", "cpu_total_ms", "save_ms", *extra_metrics):
        require(positive_number(run[field]), f"{field} must be a positive finite number")


def validate_run(run, saved_bytes, key_count, operations, batch):
    validate_saved_run(run, saved_bytes, "edit_elapsed_ms", "edit_ops_per_s")
    batch_count = (operations + batch - 1) // batch
    for field, count in [("key_latency_ms", key_count), ("batch_ms", batch_count)]:
        samples = run[field]
        require(isinstance(samples, list) and len(samples) == count and all(map(positive_number, samples)),
                f"{field} must contain {count} positive finite samples")
    elapsed = run["edit_elapsed_ms"]
    batches = fsum(run["batch_ms"])
    require(batches <= elapsed or isclose(batches, elapsed), "batch_ms exceeds edit_elapsed_ms")
    require(isclose(run["edit_ops_per_s"], operations * 1000 / elapsed),
            "edit_ops_per_s disagrees with edit_operations and edit_elapsed_ms")

    return validate_rss(run, RSS_CHECKPOINTS)


def validate_rss(run, keys, *, file_schema=None):
    checkpoints = run["vmhwm_samples_kib"]
    require(isinstance(checkpoints, dict), "vmhwm_samples_kib must be an object")
    observed = [checkpoints[key] for key in keys if checkpoints[key] is not None]
    peak = run["peak_rss_kib"]
    require(all(map(positive_int, observed)), "peak_rss_kib requires positive integer VmHWM samples")
    expected = checkpoints["after_save"] if file_schema == 1 else max(observed, default=None)
    if file_schema == 2 and len(observed) != len(keys):
        expected = None
    require((peak is None or positive_int(peak)) and peak == expected, "peak_rss_kib disagrees with VmHWM samples")
    if file_schema == 1:
        require(observed == sorted(observed), "VmHWM samples must not decrease within the same process")
    # An observed peak does not substitute for missing checkpoints.
    return run if len(observed) == len(keys) else (run | {"peak_rss_kib": None})


def validate_basename(case, field):
    filename = case[field]
    require(isinstance(filename, str) and filename.isprintable() and filename not in (".", "..")
            and "/" not in filename, f"{field} must be a printable basename")


def validate_workflow_geometry(case):
    validate_basename(case, "filename")
    transactions, stride, column = case["transactions"], case["row_stride"], case["edit_column"]
    require(positive_int(transactions) and transactions == case["edit_operations"] + 1,
            "transactions must be one Insert group plus edit_operations puts")
    require(positive_int(stride) and case["edit_anchor_line"] + stride * case["edit_operations"] <= case["lines"],
            "row_stride and edit_operations must keep the final put within the file")
    # The ASCII fixture needs a newline per row and at least column - 1 bytes on
    # each edited row. The report does not carry individual row lengths.
    require(positive_int(column) and case["lines"] + transactions * (column - 1) <= case["initial_bytes"],
            "edit_column must be a one-based column that fits within the fixture byte count")
    require(case["typed_keys"].isascii() and case["typed_keys"].isprintable(),
            "workflow typed_keys must be printable ASCII")


def validate_reopened_undo(undo, saved_bytes, restored_bytes):
    require(isinstance(undo, dict), "reopened_undo must be an object")
    outcome = undo["outcome"]
    require(outcome in ("restored", "no-op"), f"invalid reopened_undo outcome: {outcome!r}")
    require(positive_number(undo["reopen_startup_ms"]), "reopen_startup_ms must be a positive finite number")
    size = undo["after_undo_save_bytes_verified"]
    expected_size = restored_bytes if outcome == "restored" else saved_bytes
    require(positive_int(size) and size == expected_size,
            f"after_undo_save_bytes_verified must be {expected_size} for {outcome}, got {size!r}")


def validate_workflow_digest(undo, digests):
    outcome = undo["outcome"]
    digest = undo["after_undo_save_sha256"]
    require(sha256_string(digest), "invalid after_undo_save_sha256")
    # Each outcome has one deterministic byte result across both editors and
    # all rounds. A restored file and an unchanged file have different lengths.
    require(digests.setdefault(outcome, digest) == digest,
            f"after_undo_save_sha256 disagrees with another {outcome} run")
    require(len(set(digests.values())) == len(digests),
            "after_undo_save_sha256 must differ between restored and no-op results")


def validate_file_run(run, size, schema):
    validate_saved_run(run, size, "key_latency_ms")
    if "cpu_user_ms" in run or "cpu_system_ms" in run:
        parts = (run["cpu_user_ms"], run["cpu_system_ms"])
        require(all(type(part) in (int, float) and isfinite(part) and part >= 0 for part in parts)
                and isclose(run["cpu_total_ms"], sum(parts)), "cpu_total_ms disagrees with user/system CPU times")
    checked = validate_rss(run, FILES_RSS_CHECKPOINTS, file_schema=schema)
    undo = run["reopened_undo"]
    # One same-size replacement: a no-op and a restore have identical lengths.
    # Rely on the producer's exact-byte verification, not the byte count alone.
    validate_reopened_undo(undo, size, size)
    for evidence in (run, undo):
        require(type(evidence["history_warning_visible_at_save"]) is bool,
                "history_warning_visible_at_save must be a boolean")
    sidecars = run["undo_sidecar_sizes_bytes"]
    require(isinstance(sidecars, dict), "undo_sidecar_sizes_bytes must be an object")
    for pattern in FILE_SIDECARS.values():
        sizes = sidecars.get(pattern, [])
        require(isinstance(sizes, list) and all(map(positive_int, sizes)),
                f"undo_sidecar_sizes_bytes[{pattern!r}] must contain only positive byte sizes")
    return checked | {"reopen_startup_ms": undo["reopen_startup_ms"]}


def paired_file_runs(case, repeats, schema):
    require((WORKFLOW_CASE_FIELDS | EDIT_CASE_FIELDS).isdisjoint(case),
            "basic or workflow edit metadata conflicts with a large-file report")
    validate_basename(case, "file")
    size = case["size_bytes"]
    require(positive_int(size), "size_bytes must be a positive integer")
    initial, saved = case["initial_sha256"], case["saved_sha256"]
    require(sha256_string(initial), "invalid initial_sha256")
    require(sha256_string(saved) and saved != initial, "saved_sha256 must be valid and differ from initial_sha256")
    return pair_runs(case, repeats, lambda run: validate_file_run(run, size, schema))


def paired_edit_runs(case, repeats, workflow):
    require(FILES_CASE_FIELDS.isdisjoint(case), "large-file metadata requires a workload description")
    initial, lines, anchor = case["initial_bytes"], case["lines"], case["edit_anchor_line"]
    keys, operations, batch = case["typed_keys"], case["edit_operations"], case["batch_size"]
    require(positive_int(initial) and sha256_string(case["initial_sha256"]),
            "invalid initial_bytes or initial_sha256")
    require(positive_int(operations), "edit_operations must be a positive integer")
    require(positive_int(lines) and positive_int(anchor) and anchor + operations <= lines,
            "edit_anchor_line and edit_operations must fit in the file")
    require(positive_int(batch), "batch_size must be a positive integer")
    require(isinstance(keys, str) and keys, "typed_keys must be a nonempty string")
    if workflow:
        validate_workflow_geometry(case)
    else:
        require(WORKFLOW_CASE_FIELDS.isdisjoint(case), "workflow metadata requires a workflow report")
        require(operations % batch == 0, "batch_size must divide edit_operations in benchmark.py reports")
    # Both batched workloads insert all keys once, then copy the first key to each edited line.
    put_bytes = len(keys[0].encode())
    saved_bytes = initial + len(keys.encode()) + operations * put_bytes
    undo_digests = {}

    def check(run):
        checked = validate_run(run, saved_bytes, len(keys), operations, batch)
        if workflow:
            undo = run["reopened_undo"]
            validate_reopened_undo(undo, saved_bytes, saved_bytes - put_bytes)
            validate_workflow_digest(undo, undo_digests)
            return checked | {"reopen_startup_ms": undo["reopen_startup_ms"]}
        require("reopened_undo" not in run, "reopened_undo evidence requires a workflow report")
        return checked

    return pair_runs(case, repeats, check)


def pair_runs(case, repeats, check):
    runs = case["runs"]
    count = 2 * (repeats + 1)
    require(isinstance(runs, list) and len(runs) == count, f"expected {count} runs including warmups")
    indexed = {}
    for run in runs:
        require(isinstance(run, dict), "run must be an object")
        editor, number = run["editor"], run["round"]
        require(editor in EDITORS, f"unknown editor {editor!r}")
        require(type(number) is int and 0 <= number <= repeats, f"invalid round for {editor}: {number!r}")
        identity = f"{editor} round {number}"
        require(run["warmup"] is (number == 0), f"wrong warmup flag for {identity}")
        require((number, editor) not in indexed, f"duplicate round: {identity}")
        try:
            indexed[number, editor] = check(run)
        except (ValueError, KeyError, OverflowError) as error:
            raise ValueError(f"{identity}: {error}") from error
    # Count and uniqueness guarantee both editors for each round, including warmup.
    return [(indexed[number, "rust"], indexed[number, "blood"]) for number in range(repeats + 1)]


def report_kind(report):
    require(isinstance(report, dict), "report must be an object")
    # Only benchmark_files.py declares a workload object.
    workflow = not WORKFLOW_REPORT_FIELDS.isdisjoint(report)
    if "workload" in report:
        require(not workflow, "workflow metadata conflicts with a large-file report")
        workload = report["workload"]
        require(isinstance(workload, dict), "workload must be an object")
        for field in ("launch", "fixture", "edit", "save", "cache", "cpu_scope", "rss_scope", "undo"):
            description = workload.get(field)
            require(isinstance(description, str) and description.strip(), f"invalid workload.{field}")
        return "files"
    if workflow:
        for field in sorted(WORKFLOW_REPORT_FIELDS):
            description = report[field]
            require(isinstance(description, str) and description.strip(), f"invalid {field}")
        return "workflow"
    return "basic"


def validated_cases(report, min_repeats, kind):
    schema, warmups, repeats = report["schema_version"], report["warmups_per_case_per_binary"], report["repeats"]
    require(positive_int(schema) and (schema == 1 or (schema == 2 and kind == "files")),
            "expected benchmark schema_version 1 or large-file schema_version 2")
    if schema == 2:
        require(report["workload"]["rss_scope"] == "maximum sampled Linux VmHWM through saved frame; null if incomplete",
                "invalid workload.rss_scope for schema_version 2")
    require(positive_int(warmups) and warmups == 1, "expected one warmup per case and binary")
    require(positive_int(repeats) and repeats >= min_repeats, f"need at least {min_repeats} measured repeats")
    binaries = report["binaries"]
    require(isinstance(binaries, dict) and binaries.keys() == set(EDITORS), "need both rust and blood binaries")
    for editor, binary in binaries.items():
        require(isinstance(binary, dict) and isinstance(binary["path"], str) and binary["path"]
                and positive_int(binary["size_bytes"]) and sha256_string(binary["sha256"]),
                f"invalid {editor} binary fingerprint")
    cases = report["cases"]
    require(isinstance(cases, dict) and cases, "expected nonempty cases")
    for name, case in cases.items():
        require(name.isprintable(), "invalid workload name")
        try:
            require(isinstance(case, dict), "workload must be an object")
            pairs = (paired_file_runs(case, repeats, schema) if kind == "files"
                     else paired_edit_runs(case, repeats, kind == "workflow"))
        except (ValueError, KeyError, OverflowError) as error:
            raise ValueError(f"{name}: {error}") from error
        yield name, case, pairs


def nearest_rank_p95(values):
    return sorted(values)[ceil(len(values) * 0.95) - 1]


STARTUP_METRIC = ("Startup (ms)", "startup_ms", -1, None)
RESOURCE_AND_SAVE_METRICS = (
    ("CPU (ms)", "cpu_total_ms", -1, None),
    ("Peak RSS (KiB)", "peak_rss_kib", -1, None),
    ("Save (ms)", "save_ms", -1, None),
)
REOPEN_METRIC = ("Reopen startup (ms)", "reopen_startup_ms", -1, None)
METRICS = (
    STARTUP_METRIC,
    ("Visible key p50 (ms)", "key_latency_ms", -1, median),
    ("Visible key p95 (ms)", "key_latency_ms", -1, nearest_rank_p95),
    ("Editing (ops/s)", "edit_ops_per_s", 1, None),
    *RESOURCE_AND_SAVE_METRICS,
)
FILES_METRICS = (
    STARTUP_METRIC,
    ("Visible key median (ms)", "key_latency_ms", -1, None),
    *RESOURCE_AND_SAVE_METRICS,
    REOPEN_METRIC,
)


def compare_metric(pairs, field, direction, margin, quantile):
    if any(run[field] is None for pair in pairs for run in pair):
        return "unavailable", f"{'n/a':>10} {'n/a':>10} {'n/a':>10}  incomplete RSS checkpoints"

    rust, blood = ([trial[field] for trial in runs] for runs in zip(*pairs))
    if quantile is not None:
        aggregate = [quantile([key for trial in series for key in trial]) for series in (rust, blood)]
        rust, blood = [quantile(trial) for trial in rust], [quantile(trial) for trial in blood]
    else:
        aggregate = [median(rust), median(blood)]

    def improvement(rust_value, blood_value):
        change = direction * (blood_value - rust_value) / rust_value * 100
        require(isfinite(change), f"non-finite percent change for {field}")
        return change

    change = improvement(*aggregate)
    changes = [improvement(r, b) for r, b in zip(rust, blood)]
    wins = sum(move >= margin for move in changes)
    losses = sum(move <= -margin for move in changes)
    n = len(pairs)
    if abs(change) < margin:
        verdict = "near tie"
    elif change >= margin and wins * 2 > n:
        verdict = "win"
    elif change <= -margin and losses * 2 > n:
        verdict = "regression"
    else:
        verdict = "mixed"
    return verdict, (f"{aggregate[0]:10.4g} {aggregate[1]:10.4g} {change:+9.1f}%  "
                     f"{wins}/{n} better, {losses}/{n} worse")


def report_reopened_undo(lines, pairs, files):
    total = len(pairs)
    rust, blood = (sum(run["reopened_undo"]["outcome"] == "restored" for run in runs) for runs in zip(*pairs))
    lines.append(f"  Reopened undo (including warmups): Rust {rust}/{total} restored; Blood {blood}/{total} restored")
    matched = rust == total and blood == total
    if files:
        for editor, runs in zip(EDITORS, zip(*pairs)):
            missing = sum(not run["undo_sidecar_sizes_bytes"].get(FILE_SIDECARS[editor]) for run in runs)
            warnings = sum(run["history_warning_visible_at_save"] or run["reopened_undo"]["history_warning_visible_at_save"]
                           for run in runs)
            lines.append(f"  {editor.capitalize()}: {missing} missing recognized sidecar, "
                         f"{warnings} run(s) with visible write warning")
            matched &= not (missing or warnings)
    return matched


def audit(report, min_repeats, margin):
    kind = report_kind(report)
    files = kind == "files"
    lines = [f"Wins need at least {margin:g}% aggregate improvement vs Rust and the same margin"
             " in a strict majority of pairs. Positive percentages favor Blood.",
             "One visible replacement key per trial. Values are medians; edit throughput is not measured." if files else
             "Keys use pooled p50 and nearest-rank p95 (per-round quantiles for votes); other values are medians."]
    passed = True
    metrics = FILES_METRICS if files else METRICS + ((REOPEN_METRIC,) if kind == "workflow" else ())
    width = max(22, max(len(label) for label, *_ in metrics))
    for name, case, pairs in validated_cases(report, min_repeats, kind):
        heading = f"{name}: {len(pairs) - 1} measured pairs"
        if files:
            lines += ["", f"{heading}, {case['file']}",
                      f"  Verified size after initial and reopened saves: {case['size_bytes']} bytes per run."]
            if report["schema_version"] == 2:
                drops = dict.fromkeys(EDITORS, 0)
                for run in case["runs"]:
                    samples = [run["vmhwm_samples_kib"][key] for key in FILES_RSS_CHECKPOINTS]
                    if None not in samples and samples != sorted(samples):
                        drops[run["editor"]] += 1
                lines.append(f"  Maximum sampled VmHWM; decreases including warmups: Rust {drops['rust']}, Blood {drops['blood']}.")
        else:
            lines += ["", f"{heading}, {case['initial_bytes']} initial bytes, "
                      f"{case['edit_operations']} edits, batch {case['batch_size']}"]
            if kind == "workflow":
                lines.append(f"  {case['filename']}: line {case['edit_anchor_line']}, column {case['edit_column']}, "
                             f"row stride {case['row_stride']}, {case['transactions']} transactions")
        if kind == "basic":
            lines.append("  Basic edit/save timings only: reopened undo not checked.")
        else:
            if not report_reopened_undo(lines, pairs, files):
                reason = ("reopened undo requires restoration, a recognized sidecar and no visible write warnings"
                          if files else "reopened undo did not restore the final put")
                lines.append(f"  UNMATCHED: {reason} in every run; timing comparisons skipped.")
                passed = False
                continue
            lines.append("  CPU covers the initial session; peak RSS is sampled through its save. Reopen is separate.")
        lines.append(f"{'Metric':<{width}} {'Rust':>10} {'Blood':>10} {'Change':>10}  Paired rounds / verdict")
        measured = pairs[1:]  # Warmups gate correctness but never vote on speed.
        for label, field, direction, quantile in metrics:
            verdict, details = compare_metric(measured, field, direction, margin, quantile)
            lines.append(f"{label:<{width}} {details}  {verdict}")
            passed &= verdict == "win"
    lines += ["", "PASS: all measured workloads and metrics win." if passed else
              "NO PASS: at least one measured workload or metric lacks a repeatable win."]
    return passed, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="Exit 0: all win; 1: no pass; 2: invalid or insufficient input.")
    parser.add_argument("report", type=Path, help="paired JSON benchmark report")
    parser.add_argument("--min-repeats", type=int, default=5, help="minimum measured pairs (default 5; at least 3)")
    parser.add_argument("--min-margin", type=float, default=5, help="minimum percent improvement (default 5)")
    args = parser.parse_args()
    if args.min_repeats < 3 or not 0 < args.min_margin < 100:
        parser.error("--min-repeats must be at least 3; --min-margin must be between 0 and 100 (exclusive)")
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"), object_pairs_hook=unique_fields,
                            parse_constant=reject_constant)
        passed, output = audit(report, args.min_repeats, args.min_margin)
    except (OSError, ValueError, KeyError, OverflowError, RecursionError) as error:
        parser.error(f"{args.report}: {error}")
    print(output)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
