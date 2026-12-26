#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Timestamp PTY reads before emulation. Independent of benchmark_compare.py."""

import argparse
from collections import deque
from dataclasses import dataclass
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import re
import select
from statistics import median
import tempfile
import time

import benchmark as bench
import benchmark_workflows as workflows


@dataclass(frozen=True)
class Sample:
    filename: str
    data: bytes
    # Two source cells whose foreground colors should differ, NOT gutter cells.
    probe: tuple[tuple[int, int], tuple[int, int]] | None


# A header/comment followed by a declaration, or a heading and prose.
SOURCES = {
    'lua': ('-- Dispatch routing policies', 'local routes = {', '  { depot = "north", enabled = true },', '}', 6),
    'blood': ('// Dispatch routing policies', 'pub fn dispatch() -> u64 {', '    // Route to the north depot.', '    0\n}', 7),
    'rs': ('// Dispatch routing policies', 'fn dispatch() {', '    // Route to the north depot.', '}', 3),
    'py': ('# Dispatch routing policies', 'def dispatch():', '    # Route to the north depot.', '    pass', 4),
    'ts': ('// Dispatch routing policies', 'function dispatch() {', '    // Route to the north depot.', '}', 9),
    'md': ('# Dispatch routing policies', 'Routes by depot.', 'Route to the north depot.', '', None),
    'txt': ('Dispatch routing policies', 'Routes by depot.', 'Route to the north depot.', '', None),
}


def fixture(language, kib):
    title, declaration, row, end, column = SOURCES[language]
    if language == 'lua' and kib == 48:
        data = workflows.lua().bytes_after()
    else:
        head = title + '\n' + declaration + '\n'
        count = ceil((kib * 1024 - len(head) - len(end) - 1) / (len(row) + 1))
        data = (head + (row + '\n') * count + end + '\n').encode()
    probe = ((1, 0), (1, column)) if column else ((0, 2), (1, 0)) if language == 'md' else None
    return Sample('routes.' + language, data, probe)


# These two renderers finish in opposite orders: CUP then show, or show then CUP.
PAINT = re.compile(rb'\x1b\[[0-9]+;[0-9]+H\x1b\[\?25h|\x1b\[\?25h\x1b\[[0-9]+;[0-9]+H')
SGR = re.compile(rb'\x1b\[[0-9;:]*m')


def capture(pty, edit, settle_ms):
    """No screen parsing, sleeps, disk I/O or terminal replies on the timed path."""
    packets = deque()
    sent = end = None
    suffix = b''
    size = 0
    while True:
        remaining = (end or pty.deadline) - time.perf_counter()
        if remaining <= 0 or not select.select([pty.master], [], [], remaining)[0]:
            break
        data = os.read(pty.master, 65536)
        stamp = time.perf_counter()
        size += len(data)
        if not data or size > 4 * 1024 * 1024:
            raise RuntimeError('PTY closed or startup output exceeded 4 MiB')
        packets.append((stamp, data))
        if end is None:
            # Both editors show the cursor at the first paint. Check that the
            # pre-input packets really included a ready frame on replay below.
            suffix += data
            if PAINT.search(suffix):
                if edit:
                    sent = pty.send(b'rX')
                end = stamp + settle_ms / 1000
            suffix = suffix[-32:]
    if end is None:
        raise RuntimeError('no cursor-show sequence in startup capture')
    return packets, sent


class Probe(workflows.WorkflowPty):
    """Replay captured reads with their original arrival stamps, then resume live I/O."""
    def document_row(self, y, text):
        # With the isolated tool PATH, Rust may show a missing-server notice on
        # the right. Only allow the box after the entire expected declaration.
        if y == 1:
            row = self.row(y)
            gutter = bench.GUTTER.match(row)
            if gutter and row[gutter.end():].split('┌', 1)[0].rstrip() == text:
                return gutter.end()
        return super().document_row(y, text)

    def record(self, edit, settle_ms):
        self.packets, self.sent = capture(self, edit, settle_ms)
        self.wire = bytearray()
        self.samples = [(workflows.ms(self.started, stamp), len(chunk)) for stamp, chunk in self.packets]

    def replay(self):
        stamp, chunk = self.packets.popleft()
        self.wire.extend(chunk)
        self.stream.feed(chunk)
        return stamp

    def read(self, timeout):
        if self.packets:
            return self.replay()
        return super().read(timeout)


def inspect(pty, sample):
    first, second = (row.decode() for row in sample.data.split(b'\n', 2)[:2])
    result = {'packets_ms_bytes': pty.samples, 'styled_ms': None}
    while pty.packets:
        stamp = pty.replay()
        if (2026 << 5) in pty.screen.mode:
            continue
        elapsed = workflows.ms(pty.started, stamp)
        if pty.sent is not None and stamp >= pty.sent:
            if pty.frame('X' + first[1:], 'NORMAL', True, 0) and pty.screen.cursor.y == 0:
                result['interactive_ms'] = elapsed
                result['edit_response_ms'] = workflows.ms(pty.sent, stamp)
                break
            continue
        if pty.screen.cursor.y != 0 or not pty.ready(first) or not PAINT.search(pty.wire):
            continue
        starts = [pty.document_row(0, first), pty.document_row(1, second)]
        if None in starts or pty.screen.cursor.x != starts[0]:
            continue
        if 'paint_ms' not in result:
            result.update(paint_ms=elapsed, paint_bytes=len(pty.wire), paint_sgr=len(SGR.findall(pty.wire)))
        if sample.probe and result['styled_ms'] is None:
            colors = [pty.screen.buffer[y][starts[y] + x].fg for y, x in sample.probe]
            if colors[0] != colors[1]:
                result.update(styled_ms=elapsed, styled_bytes=len(pty.wire), styled_sgr=len(SGR.findall(pty.wire)))
    if 'paint_ms' not in result or (pty.sent is not None and 'interactive_ms' not in result):
        pty.fail(f'missing initial or edited frame in recorded output: {result}')
    return result


def trial(binary, sample, edit, settle_ms, reopen):
    with tempfile.TemporaryDirectory(prefix='marrow-startup-') as directory:
        root = Path(directory)
        env = bench.isolated_env(root)
        work = root / 'work'
        work.mkdir()
        path = work / sample.filename
        path.write_bytes(sample.data)
        (work / bench.FILE).symlink_to(path.name)
        with Probe(binary, work, env, 15, path.name) as pty:
            pty.record(edit, settle_ms)
            result = inspect(pty, sample)
            pty.close_slave()
            if edit:
                pty.step(b'u', lambda: pty.frame(sample.data.split(b'\n', 1)[0].decode(), 'NORMAL', False), 'undo first edit')
            pty.finish()
        bench.verify_bytes(path, sample.data)
        if reopen:
            # Seed the exact same persisted history as the existing Lua workflow.
            fixture = workflows.lua()
            saved = fixture.bytes_after(fixture.transactions)
            undone = fixture.bytes_after(fixture.transactions - 1)
            with workflows.WorkflowPty(binary, work, env, 15, path.name) as pty:
                seeded = workflows.measure_edit(pty, path, fixture, bench.DEFAULT_BATCH_SIZE, saved)
            if seeded['history_write_warning_visible']:
                raise RuntimeError('history write failed')
            bench.verify_bytes(path, saved)
            with Probe(binary, work, env, 15, path.name) as pty:
                pty.record(False, settle_ms)
                check = workflows.check_reopened_undo(pty, path, fixture, saved, undone)
                if check['outcome'] != 'restored' or check['reopen_startup_ms'] > pty.samples[-1][0]:
                    raise RuntimeError('reopen missed capture window or undo did not restore saved edit')
                result.update(reopen_ms=check['reopen_startup_ms'], reopen_packets_ms_bytes=pty.samples)
            bench.verify_bytes(path, undone)
        return result


def summary(runs):
    fields = ('paint_ms', 'styled_ms', 'interactive_ms', 'edit_response_ms', 'reopen_ms',
              'paint_bytes', 'styled_bytes', 'paint_sgr', 'styled_sgr')
    # Never report a conditional median that silently drops missing observations.
    return {key: median(r[key] for r in runs) if all(r.get(key) is not None for r in runs) else None
            for key in fields}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blood-binary', required=True, type=bench.binary_path)
    parser.add_argument('--rust-binary', required=True, type=bench.binary_path)
    parser.add_argument('--language', action='append', choices=SOURCES)
    parser.add_argument('--kib', type=int, action='append', choices=[8, 48, 256, 1024])
    parser.add_argument('--settle-ms', type=int, default=80)
    parser.add_argument('--repeats', type=int, default=11)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 100 or not 10 <= args.settle_ms <= 2000:
        parser.error('expected 1–100 measured pairs and 10–2000 ms of capture after cursor show')
    binaries = {'rust': args.rust_binary, 'blood': args.blood_binary}
    report = {'environment': bench.environment(), 'settle_ms': args.settle_ms, 'repeats': args.repeats,
              'binaries': {k: bench.fingerprint(v) for k, v in binaries.items()}, 'cases': {}}
    for language in dict.fromkeys(args.language or ['lua']):
        for kib in dict.fromkeys(args.kib or [48]):
            sample = fixture(language, kib)
            name = f'{language}-{kib}k'
            case = {'sha256': hashlib.sha256(sample.data).hexdigest(), 'bytes': len(sample.data), 'runs': []}
            report['cases'][name] = case
            for i in range(args.repeats + 1):
                for editor in (list(binaries) if i % 2 == 0 else list(reversed(binaries))):
                    binary = binaries[editor]
                    passive = trial(binary, sample, False, args.settle_ms, name == 'lua-48k')
                    active = trial(binary, sample, True, args.settle_ms, False)
                    case['runs'].append(dict(editor=editor, round=i, warmup=i == 0, passive=passive, active=active))
            case['summary'] = {}
            for editor in binaries:
                runs = [r for r in case['runs'] if r['editor'] == editor and not r['warmup']]
                stats = summary([{**r['passive'], 'interactive_ms': r['active']['interactive_ms'],
                                  'edit_response_ms': r['active']['edit_response_ms']} for r in runs])
                case['summary'][editor] = stats
                print(name, editor, {k: round(v, 3) if v is not None else None for k, v in stats.items()}, flush=True)
            args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
