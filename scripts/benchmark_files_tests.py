#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Focused tests for the large-file fixture and reopened-undo verdict."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import benchmark_files as files


class FixtureTests(unittest.TestCase):
    def test_configured_sizes_and_edit_with_bounded_blocks(self):
        self.assertEqual(list(files.CASES.values()), [8388608, 67108864, 67117057])
        for size in files.CASES.values():
            with self.subTest(size=size):
                fixture = files.Fixture(size)
                original, saved = fixture.blocks(), fixture.blocks(saved=True)
                first, edited = next(original), next(saved)
                self.assertEqual(first[:1], b"a")
                self.assertEqual(edited[:1], b"X")
                self.assertEqual(first[1:], edited[1:])
                self.assertEqual(first.splitlines()[1], files.record(1).rstrip(b"\n"))
                total, last = len(first), first
                for before, after in zip(original, saved):
                    self.assertLess(len(before), 128 << 10)
                    self.assertEqual(before, after)
                    total += len(before)
                    last = before
                self.assertEqual(total, size)
                self.assertTrue(last.endswith(b"\n"))
                self.assertIsNone(next(saved, None))

    def test_saved_verifier_rejects_lost_edit_late_corruption_and_wrong_size(self):
        size = len(files.BLOCK) + 71
        fixture = files.Fixture(size)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.txt"
            fixture.write(path)
            with self.assertRaisesRegex(RuntimeError, r"at offset 0$"):
                fixture.verify_saved(path)
            with path.open("r+b") as output:
                output.write(b"X")
            self.assertEqual(fixture.verify_saved(path), size)

            with path.open("ab") as output:
                output.write(b"!")
            with self.assertRaisesRegex(RuntimeError, rf"trailing bytes at offset {size}$"):
                fixture.verify_saved(path)
            with path.open("r+b") as output:
                output.truncate(size - 1)
            with self.assertRaisesRegex(RuntimeError, rf"at offset {size - 1}$"):
                fixture.verify_saved(path)
            with path.open("ab") as output:
                output.write(b"!")
            with self.assertRaisesRegex(RuntimeError, rf"at offset {size - 1}$"):
                fixture.verify_saved(path)

    def test_restored_oracle_checks_the_edit_and_bytes_in_later_chunks(self):
        fixture = files.Fixture(len(files.BLOCK) + 71)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.txt"
            fixture.write(path)
            self.assertEqual(fixture.verify_saved(path, edited=False), fixture.size_bytes)
            offset = len(files.BLOCK) + 20
            with path.open("r+b") as output:
                output.write(files.REPLACEMENT)
                output.seek(offset)
                output.write(b"!")
            with self.assertRaisesRegex(RuntimeError, r"at offset 0$"):
                fixture.verify_saved(path, edited=False)
            with path.open("r+b") as output:
                output.write(b"a")
            with self.assertRaisesRegex(RuntimeError, rf"at offset {offset}$"):
                fixture.verify_saved(path, edited=False)


class ReopenTests(unittest.TestCase):
    def test_sidecar_discovery_preserves_rust_and_pre_rename_blood_baselines(self):
        cases = (
            ("den/undo/rust.json", 8),
            ("den/undo-blood-v1/old.bin", 12),
            ("marrow/undo-blood-v1/new.bin", 20),
            ("marrow/undo/not-rust.json", 32),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path, size in cases:
                sidecar = root / path
                sidecar.parent.mkdir(parents=True, exist_ok=True)
                sidecar.write_bytes(b"x" * size)
            self.assertEqual(files.undo_sidecars(root), {"undo/*.json": [8], "undo-blood-v1/*.bin": [12, 20]})

    def test_trial_reopens_with_same_file_and_private_state_even_without_sidecar(self):
        fixture = files.Fixture(len(files.BLOCK))
        initial, reopened = MagicMock(), MagicMock()
        initial.__enter__.return_value = initial
        reopened.__enter__.return_value = reopened
        binary = Path("editor")

        def measure(marrow):
            self.assertIs(marrow, initial)
            work = pty.call_args.args[1]
            with (work / files.bench.FILE).open("r+b") as output:
                output.write(files.REPLACEMENT)
            return {"startup_ms": 19}

        def check(marrow, path, used_fixture):
            self.assertIs(marrow, reopened)
            self.assertIs(used_fixture, fixture)
            self.assertEqual(path, pty.call_args.args[1] / files.bench.FILE)
            initial.__exit__.assert_called_once()
            self.assertEqual(pty.call_args_list[0], pty.call_args_list[1])
            return {"outcome": "no-op"}

        with (tempfile.TemporaryDirectory() as directory,
              patch.object(files.bench, "Pty", side_effect=[initial, reopened]) as pty,
              patch.object(files, "measure", side_effect=measure),
              patch.object(files, "check_reopened_undo", side_effect=check) as undo):
            result = files.run_trial(binary, fixture, 3, Path(directory))
        undo.assert_called_once()
        self.assertEqual(result["startup_ms"], 19)
        self.assertEqual(result["saved_bytes_verified"], fixture.size_bytes)
        self.assertFalse(any(result["undo_sidecar_sizes_bytes"].values()))
        self.assertEqual(result["reopened_undo"]["outcome"], "no-op")

    def test_prompt_completion_requires_the_prompt_caret_not_a_suggestion(self):
        marrow = MagicMock()
        marrow.screen.cursor = SimpleNamespace(x=6, y=4, hidden=False)
        marrow.row.side_effect = {4: "   │:w  │", 5: "   │:write  │", files.bench.ROWS - 1: " COMMAND records.txt"}.get
        self.assertTrue(files.command_frame(marrow, ":w"))
        marrow.screen.cursor.x = 5
        self.assertFalse(files.command_frame(marrow, ":w"))
        marrow.screen.cursor.x = 6
        marrow.screen.cursor.hidden = True
        self.assertFalse(files.command_frame(marrow, ":w"))


class VerdictTests(unittest.TestCase):
    options = SimpleNamespace(repeats=1, timeout=1, temp_dir=None)
    binaries = {"baseline": "one", "candidate": "two"}

    def trial(self, outcome="restored", sidecar=True, warning=False):
        return {**dict.fromkeys(files.METRICS, 2), "undo_sidecar_sizes_bytes": {"known": [100] if sidecar else []},
                "history_warning_visible_at_save": False, "reopened_undo": {"outcome": outcome,
                                                                           "history_warning_visible_at_save": warning}}

    def report(self, candidate_warmup):
        output = io.StringIO()
        with (redirect_stdout(output), patch.object(files, "run_trial", side_effect=[self.trial(), candidate_warmup,
                                                                                     self.trial(), self.trial()])):
            result = files.report_case("plain-8m", self.options, self.binaries)
        return result, output.getvalue()

    def test_gap_is_reported_even_if_only_in_warmup(self):
        for trial, count_key, visible in (
                (self.trial(outcome="no-op"), "undo_no_ops", "1 no-op"),
                (self.trial(sidecar=False), "undo_sidecar_missing", "1 missing recognized sidecar"),
                (self.trial(warning=True), "undo_write_warning_runs", "1 run(s) with visible write warning")):
            with self.subTest(count=count_key):
                result, output = self.report(trial)
                candidate = result["summary"]["candidate"]
                self.assertEqual(candidate[count_key], 1)
                self.assertEqual(candidate["runs_with_undo_sidecar"], 1)  # legacy measured-only count
                self.assertEqual(candidate["startup_ms"], 2)
                self.assertIn("undo persistence gap", result["comparison"])
                self.assertIn(visible, output)

    def test_verified_restoration_on_both_variants_allows_comparison(self):
        result, output = self.report(self.trial())
        self.assertEqual(result["summary"]["candidate"]["undo_restored"], 2)
        self.assertIn("matched edit/save workload with verified reopened undo", result["comparison"])
        self.assertIn("candidate 2/2 restored", output)

    def test_timeout_is_an_error_not_an_undo_no_op(self):
        with patch.object(files, "run_trial", side_effect=RuntimeError("did not observe post-undo document and caret")):
            with self.assertRaisesRegex(RuntimeError, r"plain-8m/baseline round 0: did not observe post-undo"):
                files.report_case("plain-8m", self.options, self.binaries)


if __name__ == "__main__":
    unittest.main()
