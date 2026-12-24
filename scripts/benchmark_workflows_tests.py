#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Focused checks of the workflow fixtures and independent byte oracles."""

import unittest

import benchmark as bench
import benchmark_workflows as workflows


class WorkloadTests(unittest.TestCase):
    def test_long_workload_reproduces_baseline_bytes_and_transactions(self):
        fixture = workflows.CASES["plain-1m-193"]()
        baseline = bench.Fixture.generate(1 << 20, False)
        self.assertEqual(fixture.bytes_after(), baseline.original())
        self.assertEqual(fixture.bytes_after(193), baseline.expected())
        self.assertEqual(fixture.transactions, 193)

    def test_short_workload_changes_exactly_32_rows(self):
        fixture = workflows.CASES["plain-1m-32"]()
        self.assertEqual(fixture.transactions, 32)
        original = fixture.bytes_after().splitlines()
        saved = fixture.bytes_after(32).splitlines()
        undone = fixture.bytes_after(31).splitlines()
        changed = [i for i, (a, b) in enumerate(zip(original, saved)) if a != b]
        self.assertEqual(changed, list(range(fixture.anchor, fixture.anchor + 32)))
        self.assertEqual(undone[changed[-1]], original[changed[-1]])
        self.assertEqual(undone[:changed[-1]], saved[:changed[-1]])
        self.assertEqual(undone[changed[-1] + 1:], saved[changed[-1] + 1:])

    def test_lua_fixture_alters_only_comment_bodies(self):
        fixture = workflows.CASES["lua-48k"]()
        original, saved = fixture.bytes_after(), fixture.bytes_after(fixture.transactions)
        self.assertGreaterEqual(len(original), 48 << 10)
        self.assertLess(len(original) - (48 << 10), 150)
        self.assertEqual(fixture.filename, "routes.lua")
        self.assertIn(b'local routes = {\n', original)
        self.assertTrue(saved.endswith(b'}\nreturn routes\n'))
        before, after = original.splitlines(), saved.splitlines()
        self.assertEqual(len(before), len(after))
        changed = [(a, b) for a, b in zip(before, after) if a != b]
        self.assertEqual(len(changed), fixture.transactions)
        for a, b in changed:
            self.assertTrue(a.startswith(b"  -- "))
            self.assertTrue(b.startswith(b"  -- "))
            self.assertLess(len(b) + 8, bench.COLS)
            self.assertEqual(a.partition(b"policy note")[2], b.partition(b"policy note")[2])
            self.assertIn(b"policy note", b)


if __name__ == "__main__":
    unittest.main()
