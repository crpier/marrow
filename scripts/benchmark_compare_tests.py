#!/usr/bin/env python3
"""Exercise the audit CLI with small reports shaped like the producers' output."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import benchmark_compare


SCRIPT = Path(benchmark_compare.__file__)


def report(repeats=5):
    binaries = {
        editor: {"path": f"/{editor}/marrow", "size_bytes": 42, "sha256": digit * 64}
        for editor, digit in [("rust", "a"), ("blood", "b")]
    }
    case = {"initial_bytes": 100, "initial_sha256": "0" * 64, "lines": 10,
            "edit_anchor_line": 5, "typed_keys": "§xyz", "edit_operations": 4,
            "batch_size": 2, "runs": [], "summary": {"deliberately": "not used"}}
    for number in range(repeats + 1):
        order = list(binaries)[::(-1 if number % 2 else 1)]
        for editor in order:
            # Measured Blood always wins; the warmup reverses that by a wide margin.
            scale = (1000 if number == 0 else 0.5) if editor == "blood" else 1
            peak = int(1000 * scale)
            case["runs"].append({
                "editor": editor, "round": number, "warmup": number == 0,
                "startup_ms": 4 * scale, "key_latency_ms": [1 * scale] * 4,
                "edit_elapsed_ms": 8 * scale, "batch_ms": [3 * scale] * 2,
                "edit_ops_per_s": 500 / scale, "cpu_total_ms": 10 * scale,
                "save_ms": 2 * scale, "peak_rss_kib": peak,
                "vmhwm_samples_kib": dict.fromkeys(
                    ("startup", "after_latency", "after_throughput", "after_save"), peak),
                "saved_bytes_verified": 113,
            })
    return {"schema_version": 1, "repeats": repeats, "warmups_per_case_per_binary": 1,
            "binaries": binaries, "cases": {"tiny": case}}


def workflow_report():
    data = report()
    data["undo_check"] = "new process, same isolated state: undo final put and save; verify exact bytes"
    data["cpu_and_rss_scope"] = "initial edit/save/quit session only; reopen runs separately"
    case = data["cases"]["tiny"]
    case.update(filename="routes.lua", lines=15, edit_column=6, row_stride=2, typed_keys="~xyz",
                edit_operations=5, transactions=6, comparison="producer summary is not the evidence")
    for run in case["runs"]:
        run["edit_ops_per_s"] = 5000 / run["edit_elapsed_ms"]
        run["batch_ms"] = [run["edit_elapsed_ms"] / 4] * 3
        run["saved_bytes_verified"] = 109
        run["reopened_undo"] = {"outcome": "restored", "reopen_startup_ms": 2 * run["startup_ms"],
                                "after_undo_save_bytes_verified": 108, "after_undo_save_sha256": "1" * 64}
    return data


def files_report(repeats=5):
    data = report(repeats)
    data["workload"] = {
        "launch": "open local ASCII .txt on argv", "fixture": "LF records repeating every 1024 rows",
        "edit": "rX at line 1 column 1, measure X only after visible replace prompt",
        "save": ":w to clean frame; verify every byte after :q",
        "cache": "fresh files are generated before launch; not cold-cache I/O",
        "cpu_scope": "editor process startup through quit (wait4 user + system)",
        "rss_scope": "editor Linux VmHWM through saved frame; null if unavailable",
        "undo": "reopen, undo, save, quit and verify exact bytes",
    }
    size = 8 * 1024**2
    case = {"file": "records.txt", "size_bytes": size, "initial_sha256": "0" * 64, "saved_sha256": "1" * 64,
            "runs": [], "summary": {"deliberately": "not used"}, "comparison": "also not used"}
    for run in data["cases"]["tiny"]["runs"]:
        peak = run["peak_rss_kib"]
        is_rust = run["editor"] == "rust"
        case["runs"].append({
            **{field: run[field] for field in ("editor", "round", "warmup", "startup_ms", "save_ms", "cpu_total_ms")},
            "key_latency_ms": run["key_latency_ms"][0], "quit_ms": 1,
            "cpu_user_ms": run["cpu_total_ms"] / 2, "cpu_system_ms": run["cpu_total_ms"] / 2,
            "peak_rss_kib": peak,
            "vmhwm_samples_kib": {"startup": peak // 2, "after_edit": peak - 10, "after_save": peak},
            "undo_sidecar_sizes_bytes": {"undo/*.json": [402] if is_rust else [],
                                         "undo-blood-v1/*.bin": [] if is_rust else [102]},
            "history_warning_visible_at_save": False, "saved_bytes_verified": size,
            "reopened_undo": {"outcome": "restored", "reopen_startup_ms": 2 * run["startup_ms"],
                              "after_undo_save_bytes_verified": size, "history_warning_visible_at_save": False},
        })
    data["cases"] = {"plain-8m": case}
    return data


def set_no_op(run):
    run["reopened_undo"].update(outcome="no-op", after_undo_save_bytes_verified=run["saved_bytes_verified"],
                                after_undo_save_sha256="2" * 64)


class ComparisonTests(unittest.TestCase):
    def run_audit(self, data, *options):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
            return subprocess.run([sys.executable, "-B", str(SCRIPT), str(path), *options],
                                  capture_output=True, text=True, check=False)

    def metric(self, output, label):
        return next(line for line in output.splitlines() if line.startswith(label))

    def test_all_wins_ignore_warmups_summary_and_run_order(self):
        data = report()
        data["cases"]["tiny"]["runs"].reverse()
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("tiny:", result.stdout)
        self.assertIn("batch 2", result.stdout)
        self.assertIn("undo not checked", result.stdout)
        self.assertNotIn("Reopen startup", result.stdout)
        self.assertIn("+50.0%", self.metric(result.stdout, "Startup"))
        self.assertIn("+100.0%", self.metric(result.stdout, "Editing"))
        for label in ("Startup", "Visible key p50", "Visible key p95", "Editing", "CPU", "Peak RSS", "Save"):
            self.assertIn("win", self.metric(result.stdout, label))
        self.assertIn("5/5", self.metric(result.stdout, "Startup"))

    def test_aggregate_gain_without_paired_majority_does_not_pass(self):
        data = report()
        for run in data["cases"]["tiny"]["runs"]:
            n = run["round"]
            if n:
                run["startup_ms"] = n * 10 + (1 if run["editor"] == "blood" else 0)
        by_round = {(r["editor"], r["round"]): r for r in data["cases"]["tiny"]["runs"]}
        by_round["rust", 1]["startup_ms"] = 100
        by_round["rust", 2]["startup_ms"] = 100
        # Aggregate medians are 50 for Rust and 31 for Blood, but only two Blood round wins.
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        row = self.metric(result.stdout, "Startup")
        self.assertIn("+38.0%", row)
        self.assertIn("2/5", row)
        self.assertIn("mixed", row)

    def test_pooled_nearest_rank_p95_and_separate_regression_and_near_tie(self):
        data = report()
        for run in data["cases"]["tiny"]["runs"]:
            if run["editor"] == "blood" and not run["warmup"]:
                run["key_latency_ms"] = [0.5, 0.5, 0.5, 2] if run["round"] != 5 else [0.5, 0.5, 0.5, 999]
                run["save_ms"] = 1.98
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("+50.0%", self.metric(result.stdout, "Visible key p50"))
        row = self.metric(result.stdout, "Visible key p95")
        self.assertIn("-100.0%", row)  # 19th of 20, not the 999 ms outlier
        self.assertIn("regression", row)
        self.assertIn("near tie", self.metric(result.stdout, "Save"))

    def test_margin_and_minimum_rounds_are_configurable(self):
        data = report(3)
        for run in data["cases"]["tiny"]["runs"]:
            if run["editor"] == "blood" and not run["warmup"]:
                run["save_ms"] = 1.98
        self.assert_invalid(data, "at least 5")
        self.assertEqual(self.run_audit(data, "--min-repeats", "3").returncode, 1)
        self.assertEqual(self.run_audit(data, "--min-repeats", "3", "--min-margin", "0.5").returncode, 0)
        self.assertEqual(self.run_audit(data, "--min-repeats", "2").returncode, 2)
        self.assertEqual(self.run_audit(data, "--min-margin", "nan").returncode, 2)

    def test_partial_or_absent_rss_has_no_win(self):
        for absent in (False, True):
            with self.subTest(absent=absent):
                data = report()
                last = data["cases"]["tiny"]["runs"][-1]
                if absent:
                    last["peak_rss_kib"] = None
                    last["vmhwm_samples_kib"] = dict.fromkeys(last["vmhwm_samples_kib"])
                else:
                    last["vmhwm_samples_kib"]["after_save"] = None
                result = self.run_audit(data)
                self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
                self.assertIn("unavailable", self.metric(result.stdout, "Peak RSS"))

    def test_bad_case_cannot_be_outweighed_by_another_workload(self):
        data = report()
        data["cases"]["slower"] = copy.deepcopy(data["cases"]["tiny"])
        for run in data["cases"]["slower"]["runs"]:
            if run["editor"] == "blood" and not run["warmup"]:
                run["startup_ms"] = 5
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("win", self.metric(result.stdout.split("slower:")[0], "Startup"))
        self.assertIn("regression", self.metric(result.stdout.split("slower:")[1], "Startup"))

    def test_workflow_partial_batch_and_reopen_startup(self):
        data = workflow_report()
        case = data["cases"]["tiny"]
        result = self.run_audit(data)  # Two full batches and one single put.
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("6/6 restored", result.stdout)
        self.assertIn("column 6", result.stdout)
        self.assertIn("row stride 2", result.stdout)
        row = self.metric(result.stdout, "Reopen startup")
        self.assertIn("+50.0%", row)
        self.assertIn("5/5 better", row)
        self.assertIn("win", row)

        missing_partial_batch = case["runs"][0]["batch_ms"].pop()
        self.assert_invalid(data, "batch_ms must contain 3")
        case["runs"][0]["batch_ms"].append(missing_partial_batch)

        case["batch_size"] = 24  # The only batch can be shorter than the requested size.
        for run in case["runs"]:
            run["batch_ms"] = [sum(run["batch_ms"])]
        self.assertEqual(self.run_audit(data).returncode, 0)
        case["runs"][0]["batch_ms"] = []
        self.assert_invalid(data, "batch_ms must contain 1")

    def test_reopen_startup_is_required_to_win(self):
        data = workflow_report()
        for run in data["cases"]["tiny"]["runs"]:
            if run["editor"] == "blood" and not run["warmup"]:
                run["reopened_undo"]["reopen_startup_ms"] = 16
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("regression", self.metric(result.stdout, "Reopen startup"))

    def test_no_op_in_either_editor_or_warmup_makes_only_that_case_unmatched(self):
        for number, editor in [(0, "rust"), (0, "blood"), (5, "rust"), (5, "blood")]:
            with self.subTest(round=number, editor=editor):
                data = workflow_report()
                case = data["cases"]["unmatched"] = copy.deepcopy(data["cases"]["tiny"])
                failed = next(run for run in case["runs"] if (run["round"], run["editor"]) == (number, editor))
                set_no_op(failed)
                result = self.run_audit(data)
                self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
                matched, unmatched = result.stdout.split("unmatched:")
                self.assertIn("win", self.metric(matched, "Reopen startup"))
                self.assertIn("UNMATCHED", unmatched)
                self.assertIn("timing comparisons skipped", unmatched)
                self.assertIn(f"{editor.capitalize()} 5/6 restored", unmatched)
                self.assertNotIn("Paired rounds / verdict", unmatched)
                self.assertNotIn("Reopen startup", unmatched)

    def test_agreeing_no_ops_are_not_verified_restoration(self):
        data = workflow_report()
        for run in data["cases"]["tiny"]["runs"]:
            set_no_op(run)
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("Rust 0/6 restored; Blood 0/6 restored", result.stdout)
        self.assertIn("UNMATCHED", result.stdout)
        self.assertNotIn("Visible key", result.stdout)

    def test_rejects_missing_or_malformed_workflow_metadata(self):
        for key in ("undo_check", "cpu_and_rss_scope"):
            with self.subTest(key=key):
                data = workflow_report()
                del data[key]
                self.assert_invalid(data, key)
        data = workflow_report()
        del data["undo_check"], data["cpu_and_rss_scope"]
        self.assert_invalid(data, "workflow metadata")
        for key, bad in [("filename", "../routes.lua"), ("row_stride", True), ("row_stride", 3),
                         ("edit_column", 0), ("edit_column", 99), ("transactions", 5), ("typed_keys", "~λxy")]:
            with self.subTest(key=key, bad=bad):
                data = workflow_report()
                data["cases"]["tiny"][key] = bad
                self.assert_invalid(data, key)
        data = workflow_report()
        del data["cases"]["tiny"]["edit_column"]
        self.assert_invalid(data, "edit_column")

    def test_rejects_missing_or_malformed_reopen_evidence_even_in_warmups(self):
        for change, message in [(None, "reopened_undo"), ({"reopened_undo": None}, "reopened_undo"),
                                ({"saved_bytes_verified": 108}, "saved_bytes_verified")]:
            with self.subTest(change=change):
                data = workflow_report()
                run = data["cases"]["tiny"]["runs"][0]
                if change is None:
                    del run["reopened_undo"]
                else:
                    run.update(change)
                self.assert_invalid(data, message)
        for field, value in [("outcome", "unknown"), ("reopen_startup_ms", False),
                             ("after_undo_save_bytes_verified", 109), ("after_undo_save_sha256", "bad hash"),
                             ("after_undo_save_sha256", "3" * 64)]:
            with self.subTest(field=field, value=value):
                data = workflow_report()
                data["cases"]["tiny"]["runs"][0]["reopened_undo"][field] = value
                self.assert_invalid(data, field)

    def test_missing_or_inconsistent_evidence_overrides_unmatched_no_op(self):
        for field, value in [("reopen_startup_ms", None), ("after_undo_save_bytes_verified", 108),
                             ("after_undo_save_sha256", "1" * 64)]:
            with self.subTest(field=field):
                data = workflow_report()
                failed = data["cases"]["tiny"]["runs"][0]
                set_no_op(failed)
                failed["reopened_undo"][field] = value
                self.assert_invalid(data, field)

    def test_large_file_uses_one_scalar_key_sample_per_measured_pair(self):
        data = files_report()
        runs = data["cases"]["plain-8m"]["runs"]
        for run in runs:
            if run["editor"] == "blood" and run["round"] == 5:
                run["key_latency_ms"] = 999  # One slow pair does not define a median (or a claimed tail).
        runs.reverse()
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("records.txt", result.stdout)
        self.assertIn("8388608 bytes", result.stdout)
        self.assertIn("Rust 6/6 restored; Blood 6/6 restored", result.stdout)
        for label in ("Startup", "Visible key median", "CPU", "Peak RSS", "Save", "Reopen startup"):
            self.assertIn("win", self.metric(result.stdout, label))
        key = self.metric(result.stdout, "Visible key median")
        self.assertIn("+50.0%", key)
        self.assertIn("4/5 better, 1/5 worse", key)
        for label in ("p50", "p95", "Editing", "ops/s"):
            self.assertNotIn(label, result.stdout)

    def test_large_file_v2_preserves_drops_and_checks_the_maximum(self):
        data = files_report()
        data["schema_version"] = 2
        self.assert_invalid(data, "rss_scope")
        data["workload"]["rss_scope"] = "maximum sampled Linux VmHWM through saved frame; null if incomplete"
        run = data["cases"]["plain-8m"]["runs"][2]
        run["vmhwm_samples_kib"]["after_edit"] = run["peak_rss_kib"] + 1
        self.assert_invalid(data, "peak_rss_kib disagrees")
        run["peak_rss_kib"] += 1
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("decreases including warmups", result.stdout)
        run["vmhwm_samples_kib"]["startup"] = None
        self.assert_invalid(data, "peak_rss_kib disagrees")
        run["peak_rss_kib"] = None
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("unavailable", self.metric(result.stdout, "Peak RSS"))

    def test_large_file_regression_and_incomplete_rss_prevent_pass(self):
        data = files_report(3)
        self.assert_invalid(data, "at least 5")
        for run in data["cases"]["plain-8m"]["runs"]:
            if run["editor"] == "blood" and not run["warmup"]:
                run["reopened_undo"]["reopen_startup_ms"] = 12
                run["vmhwm_samples_kib"]["after_save"] = None
                run["peak_rss_kib"] = None
        result = self.run_audit(data, "--min-repeats", "3")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("regression", self.metric(result.stdout, "Reopen startup"))
        self.assertIn("unavailable", self.metric(result.stdout, "Peak RSS"))

    def test_large_file_persistence_gaps_in_either_editor_even_in_warmup(self):
        for editor in ("rust", "blood"):
            for round_number in (0, 5):
                for gap in ("no-op", "other sidecar", "initial warning", "reopened warning"):
                    with self.subTest(editor=editor, round=round_number, gap=gap):
                        data = files_report()
                        case = data["cases"]["unmatched"] = copy.deepcopy(data["cases"]["plain-8m"])
                        run = next(r for r in case["runs"] if (r["editor"], r["round"]) == (editor, round_number))
                        if gap == "no-op":
                            run["reopened_undo"]["outcome"] = "no-op"
                        elif gap == "other sidecar":
                            sidecars = run["undo_sidecar_sizes_bytes"]
                            sidecars["undo/*.json"], sidecars["undo-blood-v1/*.bin"] = (
                                sidecars["undo-blood-v1/*.bin"], sidecars["undo/*.json"])
                        else:
                            evidence = run if gap == "initial warning" else run["reopened_undo"]
                            evidence["history_warning_visible_at_save"] = True
                        result = self.run_audit(data)
                        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
                        matched, unmatched = result.stdout.split("unmatched:")
                        self.assertIn("win", self.metric(matched, "Reopen startup"))
                        self.assertIn("UNMATCHED", unmatched)
                        self.assertNotIn("Paired rounds / verdict", unmatched)
                        if gap == "no-op":
                            self.assertIn(f"{editor.capitalize()} 5/6 restored", unmatched)
                        elif gap == "other sidecar":
                            self.assertIn("1 missing recognized sidecar", unmatched)
                        else:
                            self.assertIn("1 run(s) with visible write warning", unmatched)

    def test_large_file_requires_reopened_evidence_including_older_reports(self):
        data = files_report()
        for run in data["cases"]["plain-8m"]["runs"]:
            del run["reopened_undo"]
        self.assert_invalid(data, "reopened_undo")
        for field in ("history_warning_visible_at_save", "after_undo_save_bytes_verified", "outcome"):
            with self.subTest(field=field):
                data = files_report()
                del data["cases"]["plain-8m"]["runs"][0]["reopened_undo"][field]
                self.assert_invalid(data, field)

    def test_large_file_validates_all_evidence_even_after_a_persistence_gap(self):
        data = files_report()
        runs = data["cases"]["plain-8m"]["runs"]
        runs[0]["undo_sidecar_sizes_bytes"].clear()
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
        self.assertIn("1 missing recognized sidecar", result.stdout)
        runs[-1]["reopened_undo"].update(outcome="no-op", after_undo_save_bytes_verified=1)
        self.assert_invalid(data, "after_undo_save_bytes_verified")

    def test_large_file_rejects_bad_metadata_and_mismatched_round_evidence(self):
        for location, changes in {
            "report": [("workload", []), ("undo_check", "workflow")],
            "case": [("size_bytes", True), ("size_bytes", 8 * 1024**2 + 1), ("file", "../records.txt"),
                     ("initial_sha256", "0" * 63), ("saved_sha256", "not sha"), ("saved_sha256", "0" * 64),
                     ("edit_operations", 1)],
            "run": [("key_latency_ms", [1]), ("save_ms", 0), ("cpu_total_ms", 1),
                    ("history_warning_visible_at_save", 0), ("saved_bytes_verified", 1), ("peak_rss_kib", 1),
                    ("undo_sidecar_sizes_bytes", {"undo/*.json": [True]})],
            "reopened": [("reopen_startup_ms", False), ("history_warning_visible_at_save", None),
                         ("outcome", "unknown"), ("after_undo_save_bytes_verified", 1)],
        }.items():
            for field, value in changes:
                with self.subTest(location=location, field=field, value=value):
                    data = files_report()
                    case = data["cases"]["plain-8m"]
                    run = case["runs"][0]
                    target = {"report": data, "case": case, "run": run, "reopened": run["reopened_undo"]}[location]
                    target[field] = value
                    message = {"undo_check": "workflow", "edit_operations": "metadata"}.get(field, field)
                    if field == "size_bytes" and type(value) is int:
                        message = "saved_bytes_verified"
                    self.assert_invalid(data, message)
        data = files_report()
        data["workload"]["undo"] = " "
        self.assert_invalid(data, "workload.undo")
        del data["workload"]
        self.assert_invalid(data, "workload")
        data = files_report()
        warmup = data["cases"]["plain-8m"]["runs"][0]
        warmup["vmhwm_samples_kib"]["after_edit"] = warmup["peak_rss_kib"] + 1
        self.assert_invalid(data, "VmHWM samples must not decrease")

    def assert_invalid(self, data, message):
        result = self.run_audit(data)
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        self.assertIn(message, result.stderr)
        self.assertNotIn("win", result.stdout)

    def test_rejects_bad_reports(self):
        self.assert_invalid("not json", "Expecting value")
        self.assert_invalid('{"cases": {}, "cases": {}}', "duplicate JSON key")
        self.assert_invalid({**report(), "schema_version": True}, "schema_version")
        self.assert_invalid({**report(), "cases": {}}, "cases")
        data = report()
        del data["binaries"]["rust"]
        self.assert_invalid(data, "both rust and blood")

    def test_rejects_missing_duplicate_or_mislabeled_rounds(self):
        for change, message in [(None, "expected 12 runs"), ({"round": 0}, "wrong warmup flag"),
                                ({"round": 2, "editor": "rust"}, "duplicate round"),
                                ({"editor": "other"}, "unknown editor")]:
            with self.subTest(change=change):
                data = report()
                runs = data["cases"]["tiny"]["runs"]
                if change is None:
                    runs.pop()
                else:
                    runs[-1].update(change)
                self.assert_invalid(data, message)

    def test_rejects_mismatched_sizes_work_and_incomplete_samples(self):
        case_changes = [({"initial_bytes": 101}, "saved_bytes_verified"),
                        ({"batch_size": 3}, "batch_size"),
                        ({"batch_size": 1}, "batch_ms"),
                        ({"edit_operations": 2}, "saved_bytes_verified")]
        run_changes = [({"saved_bytes_verified": 112}, "saved_bytes_verified"),
                       ({"edit_ops_per_s": 1}, "edit_ops_per_s"),
                       ({"key_latency_ms": [1, 2]}, "key_latency_ms"),
                       ({"batch_ms": [1, -2]}, "batch_ms"),
                       ({"batch_ms": [900, 900]}, "batch_ms exceeds"),
                       ({"startup_ms": True}, "startup_ms"),
                       ({"save_ms": float("nan")}, "non-finite"),
                       ({"cpu_total_ms": None}, "cpu_total_ms"),
                       ({"peak_rss_kib": 1}, "peak_rss_kib")]
        for changes, location in [(case_changes, "case"), (run_changes, "run")]:
            for change, message in changes:
                with self.subTest(location=location, change=change):
                    data = report()
                    case = data["cases"]["tiny"]
                    (case if location == "case" else case["runs"][-1]).update(change)
                    self.assert_invalid(data, message)


if __name__ == "__main__":
    unittest.main()
