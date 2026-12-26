#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Focused tests for the benchmark's fixture, screen oracle and statistics."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from wcwidth import wcswidth

import benchmark as bench
from pty_screen import screen_and_stream


class FixtureTests(unittest.TestCase):
    def test_exact_edits_and_sizes(self):
        for name, (minimum, use_unicode) in bench.CASES.items():
            with self.subTest(case=name):
                fixture = bench.Fixture.generate(minimum, use_unicode)
                original = fixture.original()
                expected = fixture.expected()
                self.assertGreaterEqual(len(original), minimum)
                self.assertLess(len(original) - minimum, 128)
                self.assertEqual(original, bench.Fixture.generate(minimum, use_unicode).original())
                old, new = original.splitlines(), expected.splitlines()
                self.assertEqual(len(old), len(new))
                changed = [i for i, (a, b) in enumerate(zip(old, new)) if a != b]
                self.assertEqual(changed, list(range(fixture.anchor, fixture.anchor + bench.OPS + 1)))
                self.assertEqual(new[fixture.anchor], fixture.keys.encode() + old[fixture.anchor])
                for i in changed[1:]:
                    self.assertEqual(new[i], fixture.keys[0].encode() + old[i])
                self.assertLess(max(wcswidth(line.decode()) for line in new) + 8, bench.COLS)
                if use_unicode:
                    self.assertIn("e\u0301".encode(), expected)
                    self.assertIn("界".encode(), expected)

    def test_disk_oracle_rejects_lost_edit_or_normalized_unicode(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / bench.FILE
            expected = "§record e\u0301té\n".encode()
            path.write_bytes(expected)
            bench.verify_bytes(path, expected)
            path.write_bytes("§record été\n".encode())
            with self.assertRaisesRegex(RuntimeError, "saved bytes differ at offset"):
                bench.verify_bytes(path, expected)
            path.write_bytes("record e\u0301té\n".encode())
            with self.assertRaisesRegex(RuntimeError, "at offset 0"):
                bench.verify_bytes(path, expected)


class FrameTests(unittest.TestCase):
    def setUp(self):
        # Exercise the same emulator and oracle without launching a binary.
        self.pty = object.__new__(bench.Pty)
        self.pty.screen, self.pty.stream = screen_and_stream(bench.COLS, bench.ROWS)
        self.pty.tail = b""
        self.pty.eof = False
        self.pty.send = Mock(return_value=1.0)
        self.pty.remaining = Mock(return_value=1.0)

    def feed(self, output):
        self.pty.stream.feed(output.encode())

    def test_status_and_inactive_document_text_are_not_enough(self):
        self.feed(f"\x1b[{bench.ROWS};1H INSERT {bench.FILE} [+]\x1b[1;1H")
        self.assertFalse(self.pty.frame("§record e\u0301té 界", "INSERT", True, 1))
        self.feed("1    §record e\u0301té 界\x1b[2;7H")
        self.assertFalse(self.pty.frame("§record e\u0301té 界", "INSERT", True, 1))
        self.feed("\x1b[1;7H")
        self.assertTrue(self.pty.frame("§record e\u0301té 界", "INSERT", True, 1))
        self.assertFalse(self.pty.frame("§§record e\u0301té 界", "INSERT", True, 1))
        self.assertFalse(self.pty.frame("§record e\u0301té 界", "INSERT", False, 1))

    def test_retained_redraw_at_middle_insert(self):
        # Captured plain-48k jump: SD makes row 18 the base for the partial
        # repaint of row 19. Keep just those source rows and the caret delta.
        text = "record 00456 | east dispatch desk | returned to sender"
        corrupt = "record 00456 | north loading bay | helturned to sender"
        for scroll, expected in (("", corrupt), ("\x1b[1;23r\x1b[T\x1b[r", text)):
            with self.subTest(scroll=bool(scroll)):
                self.feed("\x1bc\x1b[18;1H 17 record 00018 | east dispatch desk | ready for routing"
                          "\x1b[19;1H 18 record 00019 | north loading bay | held for inventory")
                self.feed(f"\x1b[24;1H{' NORMAL ' + bench.FILE:<101}1:1")
                self.feed(scroll + "\x1b[19;1H\x1b[38;2;183;189;248m456\x1b[10C"
                          "\x1b[38;2;202;211;245m456\x1b[26Cturned to sender"
                          "\x1b[24;1H\x1b[2G\x1b[48;2;30;32;48mINSERT\x1b[92C456\x1b[19;5H")
                self.assertEqual(self.pty.row(18), f"456 {expected}")
                self.assertEqual(self.pty.frame(text, "INSERT", False, 0), bool(scroll))

    def test_scroll_moves_only_rows_within_margins(self):
        self.feed("\x1b[1;1Hfirst\x1b[17;1Hlast retained\x1b[18;1Hdiscarded\x1b[24;1Hstatus"
                  "\x1b[1;23r\x1b[8;5H\x1b[6")
        self.feed("T")  # The CSI can be split across reads.
        self.assertEqual((self.pty.row(0), self.pty.row(5), self.pty.row(6), self.pty.row(22)),
                         ("", "", "first", "last retained"))
        self.feed("\x1b[S")
        self.assertEqual((self.pty.row(5), self.pty.row(21), self.pty.row(22), self.pty.row(23)),
                         ("first", "last retained", "", "status"))
        cursor = self.pty.screen.cursor
        self.assertEqual((cursor.x, cursor.y), (4, 7))

    def test_waits_for_matching_chunk_and_sync_end(self):
        chunks = iter([(1.01, f"\x1b[{bench.ROWS};1H INSERT {bench.FILE} [+]\x1b[1;1H"),
                       (1.02, "\x1b[?2026h1 §record\x1b[1;4H"), (1.03, "\x1b[?2026l")])

        def read(_):
            stamp, chunk = next(chunks)
            self.feed(chunk)
            return stamp

        self.pty.read = read
        match = lambda: self.pty.frame("§record", "INSERT", True, 1)
        self.assertEqual(self.pty.step("§".encode(), match, "typed glyph"), (1.0, 1.03))
        self.pty.send.assert_called_once_with("§".encode())
        with self.assertRaisesRegex(RuntimeError, "stale checkpoint"):
            self.pty.step("§".encode(), match, "typed glyph")
        self.pty.send.assert_called_once()


class SummaryTests(unittest.TestCase):
    def test_pooled_nearest_rank_p95_and_missing_peak(self):
        values = {"startup_ms": 4, "edit_ops_per_s": 30, "edit_pty_output_bytes": 600, "save_ms": 3,
                  "quit_ms": 2, "cpu_total_ms": 20, "peak_rss_kib": 1024}
        aggregate = bench.summarize([{**values, "key_latency_ms": list(range(1, 21))},
                                     {**values, "startup_ms": 8, "peak_rss_kib": None, "key_latency_ms": [100]}])
        self.assertEqual(aggregate["key_latency_count"], 21)
        self.assertEqual(aggregate["key_latency_median_ms"], 11)
        self.assertEqual(aggregate["key_latency_p95_ms"], 20)
        self.assertEqual(aggregate["startup_ms"], 6)
        self.assertIsNone(aggregate["peak_rss_kib"])


if __name__ == "__main__":
    unittest.main()
