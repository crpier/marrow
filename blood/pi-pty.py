#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyte==0.8.2", "wcwidth==0.9.5"]
# ///
"""Exercise the editor and wire together. The only 'node' is this offline double."""

from base64 import b64encode
from contextlib import contextmanager
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("den_pty", Path(__file__).with_name("interactive-pty.py"))
pty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pty)

TICKET = "private-session-f7c8"
OTHER = "other-session-c7a2"
TRANSCRIPT = "private-transcript-b019"
FIRST = "private-draft-a8e3\nsecond line"
NEWER = "new-note-43f1"
DURING_SWITCH = "during-handoff-97b1"
NAME = "named-ticket-24fa"
FILTER_SECRET = "picker-filter-secret-e19a"
REVIEW_A = "twin-key-A"
REVIEW_B = "twin-key-B"
DRAFT_A = "draft-for-A-9efc"
DRAFT_B = "draft-for-B-a4ad"
INBOX_NOTE = "private-finding-ed32"
INBOX_LATER = "private-followup-16ce"
INBOX_DRAFT = "private-withheld-041f"
INBOX_REPLY = 'server-draft-af31 "quoted" \u03bb'
INBOX_ANCHOR = "anchor-first-eb72"
INBOX_ID = "finding-93ef"
REPEAT_SEND = b"\x1b[121;5:2u"
ESC = b"\x1b[27u"
QUEUE_STEER = "Q-surviving-34cd"
QUEUE_FOLLOW = "changed-follow-up-42a3"
QUEUE_LOCAL = "queue-draft-7b08"
QUEUE_SUBMISSION = "review-submission-927d\n:qa!\nsecond paragraph"
QUOTE_LIVE = "QuoteLive148"
QUOTE_EDIT = "QuoteEdit761"
QUOTE_PROSE = "quote-note-41f0"
QUOTE_DIRTY = "quote-oversize-live-95c3"
STASH_HEAD = "stash-head-8a99"
STASH_TAIL = "stash-tail-0c8b"
STASH_BODY = "stash-body-a6e7"
STASH_EDIT = "stash-edited-1db2"
REG_QUERY_SECRET = "register-query-not-saved-b57a"
REPEAT_PUT = b"\x1b[13;1:2u"
REPEAT_CLEAR = b"\x1b[100;5:2u"
REPEAT_STASH = b"\x1b[122;1:2u"
REPEAT_A = b"\x1b[97;1:2u"
REPEAT_E = b"\x1b[101;1:2u"
REPEAT_R = b"\x1b[114;1:2u"
SEND_KEYS = b"\x19\x07" + REPEAT_SEND
NODE = r'''
import json, os, sys, threading, time
from pathlib import Path

root = Path(__file__).parent.parent
assert len(sys.argv) == 3 and sys.argv[1] == str(root / 'fixture.mjs'), sys.argv
mode = sys.argv[2]
assert mode in ('attach', 'list')
assert Path(os.environ['HOME']) == root / 'home'
assert Path(os.environ['PATH']) == root / 'bin'
assert Path.cwd() == root / 'work'
parent_pid = os.getppid()

def log(value):
    with (root / 'wire.jsonl').open('a') as file:
        print(json.dumps({'pid': os.getpid(), **value}), file=file, flush=True)

output = threading.RLock()
def emit(**record):
    with output:
        print(json.dumps(record), flush=True)

def gate(name):
    while not (root / name).exists():
        if os.getppid() != parent_pid:
            sys.exit(0)
        time.sleep(0.01)

log({'event': 'spawn', 'mode': mode})
if mode == 'list':
    log({'event': 'list'})
    if (root / 'block-list').exists():
        gate('release-list')
    if (root / 'list-error').exists():
        emit(type='error', message='fixture listing refused')
    else:
        emit(type='sessions', sessions=json.loads((root / 'list.json').read_text()))
    sys.exit(0)

line = sys.stdin.buffer.readline()
assert line, 'expected open'
first = json.loads(line)
log(first)
session = first['session'] or 'private-session-f7c8'
if session.startswith('slow-'):
    gate('attach-' + session)
if session == 'incorrect-recipient':
    session = 'not-requested'
key = 'conversation-' + session
directory = first['directory']
if (root / 'list.json').exists():
    for row in json.loads((root / 'list.json').read_text()):
        if row['id'] == session:
            directory = row['directory']
if (root / 'move-on-open').exists() and session == 'other-session-c7a2':
    directory = str(root / 'other-location')
messages = [
    {'role': 'user', 'content': [{'type': 'text', 'text': '```text\nstill an open fence'}]},
    {'role': 'assistant', 'content': [{'type': 'text', 'text':
       '# private-transcript-b019\n\n**Independent body**\n\nSafe \x1b]52;c;DANGEROUS_PAYLOAD\x07 text'}]},
]

if (root / 'long-transcript').exists():
    messages.append({'role': 'assistant', 'content':
        '```text\n' + 400 * 'projected source for quote\n' + '```'})


def main_key():
    return 'conversation-' + session

def roster():
    # Deliberately not main-first. Keys distinguish the identically named agents.
    rows = [('twin-key-A', 'reviewer', 'Working', False, True),
            ('remote-key', 'remote', 'Idle', False, False),
            ('twin-key-B', 'reviewer', 'Stopped', False, True),
            ('refuse-key', 'declines', 'Failed', False, True),
            (main_key(), 'main', 'Working', True, True)]
    omit = root / 'archive-agent'
    return [dict(key=k, name=n, status=s, main=m, local=l) for k, n, s, m, l in rows
            if not omit.exists() or k != omit.read_text()]

def initial_busy():
    return (session == 'private-session-f7c8' and key == main_key()) or key == 'twin-key-A'


def queue_state():
    try:
        state = json.loads((root / 'queue.json').read_text())
    except FileNotFoundError:
        return None
    return state if state['recipient'] == key else None


def view(busy, state=None):
    recent = messages if key == main_key() else [
        {'role': 'assistant', 'content': 'Fixture transcript for ' + key},
    ]
    state = state or queue_state()
    steering = state['steering'] if state else []
    follow_up = state['followUp'] if state else ['pending'] if busy else []
    emit(type='view', busy=busy, messages=recent, steering=steering, followUp=follow_up, stats={})


def attach(fresh):
    global published
    with output:
        emit(type='attached', id=session, key=json.dumps(['test-person', session, key]),
             name='Ticket', directory=directory, conversation=key, agentName=None if key == main_key() else 'reviewer',
             fresh=fresh)
        emit(type='agents', agents=roster())
        if (root / ('hold-first-view-' + session)).exists():
            gate('first-view-' + session)
        view(initial_busy())
        published = (session, key)


def queue_watch():
    last = None
    while True:
        with output:
            state = queue_state()
            if published == (session, key) and state and state != last:
                view(initial_busy(), state)
                log({'event': 'queue-view', 'version': state['version']})
                last = state
        time.sleep(0.01)

review_started = False
review_seen = None

def review_emit(force=False):
    global review_seen
    if not review_started or not (root / 'review-release').exists():
        return
    try:
        raw = (root / 'review-snapshot.json').read_text()
    except FileNotFoundError:
        return
    if force or raw != review_seen:
        rows = json.loads(raw)
        emit(type='reviews', session=rows.get('session', session),
             repository=rows['repository'], threads=rows['threads'])
        review_seen = raw
        log({'event': 'review-view', 'version': rows['version'], 'recipient': key})

def review_loop():
    while True:
        with output:
            review_emit()
        time.sleep(0.01)

def roster_watch():
    watched = root / 'archive-agent'
    while not watched.exists():
        time.sleep(0.01)
    emit(type='agents', agents=roster())
    log({'event': 'archived'})

attach(False)
if (root / 'review-snapshot.json').exists():
    threading.Thread(target=review_loop, daemon=True).start()
if (root / 'watch-agents').exists():
    threading.Thread(target=roster_watch, daemon=True).start()
if (root / 'watch-queue').exists():
    threading.Thread(target=queue_watch, daemon=True).start()

for line in sys.stdin.buffer:
    action = json.loads(line)
    kind = action['type']
    if kind in ('review', 'reviewReply', 'reviewResolve'):
        with (root / 'review-wire.jsonl').open('ab') as raw:
            raw.write(line)
    log(action)
    log({'event': 'routed', 'action': kind, 'recipient': key, 'request': action.get('id')})
    if kind == 'review':
        with output:
            review_started = True
            review_emit(True)
    elif kind in ('reviewReply', 'reviewResolve'):
        ident = action['id']
        emit(type='result', action=kind, id=ident + 100)
        gate('receipt-' + str(ident))
        answer = (root / ('receipt-' + str(ident))).read_text()
        if answer == 'disconnect':
            sys.exit(0)
        if answer == 'error':
            emit(type='result', action=kind, id=ident, error='private error: ' + action.get('body', 'none'))
        else:
            emit(type='result', action=kind, id=ident)
    elif kind == 'send':
        ident = action['id']
        # Neither an unrelated receipt nor a refreshed view may clear a draft.
        emit(type='result', action='send', id=ident + 100)
        messages.append({'role': 'assistant', 'content': 'Streaming update ' + str(ident)})
        view(True)
        gate('receipt-' + str(ident))
        answer = (root / ('receipt-' + str(ident))).read_text()
        if answer == 'disconnect':
            sys.exit(0)
        if answer == 'error':
            emit(type='result', action='send', id=ident, error='fixture refused submission')
        else:
            emit(type='result', action='send', id=ident)
            messages.append({'role': 'assistant', 'content': 'Reply after receipt ' + str(ident)})
            view(True)
    elif kind == 'abort':
        emit(type='result', action='abort', id=action['id'])
        view(False)
    elif kind == 'select':
        target = action['key']
        if (root / ('hold-' + target)).exists():
            gate('select-' + target)
        if target == 'refuse-key' or not any(a['key'] == target and a['local'] for a in roster()):
            emit(type='result', action='select', error='fixture refused agent selection')
            continue
        with output:
            key = target
            attach(True)
            review_emit(True)
    elif kind == 'new':
        with output:
            review_started = False
            session = 'new-fixture-613a'
            key = main_key()
            log({'event': 'fresh-folder', 'directory': directory})
            attach(True)
    else:
        raise AssertionError(action)
log({'event': 'eof'})
'''


@contextmanager
def case(parent, name, *, override="absolute", node=True):
    root = parent / name
    root.mkdir(mode=0o700)
    env = {"LANG": "C.UTF-8", "DEN_LSP": "off", "PATH": str(root / "bin")}
    for key, leaf in [("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                      ("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "runtime"),
                      ("TMPDIR", "tmp")]:
        path = root / leaf
        path.mkdir(mode=0o700)
        env[key] = str(path)
    env["XDG_CONFIG_DIRS"] = env["XDG_CONFIG_HOME"]
    env["XDG_DATA_DIRS"] = env["XDG_DATA_HOME"]
    (root / "bin").mkdir(mode=0o700)
    (root / "work" / "roam").mkdir(mode=0o700, parents=True)
    for path in [root / "fixture.mjs", root / "work" / "roam" / "bridge.mjs"]:
        path.write_text("dummy; must not be executed\n")
    if node:
        executable = root / "bin" / "node"
        executable.write_text(f"#!{sys.executable}\n" + NODE)
        executable.chmod(0o700)
    if override is not None:
        env["DEN_ROAM_BRIDGE"] = str(root / "fixture.mjs") if override == "absolute" else override
    with patch.dict(os.environ, env, clear=True):
        yield root
    # Only the synthetic wire log may contain the conversations. The project,
    # all private Den state and the ignored cwd decoy must remain uncontaminated.
    needles = [TICKET, OTHER, TRANSCRIPT, FIRST.splitlines()[0], NEWER, DURING_SWITCH, "retained-secret-8a61",
               NAME, FILTER_SECRET, DRAFT_A, DRAFT_B, REVIEW_A, REVIEW_B, "new-fixture-613a", "secret-command-7f6a",
               QUEUE_STEER, QUEUE_FOLLOW, QUEUE_LOCAL, QUEUE_SUBMISSION.splitlines()[0], "canceled-queue-9df5",
               QUOTE_LIVE, QUOTE_EDIT, QUOTE_PROSE, QUOTE_DIRTY, "Annotation from",
               STASH_HEAD, STASH_TAIL, STASH_BODY, STASH_EDIT, REG_QUERY_SECRET,
               INBOX_NOTE, INBOX_LATER, INBOX_DRAFT, INBOX_REPLY, INBOX_ID]
    for leaf in ["home", "config", "state", "cache", "data", "runtime", "tmp", "work"]:
        for path in (root / leaf).rglob("*"):
            if path.is_file():
                content = path.read_bytes()
                assert not any(word.encode() in content for word in needles), path


def start(binary, root, *args, columns=150, rows=24):
    return pty.Pty(binary, root / "work", *args, columns=columns, rows=rows)


def command(den, text, suffix=b""):
    den.send(b":" + text.encode() + b"\r" + suffix)


def wire(root, *, meta=False):
    path = root / "wire.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.endswith("}")]
    return rows if meta else [{k: v for k, v in row.items() if k != "pid"} for row in rows if "type" in row]


def actions(den, root, count):
    den.wait(lambda: len(wire(root)) >= count, f"{count} bridge requests")
    rows = wire(root)
    assert len(rows) == count, rows
    return rows


def op(root, session=None):
    return {"type": "open", "version": 1, "directory": str(root / "work"), "session": session}


def receipt(root, request, answer="ok"):
    (root / f"receipt-{request}").write_text(answer)


def retained(den, text):
    den.see(text)
    den.see("Pi prompt")


def no_pid(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def reaped(den, root):
    pids = {row["pid"] for row in wire(root, meta=True)}
    assert pids
    den.wait(lambda: all(no_pid(pid) for pid in pids), "all fake bridge children reaped")


def availability(binary, parent):
    for name, override, node, diagnostic in [
        ("no-override", None, True, "Set DEN_ROAM_BRIDGE"),
        ("relative-override", "roam/bridge.mjs", True, "Set DEN_ROAM_BRIDGE"),
        ("missing-bridge", "/den-test/no-such-bridge.mjs", True, "Cannot find roam/bridge.mjs"),
        ("missing-node", "absolute", False, "requires Node"),
    ]:
        with case(parent, name, override=override, node=node) as root:
            with start(binary, root, "--agent") as den:
                den.see(diagnostic)
                assert not wire(root, meta=True)
                den.send(b"iUnavailable does not block editing\x1b[27u")
                den.see("Unavailable does not block editing")
                command(den, "qa!")
                den.finish()


def sends(binary, parent):
    with case(parent, "sends") as root:
        (root / "work" / "notes.txt").write_text("ordinary editor\n")
        with start(binary, root, "notes.txt") as den:
            den.see("ordinary editor")
            assert not wire(root, meta=True)
            den.send(b"  p")
            den.see("running @main")
            den.see("Independent body")
            assert b"DANGEROUS_PAYLOAD" not in den.output
            assert actions(den, root, 1) == [op(root)]
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"i" + FIRST.replace("\n", "\r").encode() + b"\x13")
            den.see("kept in memory (not sent)")
            assert wire(root) == [op(root)]
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            den.send(b"ggi")
            den.see("Pi transcript is read-only")
            den.send(b"Oops\x1b[27u")
            assert not any("Oops" in row for row in den.screen.display)
            den.send(b"  i")
            retained(den, FIRST.splitlines()[0])
            den.send(b"\x19")
            first = actions(den, root, 2)[1]
            assert first == {"type": "send", "id": 1, "text": FIRST, "whenBusy": "followUp"}, first
            den.see("Waiting for receipt")
            den.see("Streaming update 1")
            command(den, "piclose")
            den.see("Wait for pending Pi Roam requests")
            command(den, "qa")
            den.see("Waiting for Pi Roam receipt")
            den.send(b"o" + NEWER.encode() + b"\x1b[27u")
            den.see(NEWER)
            receipt(root, 1)
            den.see("Accepted; newer draft kept")
            retained(den, NEWER)
            den.send(b"\x07")
            second = actions(den, root, 3)[-1]
            assert second == {"type": "send", "id": 2, "text": FIRST + "\n" + NEWER, "whenBusy": "steer"}, second
            den.send(b"onewest edit\x1b[27u")
            den.see("newest edit")
            receipt(root, 2, "error")
            den.see("Send not confirmed")
            den.see("newest edit")
            command(den, "q")
            den.see("Unsent Pi work")
            command(den, "close")
            den.see("Unsent Pi work")
            den.send(b"ggdG")
            command(den, "pirecover")
            den.see("Recovered; check Roam")
            retained(den, NEWER)
            assert actions(den, root, 3)[-1] == second
            den.send(b"\x19")
            assert actions(den, root, 4)[-1] == {**second, "id": 3, "whenBusy": "followUp"}
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            den.send(b"ggv")
            den.status("VISUAL", dirty=False, buffer="Pi transcript", position="1:1")
            receipt(root, 3)
            den.see("Accepted by Roam")
            den.status("VISUAL", dirty=False, buffer="Pi transcript", position="1:1")
            assert not any("Reply after receipt 3" in row or NEWER in row for row in den.screen.display)
            den.send(b"\x1b[27uG")
            den.see("Reply after receipt 3")
            command(den, "piabort")
            den.see("Stop accepted by Roam")
            assert actions(den, root, 5)[-1] == {"type": "abort", "id": 4}
            command(den, "piclose")
            den.see("Pi detached (no Stop sent)")
            reaped(den, root)
            assert actions(den, root, 5)[-1] == {"type": "abort", "id": 4}
            den.status("NORMAL", dirty=False, buffer="notes.txt")
            command(den, "qa")
            den.finish()


def switching(binary, parent):
    with case(parent, "switch") as root:
        with start(binary, root) as den:
            den.status("NORMAL", dirty=False)
            command(den, "pi " + TICKET)
            den.see("running @main")
            assert actions(den, root, 1) == [op(root, TICKET)]
            den.send(b"iretained-secret-8a61\x1b[27u")
            retained(den, "retained-secret-8a61")
            slow = "slow-" + OTHER
            command(den, "pi " + slow, b"\x19")
            den.see("connecting @main")
            assert actions(den, root, 2)[-1] == op(root, slow)
            den.send(b"\x19")
            den.see("not ready; draft kept")
            den.send(b"o" + DURING_SWITCH.encode() + b"\x1b[27u")
            retained(den, DURING_SWITCH)
            (root / ("attach-" + slow)).touch()
            den.see("idle @main [" + slow)
            assert not any(DURING_SWITCH in row for row in den.screen.display)
            command(den, "qa")
            den.see("Unsent Pi work")
            command(den, "pi " + TICKET)
            den.see("running @main")
            retained(den, DURING_SWITCH)
            command(den, "pi slow-cancel", b"\x19")
            actions(den, root, 4)
            den.see("connecting @main")
            den.send(b"\x1b[27u")
            den.see("attachment canceled; draft kept")
            (root / "attach-slow-cancel").touch()
            children = [row["pid"] for row in wire(root, meta=True) if row.get("event") == "spawn"]
            den.wait(lambda: no_pid(children[-1]), "canceled provisional bridge reaped")
            assert not no_pid(children[-2]), "old attachment was dropped on cancel"
            den.see("running @main")
            retained(den, DURING_SWITCH)
            command(den, "pi incorrect-recipient")
            den.see("Invalid Roam open acknowledgement")
            retained(den, DURING_SWITCH)
            assert actions(den, root, 5) == [op(root, name) for name in [TICKET, slow, TICKET, "slow-cancel", "incorrect-recipient"]]
            den.see("running @main")
            retained(den, DURING_SWITCH)
            command(den, "piclose keep")
            den.see("drafts kept in memory (no Stop sent)")
            reaped(den, root)
            retained(den, DURING_SWITCH)
            command(den, "qa")
            den.see("Unsent Pi work")
            assert actions(den, root, 5)[-1] == op(root, "incorrect-recipient")
            command(den, "piclose!")
            den.see("Pi detached (no Stop sent)")
            reaped(den, root)
            command(den, "qa")
            den.finish()


def shutdown(binary, parent):
    for name in ("disconnect", "force-quit"):
        with case(parent, name) as root:
            with start(binary, root, "--agent") as den:
                den.see("running @main")
                assert actions(den, root, 1) == [op(root)]
                den.send(b"i" + FIRST.splitlines()[0].encode() + b"\x1b[27u\x19")
                actions(den, root, 2)
                if name == "disconnect":
                    den.send(b"o" + NEWER.encode() + b"\x1b[27u")
                    retained(den, NEWER)
                    receipt(root, 1, "disconnect")
                    den.see("detached @main")
                    retained(den, NEWER)
                    den.send(b"gt")
                    command(den, "qa")
                    den.see("Unsent Pi work")
                    command(den, "pi")
                    den.see("running @main")
                    retained(den, NEWER)
                    assert actions(den, root, 3)[-1] == op(root, TICKET)
                command(den, "qa!")
                den.finish()
            reaped(den, root)
            assert not any(row["type"] == "abort" for row in wire(root))


def limits(binary, parent):
    with case(parent, "limits") as root:
        with start(binary, root, "--agent") as den:
            den.see("running @main")
            payload = b"A" * 8193
            den.send(b"i\x1b[200~" + payload + b"\x1b[201~\x1b[27u")
            den.see("8193 B / 65536 B draft")
            den.send(b"\x19")
            den.see("Roam message exceeds 8 KiB; draft kept")
            assert actions(den, root, 1) == [op(root)]
            command(den, "w forbidden-write.txt")
            den.see("Pi buffers stay in memory")
            assert not (root / "work" / "forbidden-write.txt").exists()
            command(den, "piclose!")
            den.see("Pi detached (no Stop sent)")
            reaped(den, root)
            command(den, "qa")
            den.finish()


def resize(binary, parent):
    with case(parent, "resize") as root:
        with start(binary, root, "--agent", columns=90, rows=3) as den:
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            den.resize(38, 21)
            den.see("Independent body")
            command(den, "piprompt")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"i" + b"some words " * 8 + b"wrapped_end\x1b[27u")
            den.see("wrapped_end")
            assert sum("some words" in row for row in den.screen.display) >= 2, den.screen.display
            den.resize(112, 23)
            den.see("wrapped_end")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            den.send(b"ggv")
            den.status("VISUAL", dirty=False, buffer="Pi transcript")
            den.send(b"\x1b[27u")
            command(den, "piclose!")
            den.see("Pi detached (no Stop sent)")
            assert actions(den, root, 1) == [op(root)]
            reaped(den, root)
            command(den, "qa")
            den.finish()


def session_rows(root, *, moved=False):
    target = root / ("other-location" if moved else "another-checkout")
    target.mkdir(exist_ok=True)
    (root / "list.json").write_text(json.dumps([
        {"id": TICKET, "name": NAME, "directory": str(root / "work")},
        {"id": OTHER, "name": "", "directory": str(target)},
    ]))
    return target


def list_children(root):
    return [row["pid"] for row in wire(root, meta=True) if row.get("event") == "list"]


def routes(root, action):
    return [(row["recipient"], row["request"]) for row in wire(root, meta=True)
            if row.get("event") == "routed" and row["action"] == action]


def dismiss_picker(den):
    den.send(b"\x03")
    den.see("NORMAL")


def session_choices(binary, parent):
    with case(parent, "session-picker") as root:
        other = session_rows(root)
        with start(binary, root) as den:
            den.status("NORMAL", dirty=False)
            assert not wire(root, meta=True)
            # Seed sr, then give a Pi search its own transient state.
            den.send(b"s ")
            den.see("Open Buffers")
            dismiss_picker(den)
            (root / "list-error").touch()
            command(den, "pisessions")
            den.see("fixture listing refused")
            dismiss_picker(den)
            (root / "list-error").unlink()

            (root / "block-list").touch()
            den.send(b"  s")
            den.wait(lambda: len(list_children(root)) == 2, "blocked listing started")
            den.send(b"\r" + FILTER_SECRET.encode() + b"\x03")
            den.status("NORMAL", dirty=False, position="1:1")
            den.wait(lambda: no_pid(list_children(root)[-1]), "canceled listing reaped")
            assert not wire(root), "opening, filtering and dismissing must not attach"
            (root / "block-list").unlink()
            den.send(b"sr")
            den.see("Open Buffers")
            assert not any(FILTER_SECRET in row for row in den.screen.display)
            dismiss_picker(den)

            command(den, "pisessions")
            den.see(NAME)
            den.see("This folder")
            named_row = next(i for i, row in enumerate(den.screen.display) if NAME in row)
            column = den.screen.display[named_row].index(NAME)
            assert den.screen.buffer[named_row][column].fg == "f5bde6"
            assert not any("Unnamed session" in row or "Preview" in row for row in den.screen.display)
            den.send(NAME.encode())
            den.see("1/1")
            den.send(b"\x06")
            den.see("All local")
            den.see("1/2")  # scope toggle keeps the query
            dismiss_picker(den)

            den.send(b"  s")
            den.see(NAME)
            den.send(b"\x06" + OTHER.encode())
            den.see("Unnamed session")
            den.see("1/2")
            session_rows(root, moved=True)
            den.send(b"\r\x19" + REPEAT_SEND)
            den.see("Session or attachment changed")
            assert not wire(root), "stale session directory must not attach"
            dismiss_picker(den)

            # The directory field is searchable even when its tail clips.
            session_rows(root)
            den.send(b"  s")
            den.see(NAME)
            den.send(b"\x06another-checkout")
            den.see("1/2")
            (root / "block-list").touch()
            n = len(list_children(root))
            den.send(b"\r")
            den.see("Checking session")
            den.wait(lambda: len(list_children(root)) > n, "revalidation started")
            den.send(b"\x1b[27u")
            den.status("NORMAL", dirty=False)
            den.wait(lambda: no_pid(list_children(root)[-1]), "canceled revalidation reaped")
            assert not wire(root)
            (root / "block-list").unlink()

            command(den, "pisession")
            den.see(NAME)
            den.send(b"\x06another-checkout")
            den.see("1/2")
            den.send(b"\r\x19\x07" + REPEAT_SEND)
            den.see("idle @main [" + OTHER)
            assert actions(den, root, 1) == [{**op(root, OTHER), "directory": str(other)}]
            den.send(b"i" + DRAFT_A.encode() + b"\x1b[27u")
            command(den, "pinew", b"\x19" + REPEAT_SEND)
            den.see("idle @main [new-fixture-613a]")
            assert actions(den, root, 2)[-1] == {"type": "new"}
            assert any(row.get("event") == "fresh-folder" and row["directory"] == str(other)
                       for row in wire(root, meta=True))
            assert not any(DRAFT_A in row for row in den.screen.display)
            command(den, "pi " + OTHER)
            den.see("idle @main [" + OTHER)
            retained(den, DRAFT_A)
            command(den, "pireply secret-command-7f6a")  # unwired Pi command still private
            command(den, "qa!")
            den.finish()
            reaped(den, root)
            assert all(row["type"] in ("open", "new") for row in wire(root))

        # No session picker query or command arguments in recall on restart.
        with start(binary, root) as den:
            den.send(b":pi")
            den.see("Built-in")
            assert not any(OTHER in row or "secret-command-7f6a" in row for row in den.screen.display)
            den.send(b"\x03")
            command(den, "qa!")
            den.finish()


def staged_session_switch(binary, parent):
    with case(parent, "staged-switch") as root:
        session_rows(root)
        with start(binary, root, "--agent") as den:
            den.see("running @main")
            den.send(b"i" + DRAFT_A.encode() + b"\x1b[27u")
            retained(den, DRAFT_A)

            def choose_other():
                den.send(b"  s")
                den.see(NAME)
                den.send(b"\x06" + OTHER.encode() + b"\r\x19" + REPEAT_SEND)

            # The chosen row can still move between revalidation and attach.
            (root / "move-on-open").touch()
            choose_other()
            den.see("Roam session moved; reopen :pisessions")
            retained(den, DRAFT_A)
            den.see("running @main")
            den.see("Independent body")
            assert actions(den, root, 2)[-1]["session"] == OTHER
            (root / "move-on-open").unlink()

            # An attached envelope alone does not publish the new recipient
            # or retire the working old reader. Esc reaps only the candidate.
            (root / ("hold-first-view-" + OTHER)).touch()
            choose_other()
            actions(den, root, 3)
            den.see("connecting @main")
            retained(den, DRAFT_A)
            den.see("Independent body")
            den.send(b"o" + DURING_SWITCH.encode() + b"\x1b[27u")
            retained(den, DURING_SWITCH)
            den.send(b"\x1b[27u\x19" + REPEAT_SEND)
            den.see("attachment canceled; draft kept")
            den.see("running @main")
            retained(den, DURING_SWITCH)
            (root / ("first-view-" + OTHER)).touch()
            choose_other()
            den.see("idle @main [" + OTHER)
            assert not any(DURING_SWITCH in row for row in den.screen.display)
            command(den, "pi " + TICKET)
            den.see("running @main [" + TICKET)
            retained(den, DURING_SWITCH)
            command(den, "qa!")
            den.finish()
            reaped(den, root)
            assert [r["type"] for r in wire(root)] == ["open"] * 5


def agent_choices(binary, parent):
    with case(parent, "agent-picker") as root:
        (root / "watch-agents").touch()
        with start(binary, root, "--agent") as den:
            den.see("running @main")
            den.see("Independent body")
            den.send(b"imain\x1b[27u")
            command(den, "pinew")
            den.see("Wait for the Roam turn to settle")
            assert actions(den, root, 1) == [op(root)]
            den.send(b"  g")
            den.see("Pi agents")
            den.see("Remote (unsupported)")
            display = den.screen.display
            assert next(i for i, r in enumerate(display) if "@main" in r) < next(i for i, r in enumerate(display) if "@reviewer" in r)
            assert any("@main" in row and "Current" in row for row in display)
            den.send(b"remote-key\r\x19")
            den.see("Remote agents are unsupported")
            dismiss_picker(den)
            retained(den, "main")
            assert actions(den, root, 1) == [op(root)]

            (root / "hold-refuse-key").touch()
            command(den, "piagents")
            den.see("Pi agents")
            den.send(b"refuse-key\r\x19")
            assert actions(den, root, 2)[-1] == {"type": "select", "key": "refuse-key"}
            den.see("connecting @main")
            den.send(b"o" + DURING_SWITCH.encode() + b"\x1b[27u")
            retained(den, DURING_SWITCH)
            den.send(b"\x19")
            den.see("not ready; draft kept")
            (root / "select-refuse-key").touch()
            den.see("Pi switch refused")
            retained(den, DURING_SWITCH)
            den.see("Independent body")

            (root / ("hold-" + REVIEW_A)).touch()
            command(den, "piagents")
            den.see("Pi agents")
            den.send(REVIEW_A.encode() + b"\r\x19\x07" + REPEAT_SEND)
            assert actions(den, root, 3)[-1] == {"type": "select", "key": REVIEW_A}
            den.see("connecting @main")
            den.send(b"olate-main-edit\x1b[27u")
            den.see("late-main-edit")
            (root / ("select-" + REVIEW_A)).touch()
            den.see("running @reviewer")
            den.see("Fixture transcript for " + REVIEW_A)
            assert not any(DURING_SWITCH in row for row in den.screen.display)
            den.send(b"i" + DRAFT_A.encode() + b"\x1b[27uyy")

            den.send(b"  g")
            den.see("Pi agents")
            den.send(REVIEW_B.encode() + b"\r\x19" + REPEAT_SEND)
            den.see("idle @reviewer [" + REVIEW_B + "]")
            den.see("Fixture transcript for " + REVIEW_B)
            assert actions(den, root, 4)[-1] == {"type": "select", "key": REVIEW_B}
            # Undo does not cross the recipient boundary. A deliberate put
            # does: Den's local registers are shared, not draft retention.
            den.send(b"u")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(DRAFT_A in row for row in den.screen.display), "undo crossed recipient boundary"
            den.send(b"p")
            retained(den, DRAFT_A)
            den.send(b"ui" + DRAFT_B.encode() + b"\x1b[27u")
            retained(den, DRAFT_B)
            assert not any(DRAFT_A in row for row in den.screen.display)
            den.send(REPEAT_SEND)
            command(den, "piagents")
            den.see("Pi agents")
            dismiss_picker(den)
            assert not routes(root, "send"), "attach/select/repeat sent a message"
            den.send(b"\x19")
            assert actions(den, root, 5)[-1] == {"type": "send", "id": 1, "text": DRAFT_B, "whenBusy": "followUp"}
            den.see("Waiting for receipt")
            den.send(b"  b")
            den.see("pending Roam request before switching")
            command(den, "piagents")
            den.see("Pi agents")
            den.send(b"@main\r")
            den.see("pending Roam request before switching")
            dismiss_picker(den)
            den.send(b"onewer-B-edit\x1b[27u")
            den.see("newer-B-edit")
            receipt(root, 1)
            den.see("Accepted; newer draft kept")
            retained(den, "newer-B-edit")
            assert routes(root, "send") == [(REVIEW_B, 1)]

            den.send(b"  b\x19" + REPEAT_SEND)
            den.see("running @main")
            retained(den, "late-main-edit")
            retained(den, DURING_SWITCH)
            command(den, "piagents")
            den.see("Pi agents")
            den.send(REVIEW_A.encode() + b"\r")
            den.see("Fixture transcript for " + REVIEW_A)
            retained(den, DRAFT_A)
            den.send(b"\x07")
            assert actions(den, root, 8)[-1] == {"type": "send", "id": 2, "text": DRAFT_A, "whenBusy": "steer"}
            receipt(root, 2)
            den.see("Accepted by Roam")
            command(den, "piabort")
            den.see("Stop accepted by Roam")
            assert routes(root, "abort") == [(REVIEW_A, 3)]
            assert routes(root, "send") == [(REVIEW_B, 1), (REVIEW_A, 2)]
            command(den, "pimain")
            den.see("running @main")
            retained(den, "late-main-edit")

            command(den, "piagents")
            den.see("Pi agents")
            den.send(REVIEW_A.encode())
            den.see("1/5")
            (root / "archive-agent").write_text(REVIEW_A)
            den.wait(lambda: any(r.get("event") == "archived" for r in wire(root, meta=True)), "roster change")
            # Delayed roster updates may be in the pipe. An explicit stale
            # selection is rejected in Den if observed, or refused by the
            # bridge if raced. Neither can change the recipient or send.
            den.read(0.1)
            den.read(0.1)
            den.send(b"\r\x19")
            den.see("Conversation changed; reopen :piagents")
            dismiss_picker(den)
            retained(den, "late-main-edit")
            assert actions(den, root, 10)[-1] == {"type": "select", "key": "conversation-" + TICKET}

            command(den, "piagents")
            den.see("Pi agents")
            den.send(REVIEW_B.encode() + b"\r")
            den.see("Fixture transcript for " + REVIEW_B)
            retained(den, "newer-B-edit")
            den.send(b"\x19")
            assert actions(den, root, 12)[-1]["type"] == "send"
            den.send(b"olost-B-edit\x1b[27u")
            receipt(root, 4, "disconnect")
            den.see("Send uncertain; check Roam before resending")
            retained(den, "lost-B-edit")
            command(den, "qa")
            den.see("Unsent Pi work")
            command(den, "qa!")
            den.finish()
            reaped(den, root)
            assert routes(root, "send") == [(REVIEW_B, 1), (REVIEW_A, 2), (REVIEW_B, 4)]
            assert routes(root, "abort") == [(REVIEW_A, 3)]


def queue_state(root, version, recipient, steering=(), follow_up=()):
    target = root / "queue.json"
    next_state = root / "queue.next"
    next_state.write_text(json.dumps({"version": version, "recipient": recipient,
                                      "steering": steering, "followUp": follow_up}))
    next_state.replace(target)


def paste(text):
    return b"\x1b[200~" + text.encode() + b"\x1b[201~"


def choose_agent(den, key):
    command(den, "piagents")
    den.see("Pi agents")
    den.send(key.encode() + b"\r" + b"\x19" + REPEAT_SEND)
    den.see("Fixture transcript for " + key)


def queue_reader(binary, parent):
    with case(parent, "queue-reader") as root:
        (root / "watch-queue").touch()
        recipient = "conversation-" + TICKET
        queue_state(root, 1, recipient, ["old-steer-cc32", QUEUE_STEER], ["server-follow-968a"])
        with start(binary, root, "--agent", rows=29) as den:
            den.see("running @main")
            den.see("Independent body")
            den.send(b"i" + paste(QUEUE_LOCAL + "\nseparate prompt body") + ESC + b"ggll")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            command(den, "piqueue", b"\x19" + paste(":qa!\r"))
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.see("Steer · Roam · " + QUEUE_STEER)
            den.see("Follow-up · Roam · server-follow-968a")
            display = den.screen.display
            line = lambda text: next(i for i, row in enumerate(display) if text in row)
            assert line("Independent body") < line(QUEUE_STEER) < line("server-follow-968a") < line(QUEUE_LOCAL), display
            den.send(paste(":piclose!\n:piabort\n") + b"\x19\x07\r")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"/" + QUEUE_STEER.encode() + b"\r")
            den.cursor_on("Q")
            den.send(b"vll")
            den.status("VISUAL", dirty=False, buffer="Pi queue")
            queue_state(root, 2, recipient, [QUEUE_STEER], [QUEUE_FOLLOW, "\x1b]52;c;QUEUE_HAZARD\x07safe"])
            den.wait(lambda: any(r.get("version") == 2 for r in wire(root, meta=True)), "new queue sent")
            den.read(0.1)
            den.status("VISUAL", dirty=False, buffer="Pi queue")
            assert any("old-steer-cc32" in row for row in den.screen.display), den.screen.display
            after = len(den.output)
            den.send(b'"+y')
            den.wait(lambda: b64encode(b"Q-s") in den.output[after:], "exact queue Visual yank")
            den.see(QUEUE_FOLLOW)
            den.cursor_on("Q")
            assert not any("old-steer-cc32" in row for row in den.screen.display)
            assert b"QUEUE_HAZARD" not in den.output
            den.send(b"dd")
            den.see("Pi queue is read-only")
            den.send(b"j0")
            den.cursor_on("F")
            command(den, "w")
            den.see("Pi buffers stay in memory")
            command(den, "close", b"\x19")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            den.send(b"  u")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"  ")
            den.wait(lambda: "pace Space" in den.screen.display[-1], "partial Pi chord")
            den.resize(96, 7)
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            den.see(QUEUE_LOCAL)
            assert not any(QUEUE_FOLLOW in row for row in den.screen.display), den.screen.display
            den.send(b"a" + ESC)  # Cannot finish a hidden queue's Space Space a.
            command(den, "piqueue", b"\x19")
            den.see("Pi queue needs more room")
            assert actions(den, root, 1) == [op(root)]
            den.resize(22, 18)
            den.status("NORMAL", dirty=False, position="1:3")
            den.see("Pi prompt")
            den.send(b"  u")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.resize(154, 28)
            den.see(QUEUE_FOLLOW)
            canceled = "slow-queue-cancel"
            queue_state(root, 3, "conversation-" + canceled, ["canceled-queue-9df5"])
            command(den, "pi " + canceled, b"\x19")
            assert actions(den, root, 2)[-1] == op(root, canceled)
            den.send(ESC)
            den.see("Pi attachment canceled; draft kept")
            (root / ("attach-" + canceled)).touch()
            pid = [r["pid"] for r in wire(root, meta=True) if r.get("event") == "spawn"][-1]
            den.wait(lambda: no_pid(pid), "canceled queue bridge reaped")
            assert b"canceled-queue-9df5" not in den.output
            den.see(QUEUE_FOLLOW)
            den.send(b"  u")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            den.send(b"\x19")
            assert actions(den, root, 3)[-1] == {
                "type": "send", "id": 1, "text": QUEUE_LOCAL + "\nseparate prompt body", "whenBusy": "followUp"}
            receipt(root, 1)
            den.see("Accepted by Roam")
            command(den, "piclose")
            den.see("Pi detached (no Stop sent)")
            reaped(den, root)
            assert actions(den, root, 3)[:2] == [op(root), op(root, canceled)]
            assert not routes(root, "abort")
            command(den, "qa")
            den.finish()


def queue_recovery(binary, parent):
    with case(parent, "queue-recovery") as root:
        queue_state(root, 1, REVIEW_A, ["A-only-server-926e"], ["A-followup-39f3"])
        with start(binary, root, "--agent", columns=182, rows=34) as den:
            den.see("running @main")
            choose_agent(den, REVIEW_A)
            command(den, "piqueue")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"/A-only-server\r")
            den.cursor_on("A")
            command(den, "pirecover", b"\x19")
            den.see("Select a local draft; Roam queue rows are read-only")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"i" + paste(QUEUE_SUBMISSION) + ESC + b"\x07")
            request = actions(den, root, 3)[-1]
            assert request == {"type": "send", "id": 1, "text": QUEUE_SUBMISSION, "whenBusy": "steer"}, request
            command(den, "piqueue")
            den.see("A-only-server-926e")
            command(den, "pirecover")
            den.see("Recover into an empty Pi prompt with no request pending")
            receipt(root, 1, "error")
            den.see("Send not confirmed")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            # This edit occurs after the negative receipt. The submitted
            # revision is still available, distinct from the edited draft.
            den.send(b"olate-A-after-receipt" + ESC)
            den.see("late-A-after-receipt")
            choose_agent(den, REVIEW_B)
            den.see("@reviewer [" + REVIEW_B + "]")
            den.wait(lambda: not any("A-only-server-926e" in row for row in den.screen.display), "retired A queue")
            den.send(b"  u")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"/Unconfirmed Steer\r")
            den.cursor_on("U")
            den.see("[" + TICKET + " / " + REVIEW_A + "] · Return to origin")
            command(den, "pirecover", b"\x19" + paste("not adopted"))
            den.see("No matching Pi recovery for this recipient")
            command(den, "pirecover")  # The same stale row still cannot target B.
            den.see("No matching Pi recovery for this recipient")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"\x19")
            den.see("Roam draft is empty")
            assert routes(root, "send") == [(REVIEW_A, 1)]
            command(den, "piqueue")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"/Inactive draft\r")
            den.cursor_on("I")
            command(den, "pirecover", b"\x19" + REPEAT_SEND)
            assert actions(den, root, 5)[-1] == {"type": "select", "key": REVIEW_A}
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.see("late-A-after-receipt")
            command(den, "pirecover", b"\x19" + paste("must not send or edit"))
            den.see("Recover into an empty Pi prompt with no request pending")
            assert routes(root, "send") == [(REVIEW_A, 1)]
            den.send(b"  u")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"/Unconfirmed Steer\r")
            den.see(":pirecover into empty prompt")
            command(den, "pirecover")
            den.see("Recover into an empty Pi prompt with no request pending")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"ggdG")
            command(den, "piqueue")
            den.status("NORMAL", dirty=False, buffer="Pi queue")
            den.send(b"/Unconfirmed Steer\r")
            den.cursor_on("U")
            command(den, "pirecover", b"\x19" + paste("not adopted"))
            den.see("Recovered; check Roam before resending")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert routes(root, "send") == [(REVIEW_A, 1)]
            den.send(b"\x19")
            resent = actions(den, root, 6)[-1]
            assert resent == {**request, "id": 2, "whenBusy": "followUp"}, resent
            den.send(b"onew work after recovered send" + ESC)
            receipt(root, 2, "disconnect")
            den.see("detached @reviewer")
            den.see("Pi queue · detached")
            assert not any("A-only-server-926e" in row or "Unconfirmed Steer" in row for row in den.screen.display)
            command(den, "qa")
            den.see("Unsent Pi work")
            command(den, "piclose keep")
            den.see("drafts kept in memory (no Stop sent)")
            reaped(den, root)
            command(den, "qa!")
            den.finish()
            assert routes(root, "send") == [(REVIEW_A, 1), (REVIEW_A, 2)]
            assert not routes(root, "abort")


def quote_path(path):
    return "".join("\\" + ch if ch in r"\`*_[]<>&" else ch for ch in str(path))


def quote(source, body, fence="~~~"):
    newline = "" if body.endswith("\n") else "\n"
    return f"Annotation from {source}:\n\n{fence}\n{body}{newline}{fence}\n"


def quote_selection(binary, parent):
    with case(parent, "quote-selection") as root:
        source = root / "work" / "quote [source]_file.txt"
        disk = "disk 🧪 text\r\n~~~~~\r\nx\x1b]52;quote-unsafe\x07\r\nuntouched\r\n"
        source.write_bytes(disk.encode())
        label = f"{quote_path(source)}:1-3"
        original_quote = quote(label, f"{QUOTE_LIVE} disk 🧪 text\r\n~~~~~\r\nx?]52;quote-unsafe?\r\n", "~~~~~~")
        edited = (QUOTE_PROSE + "\n\n" + original_quote).replace(QUOTE_LIVE, QUOTE_EDIT)
        with start(binary, root, source.name, columns=150, rows=34) as den:
            den.send(b'gg"ayw  p')
            den.see("running @main")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"i" + QUOTE_PROSE.encode() + ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"ggI" + QUOTE_LIVE.encode() + b" " + ESC + b"ggV2j")
            den.status("VISUAL LINE", dirty=True, buffer=source.name, position="3:1")
            den.send(b"  " + REPEAT_A)
            den.see("pace Space")
            assert actions(den, root, 1) == [op(root)]
            den.send(b"a" + SEND_KEYS + b"  a")
            den.see("Quote added to Pi draft; nothing sent")
            den.status("VISUAL LINE", dirty=True, buffer=source.name, position="3:1")
            assert source.read_bytes() == disk.encode() and actions(den, root, 1) == [op(root)]
            assert b"\x1b]52;quote-unsafe" not in den.output

            # The source's named register and local edit are intact. The put
            # is an ordinary source edit, independent of the draft transaction.
            den.send(ESC + b'gg0"aP')
            den.see("disk " + QUOTE_LIVE)
            den.send(b"ugt")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.see(QUOTE_PROSE)
            folded = r"quote \[source\]\_file.txt:1-3"
            den.see(folded)
            assert not any(QUOTE_LIVE + " disk" in row or "~~~~~~" in row for row in den.screen.display)
            assert actions(den, root, 1) == [op(root)]
            den.send(b"u")
            den.see(QUOTE_PROSE)
            den.wait(lambda: not any(folded in row for row in den.screen.display), "quote undone")
            den.send(b"\x12")
            den.see(folded)
            den.send(b"3GK")
            den.see("Pi quote · read-only")
            den.see(QUOTE_LIVE + " disk")
            den.send(b"K")
            den.see("Edit Pi quote")
            den.send(b"0ciw" + QUOTE_EDIT.encode() + ESC)
            den.see(QUOTE_EDIT + " disk")
            den.see("PI QUOTE · NORMAL")
            den.send(ESC)
            den.see("Pi quote edited; nothing sent")

            # Leave and reselect the real recipient. Undo/redo remains local
            # to that draft and no selection or queued send is carried over.
            den.send(b"  g")
            den.see("Pi agents")
            den.send(REVIEW_B.encode() + b"\r" + SEND_KEYS)
            den.see("idle @reviewer [" + REVIEW_B + "]")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert not any(QUOTE_EDIT in row for row in den.screen.display)
            den.send(b"  b" + SEND_KEYS)
            den.see("running @main")
            retained(den, folded)
            den.send(b"uK")
            den.see(QUOTE_LIVE + " disk")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"\x12K")
            den.see(QUOTE_EDIT + " disk")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert actions(den, root, 3) == [op(root), {"type": "select", "key": REVIEW_B},
                                             {"type": "select", "key": "conversation-" + TICKET}]
            den.send(b"\x19")
            request = actions(den, root, 4)[-1]
            assert request == {"type": "send", "id": 1, "text": edited, "whenBusy": "followUp"}, request
            den.see("Waiting for receipt")

            # Reuse a characterwise passage from the displayed transcript.
            # Adding it after Send must outrun the late acknowledgment.
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            den.send(b"gg/Independent body\r")
            den.cursor_on("I")
            den.send(b"v$")
            den.status("VISUAL", dirty=False, buffer="Pi transcript")
            location = den.screen.display[-1].strip().split()[-1]
            line = int(location.split(":")[0])
            den.send(b"  a" + SEND_KEYS)
            den.see("Quote added to Pi draft; nothing sent")
            den.status("VISUAL", dirty=False, buffer="Pi transcript", position=location)
            receipt(root, 1)
            den.see("Accepted; newer draft kept")
            den.send(ESC + b"  i")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"GkK")
            den.see("Independent body")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            transcript_label = f"Pi transcript {TICKET} / conversation-{TICKET} (displayed):{line}"
            exact = edited + "\n\n" + quote(transcript_label, "Independent body")
            den.send(b"\x07")
            wanted = {"type": "send", "id": 2, "text": exact, "whenBusy": "steer"}
            assert actions(den, root, 5)[-1] == wanted
            receipt(root, 2, "error")
            den.see("Send not confirmed")
            den.send(b"GkK")
            den.see("Independent body")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert not routes(root, "abort")

            # Normal's identical chord is still Stop, but never on a repeat.
            den.send(b"  " + REPEAT_A + REPEAT_SEND)
            den.see("pace Space")
            assert len(actions(den, root, 5)) == 5
            den.send(b"a" + SEND_KEYS)
            den.see("Stop accepted by Roam")
            assert actions(den, root, 6)[-1] == {"type": "abort", "id": 3}
            assert routes(root, "send") == [("conversation-" + TICKET, 1), ("conversation-" + TICKET, 2)]
            assert source.read_bytes() == disk.encode()
            command(den, "qa!")
            den.finish()
        reaped(den, root)


def quote_choices(binary, parent):
    with case(parent, "quote-choices") as root:
        source = root / "work" / "many.txt"
        row = "é🧪ABC\r\n"
        disk = row * 12000
        source.write_bytes(disk.encode())
        label = f"{quote_path(source)}:1-12000"
        opening = "seed\n\n"
        with start(binary, root, source.name, columns=150, rows=27) as den:
            den.send(b"  p")
            den.see("running @main")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"iseed" + ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"ggI" + QUOTE_DIRTY.encode() + b" " + ESC + b"ggVG  ae" + SEND_KEYS)
            den.see("e  Add excerpt from start")
            den.see("r  Add file and lines only")
            den.see("Unsaved text omitted; lines may differ")
            assert actions(den, root, 1) == [op(root)]
            den.send(REPEAT_E + REPEAT_R + SEND_KEYS + b"  a")
            den.see("Nothing will be sent")
            den.resize(140, 6)
            den.see("Resize to see Pi quote choices")
            den.send(b"r" + SEND_KEYS)
            den.resize(150, 27)
            den.see("Unsaved text omitted; lines may differ")
            den.send(REPEAT_R + b"e" + ESC + SEND_KEYS)
            den.see("Pi quote canceled; draft kept")
            den.status("VISUAL LINE", dirty=True, buffer=source.name)
            assert actions(den, root, 1) == [op(root)]
            den.send(ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.see("seed")
            den.send(b"\x19")
            assert actions(den, root, 2)[-1] == {"type": "send", "id": 1, "text": "seed", "whenBusy": "followUp"}
            receipt(root, 1)
            den.see("Accepted by Roam")

            den.send(b"iseed" + ESC + b"gtggVG  a")
            den.see("r  Add file and lines only")
            den.send(b"r" + REPEAT_R + SEND_KEYS)
            den.see("Quote added to Pi draft; nothing sent")
            assert actions(den, root, 2)[-1]["text"] == "seed"
            den.send(ESC + b"gtgg")
            den.see("File: ")
            den.send(b"\x19")
            ref = opening + f"File: {label} (live lines; unsaved edits omitted)\n"
            assert actions(den, root, 3)[-1] == {"type": "send", "id": 2, "text": ref, "whenBusy": "followUp"}
            receipt(root, 2)
            den.see("Accepted by Roam")

            den.send(b"iseed" + ESC + b"gtggVG  a")
            den.see("e  Add excerpt from start")
            den.send(b"e" + REPEAT_E + SEND_KEYS)
            den.see("Quote added to Pi draft; nothing sent")
            assert actions(den, root, 3)[-1]["text"] == ref
            den.send(ESC + b"gt3GK")
            den.see("many.txt:1-12000 (excerpt)")
            den.see(QUOTE_DIRTY)
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"\x19")
            sent = actions(den, root, 4)[-1]
            label += " (excerpt)"
            body = QUOTE_DIRTY + " " + disk
            # Independent quote oracle. A multibyte scalar or CRLF may be the
            # next unit that cannot fit. Never allow a dangling CR or replacement.
            room = 8192 - len((opening + quote(label, "")).encode()) + 1
            end = 0
            while True:
                step = 2 if body[end:end + 2] == "\r\n" else 1
                probe = body[:end + step]
                if len(probe.encode()) + (not probe.endswith("\n")) > room:
                    break
                end += step
            exact = opening + quote(label, body[:end])
            assert sent == {"type": "send", "id": 3, "text": exact, "whenBusy": "followUp"}, sent["text"][:200]
            assert len(exact.encode()) <= 8192 and source.read_bytes() == disk.encode()
            assert not routes(root, "abort")
            receipt(root, 3)
            den.see("Accepted by Roam")

            # A full draft has no hidden fallback, even when the file itself
            # could otherwise be referenced. A refused quote is not an edit.
            den.send(b"i" + paste(("B" * 63 + "\n") * 1024) + ESC)
            den.see("65536 B / ")
            den.send(b"gt")
            den.status("NORMAL", dirty=True, buffer=source.name)
            den.send(b"ggV  a" + SEND_KEYS)
            den.see("Quote won't fit Roam's 8 KiB limit")
            den.status("VISUAL LINE", dirty=True, buffer=source.name)
            den.send(ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.see("65536 B / ")
            den.send(b"u")
            den.wait(lambda: "65536 B / " not in den.screen.display[-1], "full paste undone")
            den.send(b"\x19")
            den.see("Roam draft is empty")
            assert len(actions(den, root, 4)) == 4
            command(den, "qa!")
            den.finish()
        reaped(den, root)


def quote_stale_choices(binary, parent):
    with case(parent, "quote-stale") as root:
        (root / "long-transcript").touch()
        with start(binary, root, "--agent", columns=150, rows=28) as den:
            den.see("running @main")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"i" + QUOTE_PROSE.encode() + ESC + b"\x19")
            assert actions(den, root, 2)[-1]["text"] == QUOTE_PROSE
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            den.send(b"ggVG  a")
            den.see("e  Add excerpt from start")
            assert not any("file and lines" in row for row in den.screen.display)
            den.send(b"r" + SEND_KEYS)
            den.see("Nothing will be sent")
            receipt(root, 1)
            den.see("Accepted by Roam")
            den.send(b"e" + SEND_KEYS)
            den.see("Pi draft changed or is not ready; quote canceled")
            den.status("VISUAL LINE", dirty=False, buffer="Pi transcript")
            den.send(ESC + b"  i")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"\x19")
            den.see("Roam draft is empty")
            assert len(actions(den, root, 2)) == 2
            command(den, "qa")
            den.finish()
        reaped(den, root)



def quote_overlay(binary, parent):
    with case(parent, "quote-overlay") as root:
        source = root / "work" / "overlay.txt"
        disk = ("Start " + "word " * 36 + "wrapped-end\n" +
                "".join(f"row-{i:02} body\n" for i in range(24)) + "last-snapshot-row\n")
        source.write_bytes(disk.encode())
        label = f"{quote_path(source)}:1-26"
        prefix = QUOTE_PROSE + "\n\n"
        original = prefix + quote(label, disk)
        tail = "~~~~~\n" + QUOTE_EDIT
        edited = prefix + quote(label, tail, "~~~~~~")
        empty = prefix + quote(label, "")
        delivery_only = b"\x19\x07" + REPEAT_SEND
        with start(binary, root, source.name, columns=102, rows=28) as den:
            den.send(b"  p")
            den.see("running @main")
            den.send(b"i" + QUOTE_PROSE.encode() + ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"ggVG  a")
            den.see("Quote added to Pi draft; nothing sent")
            den.send(ESC + b"gt3G")
            den.see("overlay.txt:1-26")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert not any("wrapped-end" in row or "last-snapshot-row" in row for row in den.screen.display)
            den.send(b"l$^g_")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            den.send(b"j")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="4:1")
            den.send(b"k\x19")
            assert actions(den, root, 2)[-1] == {"type": "send", "id": 1, "text": original, "whenBusy": "followUp"}

            # The fake sends a mismatched receipt before the real one.
            den.see("Waiting for receipt")
            den.send(b"K\x1b[75;1:2u" + SEND_KEYS)
            den.see("Pi quote · read-only")
            den.see("Start word")
            den.resize(47, 19)
            den.see("Pi quote · read-only")
            den.send(b"j")
            den.wait(lambda: den.screen.display[-1].strip().endswith("1:46") or
                     (den.screen.display[-1].strip().split()[-1].startswith("1:") and
                      not den.screen.display[-1].strip().endswith("1:1")),
                     "peek cursor follows the wrapped first logical line")
            den.send(b"G")
            den.see("last-snapshot-row")
            den.send(b"dd" + delivery_only)
            den.see("Pi quote · read-only")
            den.see("last-snapshot-row")
            assert len(actions(den, root, 2)) == 2

            # Edit the snapshot, not the source. A valid late acknowledgment
            # must leave both the old wire draft and the private overlay alone.
            den.resize(102, 28)
            den.see("Pi quote · read-only")
            den.send(b"K")
            den.see("Edit Pi quote")
            den.send(b"ggVGc" + paste(tail))
            den.see(QUOTE_EDIT)
            receipt(root, 1)
            den.see("Accepted; newer draft kept")
            den.see("Edit Pi quote")
            den.send(delivery_only + b"\x13")  # send/steer/keep do not target the parent
            den.send(ESC)
            den.see("PI QUOTE · NORMAL")
            den.resize(10, 4)
            den.send(ESC + delivery_only)
            den.resize(102, 28)
            den.see("Edit Pi quote")
            den.send(ESC + SEND_KEYS + b"  a")
            den.see("Pi quote edited; nothing sent")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert len(actions(den, root, 2)) == 2 and not routes(root, "abort")

            # Deletion is of the complete row. Undo/redo must preserve both
            # versions of the quote and leave the prose on its original row.
            den.send(b"dd")
            den.wait(lambda: not any("overlay.txt:1-26" in row for row in den.screen.display), "fold deleted")
            den.see(QUOTE_PROSE)
            den.send(b"u")
            den.see("overlay.txt:1-26")
            den.send(b"\x12")
            den.wait(lambda: not any("overlay.txt:1-26" in row for row in den.screen.display), "fold deletion redone")
            den.send(b"u\x19")
            assert actions(den, root, 3)[-1] == {"type": "send", "id": 2, "text": edited, "whenBusy": "followUp"}
            receipt(root, 2, "error")
            den.see("Send not confirmed")

            # Growth isn't truncated to fit. Cancel in Insert, then reject
            # an oversize committed edit and cancel from Normal as well.
            den.send(b"K")
            den.see("Pi quote · read-only")
            den.send(b"K")
            den.see("Edit Pi quote")
            den.send(b"ggVGccanceled")
            den.see("canceled")
            den.send(b"\x03" + SEND_KEYS)
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            den.send(b"K")
            den.see(QUOTE_EDIT)
            den.send(b"K")
            den.see("Edit Pi quote")
            den.send(b"ggVGc" + paste("🧪" * 2048) + ESC)
            den.see("PI QUOTE · NORMAL")
            den.send(ESC)
            den.see("Quote edit exceeds Roam")
            den.send(b"\x03" + SEND_KEYS)
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert len(actions(den, root, 3)) == 3

            den.send(b"K")
            den.see(QUOTE_EDIT)
            den.send(b"K")
            den.see("Edit Pi quote")
            den.send(b"ggVGd")
            den.wait(lambda: not any(QUOTE_EDIT in row for row in den.screen.display), "snapshot body cleared")
            den.send(ESC)
            den.see("overlay.txt:1-26 (empty)")
            den.send(b"\x19")
            assert actions(den, root, 4)[-1] == {"type": "send", "id": 3, "text": empty, "whenBusy": "followUp"}
            receipt(root, 3)
            den.see("Accepted by Roam")
            command(den, "pirecover")
            den.see("Recovered; check Roam")
            den.send(b"3GK")
            den.see(QUOTE_EDIT)
            assert len(actions(den, root, 4)) == 4 and not routes(root, "abort")
            den.send(ESC)
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert source.read_bytes() == disk.encode()
            command(den, "qa!")
            den.finish()
        reaped(den, root)


def no_clipboard(root, den):
    assert not (root / "unexpected-clipboard").exists()
    assert b"\x1b]5522;" not in den.output and b"\x1b]52;" not in den.output


def clipboard_tripwires(root):
    for name in ("wl-paste", "xclip", "pbpaste", "wl-copy", "pbcopy"):
        tool = root / "bin" / name
        tool.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                        f"Path({str(root / 'unexpected-clipboard')!r}).touch()\nraise SystemExit(90)\n")
        tool.chmod(0o700)


def register_filter(den, name, ratio):
    # Use a literal slot query so punctuation and similarly shaped slots do
    # not compete. Confirm only after the actual displayed result settles.
    den.send(b"\x14\x14" + paste(f"[{name}]"))
    den.see("Exact")
    den.see(ratio)
    den.read(0.06)


def picker_closed(den):
    den.wait(lambda: not any("Registers" in row for row in den.screen.display[:-1]), "picker closed")
    den.read(0.06)


def plain_register_picker(binary, parent):
    with case(parent, "plain-registers", override=None, node=False) as root:
        clipboard_tripwires(root)
        work = root / "work"
        source = work / "source.txt"
        target = work / "target.txt"
        raw = "界x\nLineKept\nX1\nX2\nsafePreview\x1b]5522;fake\x07\u009b\u202e\n".encode()
        base = b"ab\r\nq\r\n"
        source.write_bytes(raw)
        target.write_bytes(base)
        with start(binary, root, source.name, columns=150, rows=34) as den:
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b'gg"ayl2G"byy3G0l\x16j"cy5G"dyy')
            den.status("NORMAL", dirty=False, buffer=source.name, position="5:1")
            den.send(b's"')
            den.see("Registers")
            den.see("[a] Char")
            den.see("[b] Line")
            den.see("[c] Block")
            den.send(paste("safePreview"))
            den.see("2/5")
            den.see("safePreview�]5522;fake���")
            den.send(ESC + b":qa!\r")
            picker_closed(den)
            den.status("NORMAL", dirty=False, buffer=source.name)

            command(den, "e target.txt")
            den.status("NORMAL", dirty=False, buffer=target.name, position="1:1")
            # An Enter queued behind Ex or a search cannot put a row that was
            # not shown yet. A held key in a rendered picker cannot either.
            command(den, "reg", b"\r")
            den.see("Registers")
            register_filter(den, "a", "1/5")
            den.send(REPEAT_PUT)
            den.see("[a] Char")
            den.send(b"\r" + b":w\r")
            den.status("NORMAL", dirty=True, buffer=target.name)
            assert target.read_bytes() == base
            den.see("a界b")
            command(den, "w")
            den.wait(lambda: target.read_bytes() == "a界b\r\nq\r\n".encode(), "characterwise put saved explicitly")
            den.send(b"ugg")
            den.status("NORMAL", dirty=True, buffer=target.name, position="1:1")

            command(den, "registers")
            den.see("Registers")
            register_filter(den, "b", "1/5")
            den.send(b"\r")
            picker_closed(den)
            den.see("LineKept")
            command(den, "w")
            den.wait(lambda: target.read_bytes() == b"ab\r\nLineKept\r\nq\r\n", "linewise put uses CRLF")
            den.send(b"ugg0l")
            den.status("NORMAL", dirty=True, buffer=target.name, position="1:2")

            den.send(b's"')
            den.see("Registers")
            register_filter(den, "c", "1/5")
            den.send(b"\r")
            picker_closed(den)
            den.see("ab1")
            den.see("q 2")
            command(den, "w")
            den.wait(lambda: target.read_bytes() == b"ab1\r\nq 2\r\n", "rectangular put padded the short row")
            den.send(b"u")
            den.see("ab")
            command(den, "w")
            den.wait(lambda: target.read_bytes() == base, "one undo restores both block rows")

            den.send(b's"')
            den.see("Registers")
            register_filter(den, "d", "1/5")
            den.send(REPEAT_CLEAR)
            den.see("[d] Line")
            den.send(b"\x04")
            den.see("0/4")
            den.send(ESC)
            picker_closed(den)

            den.send(b's"')
            den.see("Registers")
            den.see("4/4")
            den.send(b"\x1b[O\r")
            picker_closed(den)
            den.send(b"\x1b[I")
            den.status("NORMAL", dirty=False, buffer=target.name)
            assert target.read_bytes() == base

            den.send(b's"')
            den.see("Registers")
            register_filter(den, "a", "1/4")
            den.send(b"\r\x03")
            picker_closed(den)
            den.status("NORMAL", dirty=False, buffer=target.name)

            den.send(b's"')
            den.see("Registers")
            den.resize(4, 34)
            den.read(0.1)
            den.send(b"\r\x04")
            den.resize(150, 34)
            den.see("4/4")
            den.send(paste(REG_QUERY_SECRET))
            den.see("0/4")
            den.send(b"\x03")
            picker_closed(den)
            no_clipboard(root, den)
            command(den, "qa")
            den.finish()
        assert source.read_bytes() == raw and target.read_bytes() == base
        assert wire(root) == []
        with start(binary, root, target.name, columns=150, rows=34) as den:
            den.status("NORMAL", dirty=False)
            den.send(b's"')
            den.see("No results")
            den.see("0/0")
            den.send(ESC)
            picker_closed(den)
            command(den, "qa")
            den.finish()


def stashed_draft_register(binary, parent):
    with case(parent, "stashed-draft") as root:
        clipboard_tripwires(root)
        source = root / "work" / "stash-source.txt"
        disk = b"fixture on disk\r\nsecond row\r\n"
        source.write_bytes(disk)
        label = f"{quote_path(source)}:1"
        with start(binary, root, source.name, columns=150, rows=34) as den:
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b'gg"ayy  p')
            den.see("running @main")
            choose_agent(den, REVIEW_A)
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"i" + STASH_HEAD.encode() + ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"ggI" + STASH_BODY.encode() + b" " + ESC + b"ggV  a")
            den.see("Quote added to Pi draft; nothing sent")
            den.send(ESC + b"gt")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.see("stash-source.txt:1")
            den.send(b"GA" + STASH_TAIL.encode() + " 🧪".encode() + b"\r" + ESC)
            den.see(STASH_TAIL)

            # A pending recipient handoff cannot stash (or submit) the draft.
            command(den, "pi slow-stash", SEND_KEYS)
            den.see("connecting @reviewer")
            assert actions(den, root, 3)[-1] == op(root, "slow-stash")
            command(den, "pistash", SEND_KEYS)
            den.see("Wait for the pending Pi request")
            retained(den, STASH_HEAD)
            den.send(ESC)
            den.see("attachment canceled; draft kept")
            den.see("running @reviewer")
            assert actions(den, root, 3)[-1] == op(root, "slow-stash")

            command(den, "pistash", SEND_KEYS)
            den.see("Stashed Pi draft in [b]")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in den.screen.display)
            den.send(b"u")
            retained(den, STASH_HEAD)
            den.see("stash-source.txt:1")
            den.see(STASH_TAIL)
            den.send(b's"')
            den.see("Registers")
            register_filter(den, "b", "1/3")
            den.send(b"\x04")
            den.see("0/2")
            den.send(ESC)
            picker_closed(den)

            den.send(b"  " + REPEAT_STASH)
            den.see("pace Space")
            den.send(b"z" + SEND_KEYS)
            den.see("Stashed Pi draft in [b]")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert actions(den, root, 3)[-1] == op(root, "slow-stash")

            # It is a rich register, not plain text that can leak into a file.
            den.send(b"gt")
            den.status("NORMAL", dirty=True, buffer=source.name)
            den.send(b's"')
            den.see("Registers")
            register_filter(den, "b", "1/3")
            den.send(b"\r")
            den.see("This buffer cannot hold source annotations")
            den.send(ESC)
            picker_closed(den)
            den.status("NORMAL", dirty=True, buffer=source.name, position="1:1")
            assert source.read_bytes() == disk

            den.send(b"gt")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer="Pi transcript")
            command(den, "registers")
            den.see("Registers need a focused editable buffer")
            den.send(b"  i")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            command(den, "pi " + OTHER, SEND_KEYS)
            den.see("idle @main [" + OTHER)
            choose_agent(den, REVIEW_B)
            den.see("idle @reviewer [" + REVIEW_B)
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in den.screen.display)
            assert actions(den, root, 5)[-2:] == [op(root, OTHER), {"type": "select", "key": REVIEW_B}]

            # Filter for prose on the third part of the preview, not just
            # the slot or first line. Put is one undoable edit and not a send.
            command(den, "reg")
            den.see("Registers")
            den.send(paste(STASH_TAIL))
            den.see("1/3")
            den.see(STASH_TAIL)
            den.read(0.06)
            den.send(b"\r" + SEND_KEYS + b"  a:w\r")
            picker_closed(den)
            retained(den, STASH_HEAD)
            den.see(STASH_TAIL)
            den.see("stash-source.txt:1")
            assert not routes(root, "send") and not routes(root, "abort")
            den.send(b"u")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in den.screen.display)
            den.send(b's"')
            den.see("Registers")
            register_filter(den, "b", "1/3")
            den.send(b"\r")
            picker_closed(den)
            retained(den, STASH_HEAD)
            den.send(b"gg2jK")
            den.see("Pi quote · read-only")
            den.see(STASH_BODY)
            den.send(b"K")
            den.see("Edit Pi quote")
            den.send(b"0ciW" + STASH_EDIT.encode() + ESC)
            den.see(STASH_EDIT + " fixture")
            den.send(ESC + SEND_KEYS)
            den.see("Pi quote edited; nothing sent")
            den.status("NORMAL", dirty=False, buffer="Pi prompt")
            no_clipboard(root, den)
            assert len(actions(den, root, 5)) == 5
            den.send(b"\x19")
            body = f"{STASH_EDIT} fixture on disk\r\n"
            expected = STASH_HEAD + "\n\n" + quote(label, body) + STASH_TAIL + " 🧪\n"
            assert actions(den, root, 6)[-1] == {"type": "send", "id": 1, "text": expected, "whenBusy": "followUp"}
            den.see("Waiting for receipt")
            command(den, "pistash")
            den.see("Wait for the pending Pi request")
            command(den, "registers")
            den.see("no pending handoff or receipt")
            receipt(root, 1)
            den.see("Accepted by Roam")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert routes(root, "send") == [(REVIEW_B, 1)] and not routes(root, "abort")

            command(den, "pi " + TICKET)
            den.see("running @main")
            choose_agent(den, REVIEW_A)
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in den.screen.display), "stash duplicated into retained drafts"
            command(den, "qa!")
            den.finish()
        reaped(den, root)
        assert source.read_bytes() == disk


def full_draft_registers(binary, parent):
    with case(parent, "full-registers") as root:
        clipboard_tripwires(root)
        source = root / "work" / "named.txt"
        source.write_text("original\n")
        with start(binary, root, source.name, columns=150, rows=34) as den:
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"".join(b'"' + bytes([ch]) + b"yy" for ch in range(ord("a"), ord("z") + 1)) + b"  p")
            den.see("running @main")
            den.send(b"i" + STASH_HEAD.encode() + ESC + b"  z" + SEND_KEYS)
            den.see("All named registers are occupied")
            retained(den, STASH_HEAD)
            assert actions(den, root, 1) == [op(root)]
            den.send(b"u")
            den.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in den.screen.display)
            den.send(b"\x12")
            retained(den, STASH_HEAD)
            den.send(b's"')
            den.see("Registers")
            register_filter(den, "m", "1/27")
            den.send(b"\x04")
            den.see("0/26")
            den.send(ESC)
            picker_closed(den)
            command(den, "pistash", SEND_KEYS)
            den.see("Stashed Pi draft in [m]")
            assert actions(den, root, 1) == [op(root)]
            no_clipboard(root, den)
            command(den, "qa")
            den.finish()
        reaped(den, root)
        assert source.read_text() == "original\n"


def review_event(root, version, rows, **fields):
    record = dict(version=version, repository=str(root / "work"), threads=rows) | fields
    path = root / "review-next.json"
    path.write_text(json.dumps(record))
    path.replace(root / "review-snapshot.json")


def review_row(root, ident, path, body, quote, **fields):
    return dict(id=ident, root=str(root / "work"), path=path, body=body, quote=quote,
                side="new", line=2, endLine=2, resolved=False, local=True, draft=False) | fields


def review_inbox(binary, parent):
    git = shutil.which("git")
    assert git, "review fixture needs Git"
    with case(parent, "review-inbox") as root:
        work = root / "work"
        source = work / "source.txt"
        disk = f"header\r\n{INBOX_ANCHOR}\r\nsecond anchor\r\nprivate unsent source\r\n".encode()
        source.write_bytes(disk)
        (work / "moved.txt").write_text("start\nother\nmoved quote\n")
        (work / "ambiguous.txt").write_text("start\nsame\nsame\nsame\n")
        (work / "unloaded.txt").write_text("start\nanchor-unloaded\n")
        (work / "huge.txt").write_bytes(b"first\nlarge quote\n" + b"X" * (4 * 1024 * 1024))
        (root / "outside.txt").write_text("start\noutside source must not open\n")
        link = work / "redirect.txt"
        link.symlink_to(root / "outside.txt")
        git_env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
        subprocess.run([git, "-C", work, "init", "--template=", "-q"], env=git_env, check=True, timeout=5)
        subprocess.run([git, "-C", work, "add", "--", source.name], env=git_env, check=True, timeout=5)
        index = (work / ".git" / "index").read_bytes()
        thread = review_row(root, INBOX_ID, source.name, INBOX_NOTE, f"{INBOX_ANCHOR}\nsecond anchor", endLine=3)
        old = review_row(root, "old-542", "deleted.txt", "deleted-side-discussion", "old quote", side="old")
        unsafe = [
            review_row(root, "move-1", "moved.txt", "relocation is forbidden", "moved quote"),
            review_row(root, "duplicates-2", "ambiguous.txt", "ambiguous span", "same\nsame", endLine=3),
            review_row(root, "symlink-3", link.name, "symlink changed", "outside source must not open"),
            review_row(root, "blank-4", source.name, "missing quote", "  "),
            review_row(root, "large-5", "huge.txt", "large file limit", "large quote"),
        ]
        own = review_row(root, "own-draft-7", source.name, INBOX_DRAFT, INBOX_ANCHOR, draft=True)
        foreign = review_row(root, "foreign-8", "hidden.txt", "FOREIGN THREAD", "hush", local=False)
        resolved = review_row(root, "resolved-9", "unloaded.txt", "unloaded source", "anchor-unloaded", resolved=True)
        review_event(root, 1, [thread, old, *unsafe, own, foreign, resolved])
        with start(binary, root, source.name, columns=150, rows=34) as den:
            editor = "[Quickfix List] [-]"
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"  p")
            den.see("running @main")
            den.send(b"gt  r")
            assert actions(den, root, 2) == [op(root), {"type": "review"}]
            den.see("Waiting for Pi review")
            command(den, "tabnew")  # First watch result isn't allowed to steal focus or fill this tab.
            (root / "review-release").touch()
            den.wait(lambda: any(r.get("event") == "review-view" for r in wire(root, meta=True)), "first watch event")
            den.send(b"\x11")
            den.see("No Quickfix entries in this tab")
            command(den, "tabclose")
            if not any(source.name in row for row in den.screen.display[-1:]):
                den.send(b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            command(den, "pireview all")
            den.status("NORMAL", dirty=False, buffer=editor)
            den.see(INBOX_NOTE)
            den.see("[old] deleted-side-discussion")
            den.see("[draft] Private draft")
            den.see("[resolved] unloaded source")
            assert not any("FOREIGN THREAD" in line for line in den.screen.display)
            assert actions(den, root, 2) == [op(root), {"type": "review"}]

            command(den, "pithread")
            den.see("PI REVIEW")
            den.see(INBOX_ANCHOR)
            latest = thread | {"body": INBOX_LATER + "\n" + "\n".join(f"reply line {n}" for n in range(60))}
            review_event(root, 2, [old, latest, *unsafe, own, resolved])
            den.see(INBOX_LATER)
            den.send(b"\x04" * 8)
            den.see("Original quote:")
            den.send(b"q")
            den.status("NORMAL", dirty=False, buffer=editor, position="1:1")
            den.see(INBOX_NOTE)  # Not reordered or redrawn using latest text.
            den.send(b"j\r")
            den.see("Old-side Pi review")
            command(den, "pithread")
            den.see("old quote")
            den.send(b"q")
            den.status("NORMAL", dirty=False, buffer=editor, position="2:1")
            for message in ("source moved or changed", "Ambiguous Pi review source", "crosses a symlink",
                            "no source quote", "exceeds 4 MiB"):
                den.send(b"j\r")
                den.see(message)
            den.send(b"j")
            command(den, "piask")
            den.see("Use a published Pi review thread")
            command(den, "pithread")
            den.see(INBOX_DRAFT)
            den.send(b"q")
            den.status("NORMAL", dirty=False, buffer=editor)
            den.send(b"Q")
            den.status("NORMAL", dirty=False, buffer=source.name)

            den.send(b"sq\x14\x14" + paste(str(work / "moved.txt")))
            den.see("1/9")
            assert not any("moved quote" in line for line in den.screen.display), den.screen.display
            den.send(b"\t")
            den.see("cannot open as a batch")
            den.send(b"\r")
            den.see("source moved or changed")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"sr")
            den.see("1/9")
            den.send(b"\r")
            den.see("source moved or changed")
            den.send(b"\x03")
            den.status("NORMAL", dirty=False, buffer=source.name)

            # A successful open works through the same bounded worker for a
            # closed file and through the live source path for dirty buffers.
            den.send(b"]Q")
            den.status("NORMAL", dirty=False, buffer="unloaded.txt", position="2:1")
            den.send(b"[Q")
            den.status("NORMAL", dirty=False, buffer=source.name, position="2:1")
            # Exact CRLF line span and uniqueness use the in-memory text.
            # Both saved source and Git index remain untouched.
            den.send(b"ggx[Q")
            den.status("NORMAL", dirty=True, buffer=source.name, position="2:1")
            den.send(b"x[Q")
            den.see("source moved or changed")
            den.send(b"u")
            command(den, "pithread")
            den.see(INBOX_LATER)
            den.send(b"q")
            den.status("NORMAL", dirty=True, buffer=source.name)
            command(den, "pireply " + INBOX_REPLY)
            request = {"type": "reviewReply", "id": 1, "comment": INBOX_ID, "body": INBOX_REPLY}
            assert actions(den, root, 3)[-1] == request
            assert (root / "review-wire.jsonl").read_bytes() == (
                b'{"type":"review"}\n' + json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
            command(den, "piresolve")
            den.see("pending Roam request")
            assert actions(den, root, 3)[-1] == request
            receipt(root, 1)
            den.see("Review draft saved on Roam")
            den.send(b"@:")
            assert actions(den, root, 3)[-1] == request
            command(den, "piresolve")
            assert actions(den, root, 4)[-1] == dict(type="reviewResolve", id=2, comment=INBOX_ID, resolved=True)
            receipt(root, 2)
            den.see("Review resolved on Roam")
            review_event(root, 3, [old, latest | {"resolved": True}, *unsafe, own, resolved])
            command(den, "pithread")
            den.see("new side · resolved")
            den.send(b"q")
            den.status("NORMAL", dirty=True, buffer=source.name)
            command(den, "pireopen")
            assert actions(den, root, 5)[-1] == dict(type="reviewResolve", id=3, comment=INBOX_ID, resolved=False)
            assert (root / "review-wire.jsonl").read_bytes().splitlines(keepends=True)[-2:] == [
                f'{{"type":"reviewResolve","id":2,"comment":"{INBOX_ID}","resolved":true}}\n'.encode(),
                f'{{"type":"reviewResolve","id":3,"comment":"{INBOX_ID}","resolved":false}}\n'.encode(),
            ]
            receipt(root, 3)
            den.see("Review reopened on Roam")
            review_event(root, 4, [old, latest, *unsafe, own, resolved])

            # Same-session selection uses the watch refresh for the new
            # conversation. :piask prepares only the stable thread reference.
            choose_agent(den, REVIEW_A)
            den.see("Fixture transcript for " + REVIEW_A)
            den.see("7 open review(s)")
            den.send(b"gt")
            den.status("NORMAL", dirty=True, buffer=source.name)
            command(den, "piask", SEND_KEYS)
            den.see("Draft for @reviewer")
            den.see("Please check Roam review thread " + INBOX_ID)
            assert not any(INBOX_LATER in line or INBOX_DRAFT in line for line in den.screen.display)
            den.send(b"u")
            den.wait(lambda: not any(INBOX_ID in line for line in den.screen.display), "review reference undone")
            den.send(b"\x12")
            den.see("Please check Roam review thread " + INBOX_ID)
            assert actions(den, root, 6)[-1] == dict(type="select", key=REVIEW_A)
            den.send(b"gt")
            command(den, "piask")
            den.see("Use an empty current agent draft")

            # A changed/removed anchor can't use the original coordinates,
            # and an empty review updates status without replacing the snapshot.
            review_event(root, 5, [thread | {"line": 1, "endLine": 2}])
            den.send(b"gt")
            den.see("1 open review(s)")
            den.send(b"gt")
            den.status("NORMAL", dirty=True, buffer=source.name)
            den.send(b"[Q")
            den.see("Pi review changed")
            review_event(root, 6, [])
            den.send(b"gt")
            den.see("0 open review(s)")
            den.send(b"gt")
            command(den, "pireview")
            den.see("No matching Pi review threads")
            den.send(b"\x11")
            den.see(INBOX_NOTE)
            den.send(b"Q")
            den.status("NORMAL", dirty=True, buffer=source.name)
            command(den, "piclose keep")
            den.see("Pi detached")
            den.send(b"[Q")
            den.see("Pi review changed or unavailable")
            assert actions(den, root, 6)[-1] == dict(type="select", key=REVIEW_A)
            command(den, "qa!")
            den.finish()
        reaped(den, root)
        assert source.read_bytes() == disk
        assert (work / ".git" / "index").read_bytes() == index


def review_guards(binary, parent):
    git = shutil.which("git")
    assert git, "review fixture needs Git"
    with case(parent, "review-guards") as root:
        work = root / "work"
        source = work / "tracked.txt"
        disk = b"header\nanchor-guard\n"
        source.write_bytes(disk)
        git_env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
        subprocess.run([git, "-C", work, "init", "--template=", "-q"], env=git_env, check=True, timeout=5)
        subprocess.run([git, "-C", work, "add", "--", source.name], env=git_env, check=True, timeout=5)
        index = (work / ".git" / "index").read_bytes()
        thread = review_row(root, INBOX_ID, source.name, INBOX_NOTE, "anchor-guard")
        review_event(root, 1, [thread])
        (root / "review-release").touch()
        with start(binary, root, source.name, columns=150, rows=34) as den:
            editor = "[Quickfix List] [-]"
            den.status("NORMAL", dirty=False, buffer=source.name)
            den.send(b"  p")
            den.see("running @main")
            den.send(b"gt  r")
            den.status("NORMAL", dirty=False, buffer=editor)
            den.send(b"\r")
            den.status("NORMAL", dirty=False, buffer=source.name, position="2:1")
            command(den, "pireply " + INBOX_REPLY)
            assert actions(den, root, 3)[-1]["type"] == "reviewReply"
            receipt(root, 1, "error")
            den.see("Review action unconfirmed")
            assert b"private error:" not in den.output
            assert len(wire(root)) == 3

            # A malformed checkout frame clears authority, not the snapshot.
            review_event(root, 2, [thread], repository=str(root))
            den.send(b"gt")
            den.wait(lambda: "Pi prompt" in den.screen.display[-1] and "open review(s)" not in den.screen.display[-1],
                     "review authority removed")
            den.send(b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            command(den, "pireview")
            den.see("watch unavailable; Quickfix unchanged")
            command(den, "pithread")
            den.see("Pi review changed or unavailable")
            review_event(root, 3, [thread])
            den.send(b"gt")
            den.see("1 open review(s)")
            den.send(b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            command(den, "pireply " + INBOX_REPLY)
            assert actions(den, root, 4)[-1]["id"] == 2
            command(den, "piclose keep")
            den.see("Wait for pending Pi Roam requests before detaching")
            receipt(root, 2, "disconnect")
            den.see("Review action uncertain; check Roam before retrying")
            assert len(wire(root)) == 4
            review_event(root, 4, [thread | {"body": INBOX_LATER}])
            command(den, "pi " + TICKET)
            den.see("running @main")
            assert actions(den, root, 5)[-1] == op(root, TICKET)
            den.send(b"gt")
            den.status("NORMAL", dirty=False, buffer=source.name)
            command(den, "pireview")
            den.status("NORMAL", dirty=False, buffer=editor)
            assert actions(den, root, 6)[-1] == {"type": "review"}
            den.see(INBOX_LATER)
            command(den, "qolder")
            den.see(INBOX_NOTE)
            command(den, "pithread")
            den.see("Pi review changed or unavailable")
            den.send(b"\r")
            den.see("Pi review changed or unavailable")
            command(den, "qnewer")
            den.see(INBOX_LATER)
            command(den, "pithread")
            den.see("PI REVIEW")
            den.see(INBOX_LATER)
            den.send(b"q")
            den.status("NORMAL", dirty=False, buffer=editor)
            assert len(wire(root)) == 6
            command(den, "qa!")
            den.finish()
        reaped(den, root)
        assert source.read_bytes() == disk
        assert (work / ".git" / "index").read_bytes() == index


if __name__ == "__main__":
    binary = str(Path(sys.argv[1]).resolve())
    assert os.environ.get("TMPDIR"), "run with a private TMPDIR"
    with tempfile.TemporaryDirectory(prefix="den-pi-offline.") as directory:
        parent = Path(directory).resolve()
        tests = (availability, sends, switching, shutdown, limits, resize, session_choices,
                     staged_session_switch, agent_choices, queue_reader, queue_recovery,
                     quote_selection, quote_choices, quote_stale_choices, quote_overlay,
                     plain_register_picker, stashed_draft_register, full_draft_registers, review_inbox, review_guards)
        selected = sys.argv[2] if len(sys.argv) > 2 else None
        if selected is not None:
            assert any(test.__name__ == selected for test in tests), selected
        for test in tests:
            if selected is None or test.__name__ == selected:
                test(binary, parent)
                print(f"Pi PTY: {test.__name__} passed", flush=True)
