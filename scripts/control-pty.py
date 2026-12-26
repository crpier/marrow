#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise the local control socket against two real editors in one checkout."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('interactive', Path(__file__).with_name('interactive-pty.py'))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)


def run(binary, root):
    def ctl(*args, data=None, error=None):
        proc = subprocess.run([binary, 'ctl', *args], cwd=root, capture_output=True,
                              input=json.dumps(data) if data else '', text=True, timeout=6)
        if error:
            assert proc.returncode == 1 and error in proc.stderr, (args, proc)
            return
        assert proc.returncode == 0, (args, proc)
        return json.loads(proc.stdout)

    (root / 'one').write_text('first\nsecond\nthird\n')
    (root / 'two').write_text('elsewhere\n界x\n')
    config = root / 'config/marrow'
    config.mkdir()
    config.joinpath('config.toml').write_text('listen = true\n')
    with pty.Pty(binary, root, '--no-listen', 'one') as off:
        off.status('NORMAL', dirty=False)
        assert ctl('list') == []
        off.send(b':qa\r')
        off.finish()
    with pty.Pty(binary, root, 'one', columns=110, rows=18) as a:
        a.status('NORMAL', dirty=False)
        instance, = ctl('list')
        aid = instance['id']
        assert instance['path'] == str(root / 'one')
        socket = root / f'runtime/marrow/ctl/{aid}.sock'
        assert not socket.stat().st_mode & 0o077
        assert ctl('context')['text'] == 'first\nsecond\nthird\n'
        with pty.Pty(binary, root, '--listen', 'two') as b:
            b.status('NORMAL', dirty=False)
            ctl('navigate', 'two', error='multiple editors')
            bid, = [e['id'] for e in ctl('list') if e['id'] != aid]
            with patch.dict(os.environ, MARROW_SOCKET=str(socket)):
                # An agent often runs in a different foreground terminal.
                a.send(b'\x1b[O')
                a.read(.1)
                ctl('navigate', 'one', '2', '2')
                a.send(b'\x1b[I')
                a.status('NORMAL', dirty=False, position='2:2')
                assert ctl('--instance', bid, 'context')['text'] == 'elsewhere\n界x\n'
            b.send(b':qa\r')
            b.finish()
        ctl('--instance', bid, 'navigate', 'two', error='cannot communicate')
        a.send(b'iNEW')
        a.status('INSERT', dirty=True)
        live = ctl('context')
        assert live['text'] == 'first\nsNEWecond\nthird\n' and live['dirty'], live
        assert live['changes'][0]['removed'] == 'second\n', live
        ctl('navigate', 'two', error='mode')
        assert ctl('quickfix', 'list') == []
        ctl('quickfix', 'create', '--name', 'Tour', error='mode')
        a.send(b'\x1b[27u')
        a.status('NORMAL', dirty=True)
        assert ctl('context')['path'] == str(root / 'one')
        a.send(b'v')
        a.status('VISUAL', dirty=True)
        assert ctl('context')['selection']
        ctl('tab', 'two', error='mode')
        a.send(b'\x1b[27ud')
        a.read(.1)
        ctl('navigate', 'two', error='pending')
        a.send(b'\x1b[27u')
        a.read(.1)
        ctl('navigate', 'two', '2', '2', error='grapheme')
        assert len(ctl('layout')['buffers']) == 1
        a.send(b':')
        a.see(':')
        ctl('navigate', 'two', error='busy')
        a.send(b'\x03')
        a.status('NORMAL', dirty=True)
        row = dict(path='one', line=2, column=1, description='Start here')
        ctl('quickfix', 'set', data=[row])
        ctl('quickfix', 'append', data=[dict(row, path='two', description='Then here')])
        ctl('quickfix', 'append', data=[row, dict(row, line=0)], error='invalid')
        assert [r['description'] for r in ctl('quickfix', 'inspect')['entries']] == ['Start here', 'Then here']

        # Populate by stable ID without disturbing the current unnamed tour.
        def quick(*args, **kwargs):
            return ctl('quickfix', *args, **kwargs)

        prior = quick('inspect')
        assert set(prior) == {'entries', 'selected'} and prior['selected'] == 1
        layout, context = ctl('layout'), ctl('context')
        tour = quick('create', '--name', 'Tour')['id']
        target = ('--id', str(tour))
        assert quick('list') == [dict(id=tour, name='Tour', count=0, selected=None, current=False)]
        assert quick('inspect', *target)['entries'] == []
        quick('create', '--name', 'TOUR', error='already in use')
        quick('rename', '--name', 'Wrong', error='--id')
        quick('delete', error='--id')
        quick('set', *target, data=[row], error='expected')
        quick('append', *target, data=[row, dict(row, line=0)], error='invalid')
        assert quick('inspect', *target)['entries'] == []
        name = 'Walk "through"'
        quick('rename', *target, '--name', name)
        other = dict(row, description='Another reason')
        receipt = quick('append', *target, data=[row, row, other])
        assert receipt == dict(ok=True, id=tour, name=name, added=2, skipped=1), receipt
        assert quick('inspect') == prior and ctl('layout') == layout and ctl('context') == context
        named = quick('inspect', *target)
        assert named['name'] == name and named['id'] == tour and named['selected'] == 1
        assert [r['description'] for r in named['entries']] == ['Start here', 'Another reason']
        original = layout['windows'][0]
        ctl('vsplit', 'two', '2', '4')
        assert ctl('context')['column'] == 4
        assert ctl('context', str(original['buffer']))['text'] == live['text']
        ctl('scroll', 'center', '1')
        assert ctl('context')['column'] == 4
        ctl('tab', 'two')
        assert len(ctl('layout')['windows']) == 3
        assert not ctl('quickfix', 'inspect')['entries']
        # Activate in the other tab without switching to it, even on failure.
        layout, context = ctl('layout'), ctl('context')
        tab = ('--tab', str(original['tab']))
        quick('activate', '--id', '987654', *tab, error='No such')
        assert ctl('layout') == layout and not quick('inspect')['entries']
        quick('activate', *target, '--tab', '987654', error='unknown tab')
        quick('activate', *target, *tab)
        assert ctl('layout') == layout and ctl('context') == context
        assert not quick('inspect')['entries'] and not quick('list')[0]['current']
        quick('activate', *target)
        assert quick('inspect')['id'] == tour and quick('list')[0]['current']
        assert quick('append', data=[row, dict(row, line=3)])['skipped'] == 1
        quick('set', data=[row])
        assert len(quick('inspect')['entries']) == 1
        assert len(quick('inspect', *target)['entries']) == 3
        ctl('focus', 'tab', str(original['tab']))
        assert quick('inspect')['id'] == tour and len(quick('inspect')['entries']) == 3
        quick('delete', *target)
        assert quick('list') == []
        quick('inspect', *target, error='unknown')
        quick('append', *target, data=[row], error='unknown')
        ctl('focus', 'window', str(original['window']))
        assert ctl('context')['text'] == live['text']
        ctl('edit', 'one', error='unknown action')
        a.send(b':qa!\r')
        a.finish()
    assert not socket.exists() and ctl('list') == []
    assert (root / 'one').read_text() == 'first\nsecond\nthird\n'


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp, pty.isolated_case(Path(tmp), 'ctl') as root:
        os.environ.pop('MARROW_SOCKET', None)
        run(Path(sys.argv[1]).absolute(), root)
    print('control PTY passed')
