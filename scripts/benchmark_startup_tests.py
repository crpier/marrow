#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Check the startup probe with deterministic timestamps and synthetic PTY frames."""

from collections import deque
import os
import tty
import unittest
from unittest.mock import patch

import benchmark_startup as startup
from pty_screen import screen_and_stream


SAMPLE = startup.fixture('lua', 48)
TEXT = (b'\x1b[?1049h\x1b[1;1H1   -- Dispatch routing policies\x1b[2;1H   1 local routes = {'
        b'\x1b[24;1H NORMAL routes.lua')
SHOW = b'\x1b[?25h\x1b[1;5H'
COLOR = b'\x1b[2;6H\x1b[31mlocal\x1b[m' + SHOW
EDIT = b'\x1b[1;5HX\x1b[24;19H[+]' + SHOW


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.pty = pty = startup.Probe.__new__(startup.Probe)
        master, pty.slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, pty.slave)
        tty.setraw(pty.slave)
        pty.screen, pty.stream = screen_and_stream(104, 24)
        pty.filename = SAMPLE.filename
        pty.started = 0
        pty.sent = None
        pty.wire = bytearray()
        pty.tail = b''
        pty.samples = []

    def test_exact_legacy_fixture_and_no_plain_style_oracle(self):
        self.assertEqual(SAMPLE.data, startup.workflows.lua().bytes_after())
        self.assertIsNone(startup.fixture('txt', 48).probe)
        for language in startup.SOURCES:
            self.assertGreaterEqual(len(startup.fixture(language, 256).data), 256 << 10)

    def test_delayed_style_and_split_cursor_use_receipt_not_replay_time(self):
        self.pty.packets = deque([(0.001, TEXT + SHOW[:5]), (0.002, SHOW[5:]), (0.009, COLOR)])
        result = startup.inspect(self.pty, SAMPLE)
        self.assertEqual(result['paint_ms'], 2)
        self.assertEqual(result['styled_ms'], 9)
        self.assertEqual(result['paint_bytes'], len(TEXT + SHOW))
        self.assertEqual(result['styled_sgr'], 2)

    def test_first_styled_frame_and_missing_tool_notice(self):
        frame = TEXT + b'\x1b[2;44H' + '┌──┐'.encode() + COLOR[:-len(SHOW)] + b'\x1b[1;5H\x1b[?25h'
        self.pty.packets = deque([(0.003, frame)])
        result = startup.inspect(self.pty, SAMPLE)
        self.assertEqual(result['paint_ms'], result['styled_ms'])
        self.assertEqual(result['styled_ms'], 3)

    def test_synchronized_output_waits_for_the_end_marker(self):
        self.pty.packets = deque([(0.001, TEXT + b'\x1b[?2026h' + SHOW), (0.004, b'\x1b[?2026l')])
        self.assertEqual(startup.inspect(self.pty, SAMPLE)['paint_ms'], 4)

    def test_notice_cannot_mask_a_missing_declaration(self):
        partial = TEXT.replace(b'routes = {', '┌──┐'.encode())
        self.pty.packets = deque([(0.002, partial + SHOW)])
        with self.assertRaises(RuntimeError):
            startup.inspect(self.pty, SAMPLE)

    def test_interactive_requires_visible_replacement_and_dirty_status(self):
        self.pty.sent = 0.003
        self.pty.packets = deque([(0.002, TEXT + SHOW), (0.004, b'\x1b[1;5HX' + SHOW), (0.005, EDIT)])
        result = startup.inspect(self.pty, SAMPLE)
        self.assertEqual(result['interactive_ms'], 5)
        self.assertAlmostEqual(result['edit_response_ms'], 2)

    def test_never_accept_an_edit_without_a_pre_input_frame(self):
        self.pty.sent = 0.001
        self.pty.packets = deque([(0.002, TEXT + SHOW), (0.003, EDIT)])
        with self.assertRaises(RuntimeError):
            startup.inspect(self.pty, SAMPLE)

    def test_capture_does_not_feed_emulator_and_sends_only_once(self):
        self.pty.master = 0
        self.pty.deadline = 2
        with patch.object(startup.time, 'perf_counter', return_value=1), \
             patch.object(startup.select, 'select', side_effect=[([0], [], [])] * 3 + [([], [], [])]), \
             patch.object(startup.os, 'read', side_effect=[TEXT + SHOW[:3], SHOW[3:], EDIT]), \
             patch.object(self.pty, 'send', return_value=1.001) as send, \
             patch.object(self.pty.stream, 'feed') as feed:
            packets, sent = startup.capture(self.pty, True, 80)
        feed.assert_not_called()
        send.assert_called_once_with(b'rX')
        self.assertEqual(sent, 1.001)
        self.assertEqual(len(packets), 3)

    def test_summary_does_not_hide_unobserved_style(self):
        result = startup.summary([{'paint_ms': 2, 'styled_ms': 4}, {'paint_ms': 4, 'styled_ms': None}])
        self.assertIsNone(result['styled_ms'])
        self.assertEqual(result['paint_ms'], 3)


if __name__ == '__main__':
    unittest.main()
