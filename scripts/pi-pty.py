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


spec = importlib.util.spec_from_file_location("marrow_pty", Path(__file__).with_name("interactive-pty.py"))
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

if (root / 'find-transcript').exists():
    messages[1]['content'].append({'type': 'toolCall', 'id':'read-id', 'name':'read', 'arguments':{'path':'sample.txt'}})
    messages[1]['content'].append({'type': 'thinking', 'thinking': 'fixture-thought'})
    messages.append({'role': 'toolResult', 'toolName': 'read', 'toolCallId': 'read-id', 'content': 'sample tool line'})

if (root / 'follow-transcript').exists():
    messages = [
        {'role': 'assistant', 'content': [
            {'type': 'text', 'text': '`docs/my file.md:2:3` [destination](docs/my%20file.md#L3) missing.txt [escape](../work/missing.txt)\n\n'
                'https://fixture.invalid/code.txt#L2 [remote](https://fixture.invalid/code.txt#L3)'},
            {'type': 'toolCall', 'id': 'read-id', 'name': 'read', 'arguments': {'path': 'with spaces.txt'}},
        ]},
        {'role': 'toolResult', 'toolName': 'read', 'toolCallId': 'read-id', 'content': 'printed.txt:2'},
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
    emit(type='view', busy=busy, messages=recent, steering=steering, followUp=follow_up,
         stats=state.get('stats') if state else {})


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
    elif kind == 'templates':
        emit(type='templates', id=action['id'] + 10, templates=[])
        emit(type='templates', id=action['id'], templates=[
            {'kind':'template','label':label,'detail':'Inspect changes'}
            for label in ('/model','/login','/review','/review','/two words')])
    elif kind in ('models', 'thinking', 'cycleModel', 'cycleThinking', 'setModel', 'setThinking', 'rename'):
        models = [{'provider':'fixture','id':name} for name in ('one','two')]
        model = models[1 if kind in ('thinking','setModel','setThinking') else 0]
        level = action.get('level', 'low' if kind == 'cycleThinking' else 'medium')
        emit(type='state', action=kind, id=action['id'] + 100, model=None)
        emit(type='state', action=kind, id=action['id'], model=model, thinking=level,
             name=action.get('name'), models=models, levels=['low','medium','high'])
    elif kind == 'compact':
        emit(type='result', action=kind, id=action['id'])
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
    env = {"LANG": "C.UTF-8", "MARROW_LSP": "off", "PATH": str(root / "bin")}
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
        env["MARROW_ROAM_BRIDGE"] = str(root / "fixture.mjs") if override == "absolute" else override
    with patch.dict(os.environ, env, clear=True):
        yield root
    # Only the synthetic wire log may contain the conversations. The project,
    # all private Marrow state and the ignored cwd decoy must remain uncontaminated.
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


def command(marrow, text, suffix=b""):
    marrow.send(b":" + text.encode() + b"\r" + suffix)


def wire(root, *, meta=False):
    path = root / "wire.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.endswith("}")]
    return rows if meta else [{k: v for k, v in row.items() if k != "pid"} for row in rows if "type" in row]


def actions(marrow, root, count):
    marrow.wait(lambda: len(wire(root)) >= count, f"{count} bridge requests")
    rows = wire(root)
    assert len(rows) == count, rows
    return rows


def op(root, session=None):
    return {"type": "open", "version": 1, "directory": str(root / "work"), "session": session}


def receipt(root, request, answer="ok"):
    (root / f"receipt-{request}").write_text(answer)


def retained(marrow, text):
    marrow.see(text)
    marrow.see("Pi prompt")


def no_pid(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def reaped(marrow, root):
    pids = {row["pid"] for row in wire(root, meta=True)}
    assert pids
    marrow.wait(lambda: all(no_pid(pid) for pid in pids), "all fake bridge children reaped")


def availability(binary, parent):
    for name, override, node, diagnostic in [
        ("no-override", None, True, "Set MARROW_ROAM_BRIDGE"),
        ("relative-override", "roam/bridge.mjs", True, "Set MARROW_ROAM_BRIDGE"),
        ("missing-bridge", "/marrow-test/no-such-bridge.mjs", True, "Cannot find roam/bridge.mjs"),
        ("missing-node", "absolute", False, "requires Node"),
    ]:
        with case(parent, name, override=override, node=node) as root:
            with start(binary, root, "--agent") as marrow:
                marrow.see(diagnostic)
                assert not wire(root, meta=True)
                marrow.send(b"iUnavailable does not block editing\x1b[27u")
                marrow.see("Unavailable does not block editing")
                command(marrow, "qa!")
                marrow.finish()


def shortcut_coaching(binary, parent):
    with case(parent, "shortcut-coaching") as root:
        (root / "work" / "notes.txt").write_text("ordinary editor\n")
        with start(binary, root, "notes.txt", rows=29) as marrow:
            marrow.status("NORMAL", dirty=False, buffer="notes.txt")
            command(marrow, "pistash")
            marrow.see("Focus the Pi draft before stashing")
            marrow.absent_for("Tip:", seconds=0.15)
            command(marrow, "pi " + TICKET)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert actions(marrow, root, 1) == [op(root, TICKET)]
            marrow.see("running @main")
            marrow.absent_for("Tip:", seconds=0.15)  # explicit session isn't the key's action
            command(marrow, "pi")
            marrow.see("Tip: Space Space p opens Pi or focuses its draft")
            command(marrow, "pistash")
            marrow.see("Pi draft is empty")
            marrow.absent_for("Tip:", seconds=0.15)

            command(marrow, "piqueue")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.see("Tip: Space Space u focuses the Pi queue")
            command(marrow, "piqueue")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.see("Tip: Space Space u returns from the Pi queue")
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.absent_for("Tip:", seconds=0.15)
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")

            marrow.send(b"i" + STASH_BODY.encode() + ESC)
            marrow.see(STASH_BODY)
            command(marrow, "write")
            marrow.see("Pi draft kept in memory (not sent)")
            marrow.absent_for("Tip:", seconds=0.15)
            command(marrow, "wq")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"  i")
            retained(marrow, STASH_BODY)
            command(marrow, "piclose")
            marrow.see("Unsent Pi work")
            marrow.absent_for("Tip:", seconds=0.15)
            command(marrow, "pistash")
            marrow.see("Stashed Pi draft in")
            marrow.see("Tip: Space Space z stashes the Pi draft")
            command(marrow, "piclose")
            marrow.see("Pi detached (no Stop sent)")
            marrow.see("Tip: Space Space c detaches Pi without stopping it")
            assert wire(root) == [op(root, TICKET)]  # coaching never submits or stops Pi
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def slash_actions(binary, parent):
    with case(parent, "slash-actions") as root:
        with start(binary, root) as marrow:
            command(marrow, "pi")
            marrow.see("Independent body")
            marrow.send(b"i/rev")
            marrow.see("/review")
            marrow.send(b"\tcheck")
            marrow.see("/review check")
            marrow.send(b"\x1b[27u0C/mod")
            marrow.see("/model")
            marrow.send(b"\t")
            marrow.see("Pi models")
            marrow.see("fixture/two")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i/login\x19")
            marrow.see("native Pi terminal action")
            marrow.send(b"0C/thinking\x19")
            marrow.see("Pi thinking")
            marrow.see("high")
            marrow.send(b"\x03")
            marrow.see("/thinking")
            marrow.send(b"0C/compact keep notes\x19")
            sent = actions(marrow, root, 5)
            assert [r["type"] for r in sent[1:]] == ["templates", "models", "thinking", "compact"], sent
            assert sent[-1]["instructions"] == "keep notes"
            marrow.wait(lambda: not any("keep notes" in row for row in marrow.screen.display), "compact receipt")
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def settings(binary, parent):
    with case(parent, "settings") as root:
        with start(binary, root) as marrow:
            command(marrow, "pi")
            marrow.see("Independent body")
            marrow.send(b"iunchanged draft\x1b[27u  m")
            marrow.see("Pi models")
            marrow.see("fixture/two")
            marrow.send(b"two\r")
            marrow.see("Pi fixture/two · medium")
            command(marrow, "pithinking")
            marrow.see("Pi thinking")
            marrow.see("high")
            marrow.send(b"high\r")
            marrow.see("Pi fixture/two · high")
            marrow.send(b"  M")
            marrow.see("Pi fixture/one · medium")
            marrow.send(b"  H")
            marrow.see("Pi fixture/one · low")
            marrow.send(b"  Nprivate name\r")
            marrow.see("Pi session renamed")
            marrow.send(b"  S")
            marrow.see("Name: private name")
            marrow.see("Model: fixture/one")
            marrow.see("Thinking effort: medium")
            marrow.see("Context: Unknown")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"  i")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            command(marrow, "picompact keep context")
            marrow.see("Pi conversation compacted")
            marrow.see("unchanged draft")
            sent = actions(marrow, root, 9)
            assert [r["type"] for r in sent[1:]] == ["models","setModel","thinking","setThinking",
                                                     "cycleModel","cycleThinking","rename","compact"]
            assert sent[2]["provider"] == "fixture" and sent[2]["model"] == "two"
            assert sent[4]["level"] == "high" and sent[-2]["name"] == "private name"
            assert sent[-1]["instructions"] == "keep context"
            marrow.send(b"  /")
            marrow.see("Pi commands")
            marrow.see("/review")
            assert not any("/login" in row or "/two words" in row for row in marrow.screen.display)
            assert sum("/review" in row for row in marrow.screen.display) == 1
            marrow.send(b"review\r")
            marrow.see("/review unchanged draft")
            marrow.send(b"\x1b[27uu")
            marrow.wait(lambda: not any("/review" in row for row in marrow.screen.display), "undo template insertion")
            command(marrow, "picommands")
            marrow.see("/model")
            marrow.send(b"model\r")
            marrow.see("fixture/two")
            marrow.send(b"\x03")
            marrow.see("unchanged draft")
            assert [r["type"] for r in actions(marrow, root, 12)[9:]] == ["templates", "templates", "models"]
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def transcript_follow(binary, parent):
    with case(parent, "transcript-follow") as root:
        checkout = session_rows(root)
        (root / "follow-transcript").touch()
        curl = root / "bin" / "curl"
        curl.write_text(f"#!{sys.executable}\nimport sys\n"
                        "assert sys.argv[-1] == 'https://fixture.invalid/code.txt'\n"
                        "sys.stdout.write('snapshot\\nline two\\nline three200')\n")
        curl.chmod(0o700)
        (checkout / "docs").mkdir()
        source = checkout / "docs" / "my file.md"
        source.write_text("first\nsecond\nthird\n")
        (checkout / "with spaces.txt").write_text("exact tool argument\n")
        (checkout / "printed.txt").write_text("tool output target\nsecond line\n")
        (root / "work" / "missing.txt").write_text("wrong checkout\n")
        with start(binary, root, str(source), rows=32) as marrow:
            marrow.see("first")
            marrow.send(b"idirty-\x1b[27u")
            marrow.status("NORMAL", dirty=True)
            command(marrow, "pi " + OTHER)
            marrow.see("destination")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"skgF")
            marrow.see("Follow a Pi reference")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"ggj6lgF")
            marrow.status("NORMAL", dirty=True, buffer=source.name, position="2:3")
            marrow.see("dirty-first")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript", position="2:7")
            marrow.send(b"/destination\rgF")
            marrow.status("NORMAL", dirty=True, buffer=source.name, position="3:1")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"ggjgf")
            marrow.status("NORMAL", dirty=True, buffer=source.name, position="3:1")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"/missing.txt\rgf")
            marrow.see("File reference not found")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            assert not (checkout / "missing.txt").exists()
            marrow.send(b"]tgf")
            marrow.status("NORMAL", dirty=False, buffer="with spaces.txt")
            marrow.see("exact tool argument")
            marrow.send(b"gT")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"]tgf")
            marrow.status("NORMAL", dirty=False, buffer="with spaces.txt")
            marrow.send(b"gT")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"\r")
            marrow.see("printed.txt:2")
            marrow.send(b"jgF")
            marrow.status("NORMAL", dirty=False, buffer="printed.txt", position="2:1")
            marrow.send(b"2gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            # A fresh URL and a cached link both leave Pi in its own tab.
            for query, position in [(b"fixture.invalid", "2:1"), (b"remote", "3:1")]:
                marrow.send(b"/" + query + b"\rgF")
                marrow.status("NORMAL", dirty=False, buffer="https://fixture.invalid/code.txt", position=position)
                marrow.send(b"2gt")
                marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            checkout.rename(root / "gone")
            marrow.send(b"/escape\rgf")
            marrow.see("Pi working directory is unavailable")
            command(marrow, "qa!")
            marrow.finish()
        assert (root / "gone" / "docs" / source.name).read_text() == "first\nsecond\nthird\n"


def transcript_find(binary, parent):
    with case(parent, "transcript-find") as root:
        (root / "find-transcript").touch()
        with start(binary, root, rows=34) as marrow:
            command(marrow, "pi")
            marrow.see("Enter to expand")
            assert b"sample tool line" not in marrow.output
            assert b"fixture-thought" not in marrow.output
            marrow.send(b"iUnsent draft\x1b[27u  B")
            marrow.see("Open older history in Pi Roam")
            for arg in ("", " older", " newer"):
                command(marrow, "pihistory" + arg)
                marrow.see("Open older history in Pi Roam")
                marrow.see("Unsent draft")
            command(marrow, "pihistory live")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.see("Unsent draft")
            command(marrow, "pifind")
            marrow.see("Pi conversation")
            marrow.see("Pi: private-transcript")
            marrow.send(b"Independent\x06")
            marrow.see("Prompts and replies")
            marrow.send(b"\r")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.wait(lambda: "━━ Pi" in marrow.screen.display[marrow.screen.cursor.y], "chosen reply")
            marrow.send(b"  t")
            marrow.see("Pi tools")
            marrow.send(b"sample.txt")
            marrow.see('Arguments: {"path": "sample.txt"}')
            marrow.send(b"\r")
            marrow.wait(lambda: "Tool: read" in marrow.screen.display[marrow.screen.cursor.y], "chosen call")
            marrow.send(b"\r")
            marrow.see('Arguments: {"path": "sample.txt"}')
            marrow.send(b"\r  t")
            marrow.see("Pi tools")
            marrow.send(b"sample tool line\r")
            marrow.wait(lambda: "━━ Tool output" in marrow.screen.display[marrow.screen.cursor.y], "chosen output")
            marrow.send(b"K")
            marrow.see("Pi tool output")
            marrow.see("sample tool line")
            marrow.send(b"\x1b[27u\r")
            marrow.wait(lambda: not any("▸ read" in row for row in marrow.screen.display), "expanded output")
            marrow.see("sample tool line")
            marrow.send(b"\r")
            marrow.see("Enter to expand")
            marrow.send(b"  T")
            marrow.see("fixture-thought")
            command(marrow, "pithinkingview")
            marrow.wait(lambda: not any("fixture-thought" in row for row in marrow.screen.display), "hidden thinking")
            assert actions(marrow, root, 1) == [op(root)]
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def sends(binary, parent):
    with case(parent, "sends") as root:
        (root / "work" / "notes.txt").write_text("ordinary editor\n")
        with start(binary, root, "notes.txt") as marrow:
            marrow.see("ordinary editor")
            assert not wire(root, meta=True)
            marrow.send(b"  p")
            marrow.see("running @main")
            marrow.see("Independent body")
            assert b"DANGEROUS_PAYLOAD" not in marrow.output
            assert actions(marrow, root, 1) == [op(root)]
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i" + FIRST.replace("\n", "\r").encode() + b"\x13")
            marrow.see("kept in memory (not sent)")
            assert wire(root) == [op(root)]
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"skEnter")
            marrow.see("Keymaps: Pi transcript")
            marrow.see("Start composing a draft")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"gg]a")
            marrow.wait(lambda: "━━ Pi" in marrow.screen.display[marrow.screen.cursor.y], "next assistant reply")
            marrow.send(b"ll[a")
            marrow.see("No previous Pi reply")
            marrow.send(b"[p")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript", position="1:1")
            marrow.send(b"i")
            marrow.see("Pi transcript is read-only")
            marrow.send(b"Oops\x1b[27u")
            assert not any("Oops" in row for row in marrow.screen.display)
            marrow.send(b"  i")
            retained(marrow, FIRST.splitlines()[0])
            marrow.send(b"skCtrl-y")
            marrow.see("Keymaps: Pi draft")
            marrow.see("Send the draft")
            marrow.send(b"\r")
            marrow.see("Example: Normal · Ctrl-y")
            marrow.send(b"\x03\x19")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            retained(marrow, FIRST.splitlines()[0])
            assert wire(root) == [op(root)]
            marrow.send(b"\x19")
            first = actions(marrow, root, 2)[1]
            assert first == {"type": "send", "id": 1, "text": FIRST, "whenBusy": "followUp"}, first
            marrow.see("Waiting for receipt")
            marrow.see("Streaming update 1")
            command(marrow, "piclose")
            marrow.see("Wait for pending Pi Roam requests")
            command(marrow, "qa")
            marrow.see("Waiting for Pi Roam receipt")
            marrow.send(b"o" + NEWER.encode() + b"\x1b[27u")
            marrow.see(NEWER)
            receipt(root, 1)
            marrow.see("Accepted; newer draft kept")
            retained(marrow, NEWER)
            marrow.send(b"\x07")
            second = actions(marrow, root, 3)[-1]
            assert second == {"type": "send", "id": 2, "text": FIRST + "\n" + NEWER, "whenBusy": "steer"}, second
            marrow.send(b"onewest edit\x1b[27u")
            marrow.see("newest edit")
            receipt(root, 2, "error")
            marrow.see("Send not confirmed")
            marrow.see("newest edit")
            command(marrow, "q")
            marrow.see("Unsent Pi work")
            command(marrow, "close")
            marrow.see("Unsent Pi work")
            marrow.send(b"ggdG")
            command(marrow, "pirecover")
            marrow.see("Recovered; check Roam")
            retained(marrow, NEWER)
            assert actions(marrow, root, 3)[-1] == second
            marrow.send(b"\x1b[13;5u")
            assert actions(marrow, root, 4)[-1] == {**second, "id": 3, "whenBusy": "followUp"}
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"ggv")
            marrow.status("VISUAL", dirty=False, buffer="Pi transcript", position="1:1")
            receipt(root, 3)
            marrow.see("Accepted by Roam")
            marrow.status("VISUAL", dirty=False, buffer="Pi transcript", position="1:1")
            assert not any("Reply after receipt 3" in row or NEWER in row for row in marrow.screen.display)
            marrow.send(b"\x1b[27uG")
            marrow.see("Reply after receipt 3")
            command(marrow, "piabort")
            marrow.see("Stop accepted by Roam")
            assert actions(marrow, root, 5)[-1] == {"type": "abort", "id": 4}
            command(marrow, "piclose")
            marrow.see("Pi detached (no Stop sent)")
            reaped(marrow, root)
            assert actions(marrow, root, 5)[-1] == {"type": "abort", "id": 4}
            marrow.status("NORMAL", dirty=False, buffer="notes.txt")
            command(marrow, "qa")
            marrow.finish()


def switching(binary, parent):
    with case(parent, "switch") as root:
        with start(binary, root) as marrow:
            marrow.status("NORMAL", dirty=False)
            command(marrow, "pi " + TICKET)
            marrow.see("running @main")
            assert actions(marrow, root, 1) == [op(root, TICKET)]
            marrow.send(b"iretained-secret-8a61\x1b[27u")
            retained(marrow, "retained-secret-8a61")
            slow = "slow-" + OTHER
            command(marrow, "pi " + slow, b"\x19")
            marrow.see("connecting @main")
            assert actions(marrow, root, 2)[-1] == op(root, slow)
            marrow.send(b"\x19")
            marrow.see("not ready; draft kept")
            marrow.send(b"o" + DURING_SWITCH.encode() + b"\x1b[27u")
            retained(marrow, DURING_SWITCH)
            (root / ("attach-" + slow)).touch()
            marrow.see("idle @main [" + slow)
            assert not any(DURING_SWITCH in row for row in marrow.screen.display)
            command(marrow, "qa")
            marrow.see("Unsent Pi work")
            command(marrow, "pi " + TICKET)
            marrow.see("running @main")
            retained(marrow, DURING_SWITCH)
            command(marrow, "pi slow-cancel", b"\x19")
            actions(marrow, root, 4)
            marrow.see("connecting @main")
            marrow.send(b"\x1b[27u")
            marrow.see("attachment canceled; draft kept")
            (root / "attach-slow-cancel").touch()
            children = [row["pid"] for row in wire(root, meta=True) if row.get("event") == "spawn"]
            marrow.wait(lambda: no_pid(children[-1]), "canceled provisional bridge reaped")
            assert not no_pid(children[-2]), "old attachment was dropped on cancel"
            marrow.see("running @main")
            retained(marrow, DURING_SWITCH)
            command(marrow, "pi incorrect-recipient")
            marrow.see("Invalid Roam open acknowledgement")
            retained(marrow, DURING_SWITCH)
            assert actions(marrow, root, 5) == [op(root, name) for name in [TICKET, slow, TICKET, "slow-cancel", "incorrect-recipient"]]
            marrow.see("running @main")
            retained(marrow, DURING_SWITCH)
            command(marrow, "piclose keep")
            marrow.see("drafts kept in memory (no Stop sent)")
            reaped(marrow, root)
            retained(marrow, DURING_SWITCH)
            command(marrow, "qa")
            marrow.see("Unsent Pi work")
            assert actions(marrow, root, 5)[-1] == op(root, "incorrect-recipient")
            command(marrow, "piclose!")
            marrow.see("Pi detached (no Stop sent)")
            reaped(marrow, root)
            command(marrow, "qa")
            marrow.finish()


def shutdown(binary, parent):
    for name in ("disconnect", "force-quit"):
        with case(parent, name) as root:
            with start(binary, root, "--agent") as marrow:
                marrow.see("running @main")
                assert actions(marrow, root, 1) == [op(root)]
                marrow.send(b"i" + FIRST.splitlines()[0].encode() + b"\x1b[27u\x19")
                actions(marrow, root, 2)
                if name == "disconnect":
                    marrow.send(b"o" + NEWER.encode() + b"\x1b[27u")
                    retained(marrow, NEWER)
                    receipt(root, 1, "disconnect")
                    marrow.see("detached @main")
                    retained(marrow, NEWER)
                    marrow.send(b"gt")
                    command(marrow, "qa")
                    marrow.see("Unsent Pi work")
                    command(marrow, "pi")
                    marrow.see("running @main")
                    retained(marrow, NEWER)
                    assert actions(marrow, root, 3)[-1] == op(root, TICKET)
                command(marrow, "qa!")
                marrow.finish()
            reaped(marrow, root)
            assert not any(row["type"] == "abort" for row in wire(root))


def limits(binary, parent):
    with case(parent, "limits") as root:
        with start(binary, root, "--agent") as marrow:
            marrow.see("running @main")
            payload = b"A" * 8193
            marrow.send(b"i\x1b[200~" + payload + b"\x1b[201~\x1b[27u")
            marrow.see("8193 B / 65536 B draft")
            marrow.send(b"\x19")
            marrow.see("Roam message exceeds 8 KiB; draft kept")
            assert actions(marrow, root, 1) == [op(root)]
            command(marrow, "w forbidden-write.txt")
            marrow.see("Pi buffers stay in memory")
            assert not (root / "work" / "forbidden-write.txt").exists()
            command(marrow, "piclose!")
            marrow.see("Pi detached (no Stop sent)")
            reaped(marrow, root)
            command(marrow, "qa")
            marrow.finish()


def resize(binary, parent):
    with case(parent, "resize") as root:
        with start(binary, root, "--agent", columns=90, rows=3) as marrow:
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.resize(38, 21)
            marrow.see("Independent body")
            command(marrow, "piprompt")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i" + b"some words " * 8 + b"wrapped_end\x1b[27u")
            marrow.see("wrapped_end")
            assert sum("some words" in row for row in marrow.screen.display) >= 2, marrow.screen.display
            marrow.resize(112, 23)
            marrow.see("wrapped_end")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"ggv")
            marrow.status("VISUAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"\x1b[27u")
            command(marrow, "piclose!")
            marrow.see("Pi detached (no Stop sent)")
            assert actions(marrow, root, 1) == [op(root)]
            reaped(marrow, root)
            command(marrow, "qa")
            marrow.finish()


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


def dismiss_picker(marrow):
    marrow.send(b"\x03")
    marrow.see("NORMAL")


def session_choices(binary, parent):
    with case(parent, "session-picker") as root:
        other = session_rows(root)
        with start(binary, root) as marrow:
            marrow.status("NORMAL", dirty=False)
            assert not wire(root, meta=True)
            # Seed sr, then give a Pi search its own transient state.
            marrow.send(b"s ")
            marrow.see("Open Buffers")
            dismiss_picker(marrow)
            (root / "list-error").touch()
            command(marrow, "pisessions")
            marrow.see("fixture listing refused")
            dismiss_picker(marrow)
            (root / "list-error").unlink()

            (root / "block-list").touch()
            marrow.send(b"  s")
            marrow.wait(lambda: len(list_children(root)) == 2, "blocked listing started")
            marrow.send(b"\r" + FILTER_SECRET.encode() + b"\x03")
            marrow.status("NORMAL", dirty=False, position="1:1")
            marrow.wait(lambda: no_pid(list_children(root)[-1]), "canceled listing reaped")
            assert not wire(root), "opening, filtering and dismissing must not attach"
            (root / "block-list").unlink()
            marrow.send(b"sr")
            marrow.see("Open Buffers")
            assert not any(FILTER_SECRET in row for row in marrow.screen.display)
            dismiss_picker(marrow)

            command(marrow, "pisessions")
            marrow.see(NAME)
            marrow.see("This folder")
            named_row = next(i for i, row in enumerate(marrow.screen.display) if NAME in row)
            column = marrow.screen.display[named_row].index(NAME)
            assert marrow.screen.buffer[named_row][column].fg == "f5bde6"
            assert not any("Unnamed session" in row or "Preview" in row for row in marrow.screen.display)
            marrow.send(NAME.encode())
            marrow.see("1/1")
            marrow.send(b"\x06")
            marrow.see("All local")
            marrow.see("1/2")  # scope toggle keeps the query
            dismiss_picker(marrow)

            marrow.send(b"  s")
            marrow.see(NAME)
            marrow.send(b"\x06" + OTHER.encode())
            marrow.see("Unnamed session")
            marrow.see("1/2")
            session_rows(root, moved=True)
            marrow.send(b"\r\x19" + REPEAT_SEND)
            marrow.see("Session or attachment changed")
            assert not wire(root), "stale session directory must not attach"
            dismiss_picker(marrow)

            # The directory field is searchable even when its tail clips.
            session_rows(root)
            marrow.send(b"  s")
            marrow.see(NAME)
            marrow.send(b"\x06another-checkout")
            marrow.see("1/2")
            (root / "block-list").touch()
            n = len(list_children(root))
            marrow.send(b"\r")
            marrow.see("Checking session")
            marrow.wait(lambda: len(list_children(root)) > n, "revalidation started")
            marrow.send(b"\x1b[27u")
            marrow.status("NORMAL", dirty=False)
            marrow.wait(lambda: no_pid(list_children(root)[-1]), "canceled revalidation reaped")
            assert not wire(root)
            (root / "block-list").unlink()

            command(marrow, "pisession")
            marrow.see(NAME)
            marrow.send(b"\x06another-checkout")
            marrow.see("1/2")
            marrow.send(b"\r\x19\x07" + REPEAT_SEND)
            marrow.see("idle @main [" + OTHER)
            assert actions(marrow, root, 1) == [{**op(root, OTHER), "directory": str(other)}]
            marrow.send(b"i" + DRAFT_A.encode() + b"\x1b[27u")
            command(marrow, "pinew", b"\x19" + REPEAT_SEND)
            marrow.see("idle @main [new-fixture-613a]")
            assert actions(marrow, root, 2)[-1] == {"type": "new"}
            assert any(row.get("event") == "fresh-folder" and row["directory"] == str(other)
                       for row in wire(root, meta=True))
            assert not any(DRAFT_A in row for row in marrow.screen.display)
            command(marrow, "pi " + OTHER)
            marrow.see("idle @main [" + OTHER)
            retained(marrow, DRAFT_A)
            command(marrow, "pireply secret-command-7f6a")  # unwired Pi command still private
            command(marrow, "qa!")
            marrow.finish()
            reaped(marrow, root)
            assert all(row["type"] in ("open", "new") for row in wire(root))

        # No session picker query or command arguments in recall on restart.
        with start(binary, root) as marrow:
            marrow.send(b":pi")
            marrow.see("Built-in")
            assert not any(OTHER in row or "secret-command-7f6a" in row for row in marrow.screen.display)
            marrow.send(b"\x03")
            command(marrow, "qa!")
            marrow.finish()


def staged_session_switch(binary, parent):
    with case(parent, "staged-switch") as root:
        session_rows(root)
        with start(binary, root, "--agent") as marrow:
            marrow.see("running @main")
            marrow.send(b"i" + DRAFT_A.encode() + b"\x1b[27u")
            retained(marrow, DRAFT_A)

            def choose_other():
                marrow.send(b"  s")
                marrow.see(NAME)
                marrow.send(b"\x06" + OTHER.encode() + b"\r\x19" + REPEAT_SEND)

            # The chosen row can still move between revalidation and attach.
            (root / "move-on-open").touch()
            choose_other()
            marrow.see("Roam session moved; reopen :pisessions")
            retained(marrow, DRAFT_A)
            marrow.see("running @main")
            marrow.see("Independent body")
            assert actions(marrow, root, 2)[-1]["session"] == OTHER
            (root / "move-on-open").unlink()

            # An attached envelope alone does not publish the new recipient
            # or retire the working old reader. Esc reaps only the candidate.
            (root / ("hold-first-view-" + OTHER)).touch()
            choose_other()
            actions(marrow, root, 3)
            marrow.see("connecting @main")
            retained(marrow, DRAFT_A)
            marrow.see("Independent body")
            marrow.send(b"o" + DURING_SWITCH.encode() + b"\x1b[27u")
            retained(marrow, DURING_SWITCH)
            marrow.send(b"\x1b[27u\x19" + REPEAT_SEND)
            marrow.see("attachment canceled; draft kept")
            marrow.see("running @main")
            retained(marrow, DURING_SWITCH)
            (root / ("first-view-" + OTHER)).touch()
            choose_other()
            marrow.see("idle @main [" + OTHER)
            assert not any(DURING_SWITCH in row for row in marrow.screen.display)
            command(marrow, "pi " + TICKET)
            marrow.see("running @main [" + TICKET)
            retained(marrow, DURING_SWITCH)
            command(marrow, "qa!")
            marrow.finish()
            reaped(marrow, root)
            assert [r["type"] for r in wire(root)] == ["open"] * 5


def agent_choices(binary, parent):
    with case(parent, "agent-picker") as root:
        (root / "watch-agents").touch()
        with start(binary, root, "--agent") as marrow:
            marrow.see("running @main")
            marrow.see("Independent body")
            marrow.send(b"imain\x1b[27u")
            command(marrow, "pinew")
            marrow.see("Wait for the Roam turn to settle")
            assert actions(marrow, root, 1) == [op(root)]
            marrow.send(b"  g")
            marrow.see("Pi agents")
            marrow.see("Remote (unsupported)")
            display = marrow.screen.display
            assert next(i for i, r in enumerate(display) if "@main" in r) < next(i for i, r in enumerate(display) if "@reviewer" in r)
            assert any("@main" in row and "Current" in row for row in display)
            marrow.send(b"remote-key\r\x19")
            marrow.see("Remote agents are unsupported")
            dismiss_picker(marrow)
            retained(marrow, "main")
            assert actions(marrow, root, 1) == [op(root)]

            (root / "hold-refuse-key").touch()
            command(marrow, "piagents")
            marrow.see("Pi agents")
            marrow.send(b"refuse-key\r\x19")
            assert actions(marrow, root, 2)[-1] == {"type": "select", "key": "refuse-key"}
            marrow.see("connecting @main")
            marrow.send(b"o" + DURING_SWITCH.encode() + b"\x1b[27u")
            retained(marrow, DURING_SWITCH)
            marrow.send(b"\x19")
            marrow.see("not ready; draft kept")
            (root / "select-refuse-key").touch()
            marrow.see("Pi switch refused")
            retained(marrow, DURING_SWITCH)
            marrow.see("Independent body")

            (root / ("hold-" + REVIEW_A)).touch()
            command(marrow, "piagents")
            marrow.see("Pi agents")
            marrow.send(REVIEW_A.encode() + b"\r\x19\x07" + REPEAT_SEND)
            assert actions(marrow, root, 3)[-1] == {"type": "select", "key": REVIEW_A}
            marrow.see("connecting @main")
            marrow.send(b"olate-main-edit\x1b[27u")
            marrow.see("late-main-edit")
            (root / ("select-" + REVIEW_A)).touch()
            marrow.see("running @reviewer")
            marrow.see("Fixture transcript for " + REVIEW_A)
            assert not any(DURING_SWITCH in row for row in marrow.screen.display)
            marrow.send(b"i" + DRAFT_A.encode() + b"\x1b[27uyy")

            marrow.send(b"  g")
            marrow.see("Pi agents")
            marrow.send(REVIEW_B.encode() + b"\r\x19" + REPEAT_SEND)
            marrow.see("idle @reviewer [" + REVIEW_B + "]")
            marrow.see("Fixture transcript for " + REVIEW_B)
            assert actions(marrow, root, 4)[-1] == {"type": "select", "key": REVIEW_B}
            # Undo does not cross the recipient boundary. A deliberate put
            # does: Marrow's local registers are shared, not draft retention.
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(DRAFT_A in row for row in marrow.screen.display), "undo crossed recipient boundary"
            marrow.send(b"p")
            retained(marrow, DRAFT_A)
            marrow.send(b"ui" + DRAFT_B.encode() + b"\x1b[27u")
            retained(marrow, DRAFT_B)
            assert not any(DRAFT_A in row for row in marrow.screen.display)
            marrow.send(REPEAT_SEND)
            command(marrow, "piagents")
            marrow.see("Pi agents")
            dismiss_picker(marrow)
            assert not routes(root, "send"), "attach/select/repeat sent a message"
            marrow.send(b"\x19")
            assert actions(marrow, root, 5)[-1] == {"type": "send", "id": 1, "text": DRAFT_B, "whenBusy": "followUp"}
            marrow.see("Waiting for receipt")
            marrow.send(b"  b")
            marrow.see("pending Roam request before switching")
            command(marrow, "piagents")
            marrow.see("Pi agents")
            marrow.send(b"@main\r")
            marrow.see("pending Roam request before switching")
            dismiss_picker(marrow)
            marrow.send(b"onewer-B-edit\x1b[27u")
            marrow.see("newer-B-edit")
            receipt(root, 1)
            marrow.see("Accepted; newer draft kept")
            retained(marrow, "newer-B-edit")
            assert routes(root, "send") == [(REVIEW_B, 1)]

            marrow.send(b"  b\x19" + REPEAT_SEND)
            marrow.see("running @main")
            retained(marrow, "late-main-edit")
            retained(marrow, DURING_SWITCH)
            command(marrow, "piagents")
            marrow.see("Pi agents")
            marrow.send(REVIEW_A.encode() + b"\r")
            marrow.see("Fixture transcript for " + REVIEW_A)
            retained(marrow, DRAFT_A)
            marrow.send(b"\x07")
            assert actions(marrow, root, 8)[-1] == {"type": "send", "id": 2, "text": DRAFT_A, "whenBusy": "steer"}
            receipt(root, 2)
            marrow.see("Accepted by Roam")
            command(marrow, "piabort")
            marrow.see("Stop accepted by Roam")
            assert routes(root, "abort") == [(REVIEW_A, 3)]
            assert routes(root, "send") == [(REVIEW_B, 1), (REVIEW_A, 2)]
            command(marrow, "pimain")
            marrow.see("running @main")
            retained(marrow, "late-main-edit")

            command(marrow, "piagents")
            marrow.see("Pi agents")
            marrow.send(REVIEW_A.encode())
            marrow.see("1/5")
            (root / "archive-agent").write_text(REVIEW_A)
            marrow.wait(lambda: any(r.get("event") == "archived" for r in wire(root, meta=True)), "roster change")
            # Delayed roster updates may be in the pipe. An explicit stale
            # selection is rejected in Marrow if observed, or refused by the
            # bridge if raced. Neither can change the recipient or send.
            marrow.read(0.1)
            marrow.read(0.1)
            marrow.send(b"\r\x19")
            marrow.see("Conversation changed; reopen :piagents")
            dismiss_picker(marrow)
            retained(marrow, "late-main-edit")
            assert actions(marrow, root, 10)[-1] == {"type": "select", "key": "conversation-" + TICKET}

            command(marrow, "piagents")
            marrow.see("Pi agents")
            marrow.send(REVIEW_B.encode() + b"\r")
            marrow.see("Fixture transcript for " + REVIEW_B)
            retained(marrow, "newer-B-edit")
            marrow.send(b"\x19")
            assert actions(marrow, root, 12)[-1]["type"] == "send"
            marrow.send(b"olost-B-edit\x1b[27u")
            receipt(root, 4, "disconnect")
            marrow.see("Send uncertain; check Roam before resending")
            retained(marrow, "lost-B-edit")
            command(marrow, "qa")
            marrow.see("Unsent Pi work")
            command(marrow, "qa!")
            marrow.finish()
            reaped(marrow, root)
            assert routes(root, "send") == [(REVIEW_B, 1), (REVIEW_A, 2), (REVIEW_B, 4)]
            assert routes(root, "abort") == [(REVIEW_A, 3)]


def queue_state(root, version, recipient, steering=(), follow_up=(), *, stats=None):
    target = root / "queue.json"
    next_state = root / "queue.next"
    next_state.write_text(json.dumps({"version": version, "recipient": recipient,
                                      "steering": steering, "followUp": follow_up, "stats": stats}))
    next_state.replace(target)


def paste(text):
    return b"\x1b[200~" + text.encode() + b"\x1b[201~"


def choose_agent(marrow, key):
    command(marrow, "piagents")
    marrow.see("Pi agents")
    marrow.send(key.encode() + b"\r" + b"\x19" + REPEAT_SEND)
    marrow.see("Fixture transcript for " + key)


def session_info(binary, parent):
    with case(parent, "session-info") as root:
        (root / "watch-queue").touch()
        recipient = "conversation-" + TICKET
        stats = {"context": {"used": 2718, "window": 32000, "estimated": True},
                 "tokens": {"input": 17, "output": 23, "cacheRead": 7, "cacheWrite": 0, "total": 47},
                 "cost": 0.125, "model": "fixture/fallback", "thinking": "low"}
        queue_state(root, 1, recipient, ["pending"], stats=stats)
        with start(binary, root, columns=max(150, len(str(root)) + 40), rows=34) as marrow:
            marrow.send(b"  S")
            marrow.see("Attach a Pi session")
            assert not wire(root)
            command(marrow, "pi")
            marrow.see("ctx ~2718/32000")
            marrow.send(b"ikept draft" + ESC + b"  S")
            marrow.status("NORMAL", dirty=False, buffer="Pi session info")
            for field in ["Pi session info (snapshot)", "Name: Ticket", "ID: " + TICKET,
                          "Working directory: " + str(root / "work"), "Model: fixture/fallback",
                          "Thinking effort: low", "Context: ~2718 (estimated) / 32000 tokens", "State: Working",
                          "Input tokens: 17", "Output tokens: 23", "Cache read tokens: 7", "Cache write tokens: 0",
                          "Total tokens: 47", "Estimated cost (USD): $0.125000", "kept draft"]:
                marrow.see(field)
            marrow.see("q returns")
            marrow.send(b"/Total tokens\rvll")
            marrow.status("VISUAL", dirty=False, buffer="Pi session info")
            # The live status updates without replacing the snapshot or its selection.
            queue_state(root, 2, recipient, stats={"context": {"used": 400, "window": None, "estimated": False}})
            marrow.see("ctx 400")
            marrow.status("VISUAL", dirty=False, buffer="Pi session info")
            marrow.see("Total tokens: 47")
            after = len(marrow.output)
            marrow.send(b'"+y')
            marrow.wait(lambda: b64encode(b"Tot") in marrow.output[after:], "session info Visual yank")
            marrow.send(b"dd")
            marrow.see("Pi session info is read-only")
            marrow.send(b"G")
            marrow.see("Steers (Pi): 1")
            marrow.see("Unsent draft: yes")
            marrow.send(b"  S")
            marrow.see("Context: 400 tokens")
            marrow.see("Total tokens: Unknown")
            marrow.see("Estimated cost (USD): Unknown")
            marrow.send(b"\x1b[54;5u")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.see("Independent body")
            marrow.send(b"gt")
            marrow.wait(lambda: "Pi transcript" not in marrow.screen.display[-1], "file tab")
            assert "ctx 400" not in marrow.screen.display[-1]
            marrow.send(b"  S")
            marrow.see("Pi session info (snapshot)")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.see("kept draft")
            assert len(wire(root)) == 1
            marrow.send(b"  S")
            marrow.see("Context: 400 tokens")
            choose_agent(marrow, REVIEW_B)
            marrow.see("ctx ?")
            assert not any("Context: 400" in line for line in marrow.screen.display)
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def queue_reader(binary, parent):
    with case(parent, "queue-reader") as root:
        (root / "watch-queue").touch()
        recipient = "conversation-" + TICKET
        queue_state(root, 1, recipient, ["old-steer-cc32", QUEUE_STEER], ["server-follow-968a"])
        with start(binary, root, "--agent", rows=29) as marrow:
            marrow.see("running @main")
            marrow.see("Independent body")
            marrow.send(b"i" + paste(QUEUE_LOCAL + "\nseparate prompt body") + ESC + b"ggll")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            command(marrow, "piqueue", b"\x19" + paste(":qa!\r"))
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.see("Steer · Roam · " + QUEUE_STEER)
            marrow.see("Follow-up · Roam · server-follow-968a")
            marrow.send(b"skq")
            marrow.see("Keymaps: Pi queue")
            marrow.see("Return to the Pi draft")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.see("Independent body")
            marrow.see(QUEUE_STEER)
            marrow.see("server-follow-968a")
            marrow.see(QUEUE_LOCAL)
            display = marrow.screen.display
            line = lambda text: next(i for i, row in enumerate(display) if text in row)
            assert line("Independent body") < line(QUEUE_STEER) < line("server-follow-968a") < line(QUEUE_LOCAL), display
            marrow.send(paste(":piclose!\n:piabort\n") + b"\x19\x07\r")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"/" + QUEUE_STEER.encode() + b"\r")
            marrow.cursor_on("Q")
            marrow.send(b"vll")
            marrow.status("VISUAL", dirty=False, buffer="Pi queue")
            queue_state(root, 2, recipient, [QUEUE_STEER], [QUEUE_FOLLOW, "\x1b]52;c;QUEUE_HAZARD\x07safe"])
            marrow.wait(lambda: any(r.get("version") == 2 for r in wire(root, meta=True)), "new queue sent")
            marrow.read(0.1)
            marrow.status("VISUAL", dirty=False, buffer="Pi queue")
            assert any("old-steer-cc32" in row for row in marrow.screen.display), marrow.screen.display
            after = len(marrow.output)
            marrow.send(b'"+y')
            marrow.wait(lambda: b64encode(b"Q-s") in marrow.output[after:], "exact queue Visual yank")
            marrow.see(QUEUE_FOLLOW)
            marrow.cursor_on("Q")
            assert not any("old-steer-cc32" in row for row in marrow.screen.display)
            assert b"QUEUE_HAZARD" not in marrow.output
            marrow.send(b"dd")
            marrow.see("Pi queue is read-only")
            marrow.send(b"j0")
            marrow.cursor_on("F")
            command(marrow, "w")
            marrow.see("Pi buffers stay in memory")
            command(marrow, "close", b"\x19")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"  ")
            marrow.wait(lambda: "pace Space" in marrow.screen.display[-1], "partial Pi chord")
            marrow.resize(96, 7)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            marrow.see(QUEUE_LOCAL)
            assert not any(QUEUE_FOLLOW in row for row in marrow.screen.display), marrow.screen.display
            marrow.send(b"a" + ESC)  # Cannot finish a hidden queue's Space Space a.
            command(marrow, "piqueue", b"\x19")
            marrow.see("Pi queue needs more room")
            assert actions(marrow, root, 1) == [op(root)]
            marrow.resize(22, 18)
            marrow.status("NORMAL", dirty=False, position="1:3")
            marrow.see("Pi prompt")
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.resize(154, 28)
            marrow.see(QUEUE_FOLLOW)
            canceled = "slow-queue-cancel"
            queue_state(root, 3, "conversation-" + canceled, ["canceled-queue-9df5"])
            command(marrow, "pi " + canceled, b"\x19")
            assert actions(marrow, root, 2)[-1] == op(root, canceled)
            marrow.send(ESC)
            marrow.see("Pi attachment canceled; draft kept")
            (root / ("attach-" + canceled)).touch()
            pid = [r["pid"] for r in wire(root, meta=True) if r.get("event") == "spawn"][-1]
            marrow.wait(lambda: no_pid(pid), "canceled queue bridge reaped")
            assert b"canceled-queue-9df5" not in marrow.output
            marrow.see(QUEUE_FOLLOW)
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:3")
            marrow.send(b"\x19")
            assert actions(marrow, root, 3)[-1] == {
                "type": "send", "id": 1, "text": QUEUE_LOCAL + "\nseparate prompt body", "whenBusy": "followUp"}
            receipt(root, 1)
            marrow.see("Accepted by Roam")
            command(marrow, "piclose")
            marrow.see("Pi detached (no Stop sent)")
            reaped(marrow, root)
            assert actions(marrow, root, 3)[:2] == [op(root), op(root, canceled)]
            assert not routes(root, "abort")
            command(marrow, "qa")
            marrow.finish()


def queue_recovery(binary, parent):
    with case(parent, "queue-recovery") as root:
        queue_state(root, 1, REVIEW_A, ["A-only-server-926e"], ["A-followup-39f3"])
        with start(binary, root, "--agent", columns=182, rows=34) as marrow:
            marrow.see("running @main")
            choose_agent(marrow, REVIEW_A)
            command(marrow, "piqueue")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"/A-only-server\r")
            marrow.cursor_on("A")
            command(marrow, "pirecover", b"\x19")
            marrow.see("Select a local draft; Roam queue rows are read-only")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i" + paste(QUEUE_SUBMISSION) + ESC + b"\x07")
            request = actions(marrow, root, 3)[-1]
            assert request == {"type": "send", "id": 1, "text": QUEUE_SUBMISSION, "whenBusy": "steer"}, request
            command(marrow, "piqueue")
            marrow.see("A-only-server-926e")
            command(marrow, "pirecover")
            marrow.see("Recover into an empty Pi prompt with no request pending")
            receipt(root, 1, "error")
            marrow.see("Send not confirmed")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            # This edit occurs after the negative receipt. The submitted
            # revision is still available, distinct from the edited draft.
            marrow.send(b"olate-A-after-receipt" + ESC)
            marrow.see("late-A-after-receipt")
            choose_agent(marrow, REVIEW_B)
            marrow.see("@reviewer [" + REVIEW_B + "]")
            marrow.wait(lambda: not any("A-only-server-926e" in row for row in marrow.screen.display), "retired A queue")
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"/Unconfirmed Steer\r")
            marrow.cursor_on("U")
            marrow.see("[" + TICKET + " / " + REVIEW_A + "] · Return to origin")
            command(marrow, "pirecover", b"\x19" + paste("not adopted"))
            marrow.see("No matching Pi recovery for this recipient")
            command(marrow, "pirecover")  # The same stale row still cannot target B.
            marrow.see("No matching Pi recovery for this recipient")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"\x19")
            marrow.see("Roam draft is empty")
            assert routes(root, "send") == [(REVIEW_A, 1)]
            command(marrow, "piqueue")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"/Inactive draft\r")
            marrow.cursor_on("I")
            command(marrow, "pirecover", b"\x19" + REPEAT_SEND)
            assert actions(marrow, root, 5)[-1] == {"type": "select", "key": REVIEW_A}
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.see("late-A-after-receipt")
            command(marrow, "pirecover", b"\x19" + paste("must not send or edit"))
            marrow.see("Recover into an empty Pi prompt with no request pending")
            assert routes(root, "send") == [(REVIEW_A, 1)]
            marrow.send(b"  u")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"/Unconfirmed Steer\r")
            marrow.see(":pirecover into empty prompt")
            command(marrow, "pirecover")
            marrow.see("Recover into an empty Pi prompt with no request pending")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"ggdG")
            command(marrow, "piqueue")
            marrow.status("NORMAL", dirty=False, buffer="Pi queue")
            marrow.send(b"/Unconfirmed Steer\r")
            marrow.cursor_on("U")
            command(marrow, "pirecover", b"\x19" + paste("not adopted"))
            marrow.see("Recovered; check Roam before resending")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert routes(root, "send") == [(REVIEW_A, 1)]
            marrow.send(b"\x19")
            resent = actions(marrow, root, 6)[-1]
            assert resent == {**request, "id": 2, "whenBusy": "followUp"}, resent
            marrow.send(b"onew work after recovered send" + ESC)
            receipt(root, 2, "disconnect")
            marrow.see("detached @reviewer")
            marrow.see("Pi queue · detached")
            assert not any("A-only-server-926e" in row or "Unconfirmed Steer" in row for row in marrow.screen.display)
            command(marrow, "qa")
            marrow.see("Unsent Pi work")
            command(marrow, "piclose keep")
            marrow.see("drafts kept in memory (no Stop sent)")
            reaped(marrow, root)
            command(marrow, "qa!")
            marrow.finish()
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
        with start(binary, root, source.name, columns=150, rows=34) as marrow:
            marrow.send(b'gg"ayw  p')
            marrow.see("running @main")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i" + QUOTE_PROSE.encode() + ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"ggI" + QUOTE_LIVE.encode() + b" " + ESC + b"ggV2j")
            marrow.status("VISUAL LINE", dirty=True, buffer=source.name, position="3:1")
            marrow.send(b"  " + REPEAT_A)
            marrow.see("pace Space")
            assert actions(marrow, root, 1) == [op(root)]
            marrow.send(b"a" + SEND_KEYS + b"  a")
            marrow.see("Quote added to Pi draft; nothing sent")
            marrow.status("VISUAL LINE", dirty=True, buffer=source.name, position="3:1")
            assert source.read_bytes() == disk.encode() and actions(marrow, root, 1) == [op(root)]
            assert b"\x1b]52;quote-unsafe" not in marrow.output

            # The source's named register and local edit are intact. The put
            # is an ordinary source edit, independent of the draft transaction.
            marrow.send(ESC + b'gg0"aP')
            marrow.see("disk " + QUOTE_LIVE)
            marrow.send(b"ugt")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.see(QUOTE_PROSE)
            folded = r"quote \[source\]\_file.txt:1-3"
            marrow.see(folded)
            assert not any(QUOTE_LIVE + " disk" in row or "~~~~~~" in row for row in marrow.screen.display)
            assert actions(marrow, root, 1) == [op(root)]
            marrow.send(b"u")
            marrow.see(QUOTE_PROSE)
            marrow.wait(lambda: not any(folded in row for row in marrow.screen.display), "quote undone")
            marrow.send(b"\x12")
            marrow.see(folded)
            marrow.send(b"3GK")
            marrow.see("Pi quote · read-only")
            marrow.see(QUOTE_LIVE + " disk")
            marrow.send(b"K")
            marrow.see("Edit Pi quote")
            marrow.send(b"0ciw" + QUOTE_EDIT.encode() + ESC)
            marrow.see(QUOTE_EDIT + " disk")
            marrow.see("PI QUOTE · NORMAL")
            marrow.send(ESC)
            marrow.see("Pi quote edited; nothing sent")

            # Leave and reselect the real recipient. Undo/redo remains local
            # to that draft and no selection or queued send is carried over.
            marrow.send(b"  g")
            marrow.see("Pi agents")
            marrow.send(REVIEW_B.encode() + b"\r" + SEND_KEYS)
            marrow.see("idle @reviewer [" + REVIEW_B + "]")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert not any(QUOTE_EDIT in row for row in marrow.screen.display)
            marrow.send(b"  b" + SEND_KEYS)
            marrow.see("running @main")
            retained(marrow, folded)
            marrow.send(b"uK")
            marrow.see(QUOTE_LIVE + " disk")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"\x12K")
            marrow.see(QUOTE_EDIT + " disk")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            assert actions(marrow, root, 3) == [op(root), {"type": "select", "key": REVIEW_B},
                                             {"type": "select", "key": "conversation-" + TICKET}]
            marrow.send(b"\x19")
            request = actions(marrow, root, 4)[-1]
            assert request == {"type": "send", "id": 1, "text": edited, "whenBusy": "followUp"}, request
            marrow.see("Waiting for receipt")

            # Reuse a characterwise passage from the displayed transcript.
            # Adding it after Send must outrun the late acknowledgment.
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"gg/Independent body\r")
            marrow.cursor_on("I")
            marrow.send(b"v$")
            marrow.status("VISUAL", dirty=False, buffer="Pi transcript")
            location = marrow.screen.display[-1].strip().split()[-1]
            line = int(location.split(":")[0])
            marrow.send(b"  a" + SEND_KEYS)
            marrow.see("Quote added to Pi draft; nothing sent")
            marrow.status("VISUAL", dirty=False, buffer="Pi transcript", position=location)
            receipt(root, 1)
            marrow.see("Accepted; newer draft kept")
            marrow.send(ESC + b"  i")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            def inspect_transcript_quote():
                # The transcript already shows the body and the underlying
                # prompt can still say NORMAL while the overlay is open.
                marrow.send(b"GkK")
                marrow.see("Pi quote · read-only")
                marrow.wait(lambda: any("│" in row and "Independent body" in row
                                        for row in marrow.screen.display), "quoted transcript body")
                marrow.send(ESC)
                marrow.wait(lambda: all("Pi quote · read-only" not in row for row in marrow.screen.display),
                            "quote overlay closed")
                marrow.status("NORMAL", dirty=False, buffer="Pi prompt")

            inspect_transcript_quote()
            transcript_label = f"Pi transcript {TICKET} / conversation-{TICKET} (displayed):{line}"
            exact = edited + "\n\n" + quote(transcript_label, "Independent body")
            marrow.send(b"\x07")
            wanted = {"type": "send", "id": 2, "text": exact, "whenBusy": "steer"}
            assert actions(marrow, root, 5)[-1] == wanted
            receipt(root, 2, "error")
            marrow.see("Send not confirmed")
            inspect_transcript_quote()
            assert not routes(root, "abort")

            # Normal's identical chord is still Stop, but never on a repeat.
            marrow.send(b"  " + REPEAT_A + REPEAT_SEND)
            marrow.see("pace Space")
            assert len(actions(marrow, root, 5)) == 5
            marrow.send(b"a" + SEND_KEYS)
            marrow.see("Stop accepted by Roam")
            assert actions(marrow, root, 6)[-1] == {"type": "abort", "id": 3}
            assert routes(root, "send") == [("conversation-" + TICKET, 1), ("conversation-" + TICKET, 2)]
            assert source.read_bytes() == disk.encode()
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def quote_choices(binary, parent):
    with case(parent, "quote-choices") as root:
        source = root / "work" / "many.txt"
        row = "é🧪ABC\r\n"
        disk = row * 12000
        source.write_bytes(disk.encode())
        label = f"{quote_path(source)}:1-12000"
        opening = "seed\n\n"
        with start(binary, root, source.name, columns=150, rows=27) as marrow:
            marrow.send(b"  p")
            marrow.see("running @main")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"iseed" + ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"ggI" + QUOTE_DIRTY.encode() + b" " + ESC + b"ggVG  ae" + SEND_KEYS)
            marrow.see("e  Add excerpt from start")
            marrow.see("r  Add file and lines only")
            marrow.see("Unsaved text omitted; lines may differ")
            assert actions(marrow, root, 1) == [op(root)]
            marrow.send(REPEAT_E + REPEAT_R + SEND_KEYS + b"  a")
            marrow.see("Nothing will be sent")
            marrow.resize(140, 6)
            marrow.see("Resize to see Pi quote choices")
            marrow.send(b"r" + SEND_KEYS)
            marrow.resize(150, 27)
            marrow.see("Unsaved text omitted; lines may differ")
            marrow.send(REPEAT_R + b"e" + ESC + SEND_KEYS)
            marrow.see("Pi quote canceled; draft kept")
            marrow.status("VISUAL LINE", dirty=True, buffer=source.name)
            assert actions(marrow, root, 1) == [op(root)]
            marrow.send(ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.see("seed")
            marrow.send(b"\x19")
            assert actions(marrow, root, 2)[-1] == {"type": "send", "id": 1, "text": "seed", "whenBusy": "followUp"}
            receipt(root, 1)
            marrow.see("Accepted by Roam")

            marrow.send(b"iseed" + ESC + b"gtggVG  a")
            marrow.see("r  Add file and lines only")
            marrow.send(b"r" + REPEAT_R + SEND_KEYS)
            marrow.see("Quote added to Pi draft; nothing sent")
            assert actions(marrow, root, 2)[-1]["text"] == "seed"
            marrow.send(ESC + b"gtgg")
            marrow.see("File: ")
            marrow.send(b"\x19")
            ref = opening + f"File: {label} (live lines; unsaved edits omitted)\n"
            assert actions(marrow, root, 3)[-1] == {"type": "send", "id": 2, "text": ref, "whenBusy": "followUp"}
            receipt(root, 2)
            marrow.see("Accepted by Roam")

            marrow.send(b"iseed" + ESC + b"gtggVG  a")
            marrow.see("e  Add excerpt from start")
            marrow.send(b"e" + REPEAT_E + SEND_KEYS)
            marrow.see("Quote added to Pi draft; nothing sent")
            assert actions(marrow, root, 3)[-1]["text"] == ref
            marrow.send(ESC + b"gt3GK")
            marrow.see("many.txt:1-12000 (excerpt)")
            marrow.see(QUOTE_DIRTY)
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"\x19")
            sent = actions(marrow, root, 4)[-1]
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
            marrow.see("Accepted by Roam")

            # A full draft has no hidden fallback, even when the file itself
            # could otherwise be referenced. A refused quote is not an edit.
            marrow.send(b"i" + paste(("B" * 63 + "\n") * 1024) + ESC)
            marrow.see("65536 B / ")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            marrow.send(b"ggV  a" + SEND_KEYS)
            marrow.see("Quote won't fit Roam's 8 KiB limit")
            marrow.status("VISUAL LINE", dirty=True, buffer=source.name)
            marrow.send(ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.see("65536 B / ")
            marrow.send(b"u")
            marrow.wait(lambda: "65536 B / " not in marrow.screen.display[-1], "full paste undone")
            marrow.send(b"\x19")
            marrow.see("Roam draft is empty")
            assert len(actions(marrow, root, 4)) == 4
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def quote_stale_choices(binary, parent):
    with case(parent, "quote-stale") as root:
        (root / "long-transcript").touch()
        with start(binary, root, "--agent", columns=150, rows=28) as marrow:
            marrow.see("running @main")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i" + QUOTE_PROSE.encode() + ESC + b"\x19")
            assert actions(marrow, root, 2)[-1]["text"] == QUOTE_PROSE
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            marrow.send(b"ggVG  a")
            marrow.see("e  Add excerpt from start")
            assert not any("file and lines" in row for row in marrow.screen.display)
            marrow.send(b"r" + SEND_KEYS)
            marrow.see("Nothing will be sent")
            receipt(root, 1)
            marrow.see("Accepted by Roam")
            marrow.send(b"e" + SEND_KEYS)
            marrow.see("Pi draft changed or is not ready; quote canceled")
            marrow.status("VISUAL LINE", dirty=False, buffer="Pi transcript")
            marrow.send(ESC + b"  i")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"\x19")
            marrow.see("Roam draft is empty")
            assert len(actions(marrow, root, 2)) == 2
            command(marrow, "qa")
            marrow.finish()
        reaped(marrow, root)



def draft_images(binary, parent):
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0\xff\0\0")) + chunk(b"IEND", b""))
    decoder = shutil.which("ffmpeg")
    with case(parent, "draft-images") as root:
        image = root / "work" / "screen shot.png"
        image.write_bytes(png)
        (root / "work" / "bad.png").write_bytes(b"not an image")
        helper = root / "bin" / "wl-paste"
        helper.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.buffer.write({png!r})\n")
        helper.chmod(0o700)
        tool = root / "bin" / "ffmpeg"
        if decoder:
            tool.symlink_to(decoder)
        else:
            tool.write_text(f"#!{sys.executable}\nimport sys\nassert sys.stdin.buffer.read() == {png!r}\n"
                            "sys.stdout.buffer.write(bytes([255,0,0])*8192)\n")
            tool.chmod(0o700)
        with start(binary, root) as marrow:
            marrow.send(b"  p")
            marrow.see("running @main")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            command(marrow, "piattach bad.png")
            marrow.see("Expected a PNG or JPEG image")
            marrow.send(b"  v" + ESC + b"\x19")
            marrow.see("Image attachment canceled")
            marrow.send(b"  oscreen shot.png\r")
            marrow.see("[Image: screen shot.png]")
            marrow.see("▀")
            image.unlink()
            marrow.send(b"  v")
            marrow.see("[Image: clipboard.png]")
            marrow.send(b"[iK")
            marrow.see("PI IMAGE")
            marrow.see("screen shot.png")
            marrow.wait(lambda: sum(row.count("▀") for row in marrow.screen.display) > 100, "enlarged preview")
            marrow.send(b"x" + ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"]ix")
            marrow.wait(lambda: all("clipboard.png" not in row for row in marrow.screen.display), "image removal")
            marrow.send(b"u")
            marrow.see("[Image: clipboard.png]")
            marrow.send(b"\x19")
            marrow.see("Roam cannot send images; draft kept")
            assert wire(root) == [op(root)]
            command(marrow, "qa!")
            marrow.finish()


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
        with start(binary, root, source.name, columns=102, rows=28) as marrow:
            marrow.send(b"  p")
            marrow.see("running @main")
            marrow.send(b"i" + QUOTE_PROSE.encode() + ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"ggVG  a")
            marrow.see("Quote added to Pi draft; nothing sent")
            marrow.send(ESC + b"gt3G")
            marrow.see("overlay.txt:1-26")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert not any("wrapped-end" in row or "last-snapshot-row" in row for row in marrow.screen.display)
            marrow.send(b"l$^g_")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            marrow.send(b"j")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="4:1")
            marrow.send(b"k\x19")
            assert actions(marrow, root, 2)[-1] == {"type": "send", "id": 1, "text": original, "whenBusy": "followUp"}

            # The fake sends a mismatched receipt before the real one.
            marrow.see("Waiting for receipt")
            marrow.send(b"K\x1b[75;1:2u" + SEND_KEYS)
            marrow.see("Pi quote · read-only")
            marrow.see("Start word")
            marrow.resize(47, 19)
            marrow.see("Pi quote · read-only")
            marrow.send(b"j")
            marrow.wait(lambda: marrow.screen.display[-1].strip().endswith("1:46") or
                     (marrow.screen.display[-1].strip().split()[-1].startswith("1:") and
                      not marrow.screen.display[-1].strip().endswith("1:1")),
                     "peek cursor follows the wrapped first logical line")
            marrow.send(b"G")
            marrow.see("last-snapshot-row")
            marrow.send(b"dd" + delivery_only)
            marrow.see("Pi quote · read-only")
            marrow.see("last-snapshot-row")
            assert len(actions(marrow, root, 2)) == 2

            # Edit the snapshot, not the source. A valid late acknowledgment
            # must leave both the old wire draft and the private overlay alone.
            marrow.resize(102, 28)
            marrow.see("Pi quote · read-only")
            marrow.send(b"K")
            marrow.see("Edit Pi quote")
            marrow.send(b"ggVGc" + paste(tail))
            marrow.see(QUOTE_EDIT)
            receipt(root, 1)
            marrow.see("Accepted; newer draft kept")
            marrow.see("Edit Pi quote")
            marrow.send(delivery_only + b"\x13")  # send/steer/keep do not target the parent
            marrow.send(ESC)
            marrow.see("PI QUOTE · NORMAL")
            marrow.resize(10, 4)
            marrow.send(ESC + delivery_only)
            marrow.resize(102, 28)
            marrow.see("Edit Pi quote")
            marrow.send(ESC + SEND_KEYS + b"  a")
            marrow.see("Pi quote edited; nothing sent")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert len(actions(marrow, root, 2)) == 2 and not routes(root, "abort")

            # Deletion is of the complete row. Undo/redo must preserve both
            # versions of the quote and leave the prose on its original row.
            marrow.send(b"dd")
            marrow.wait(lambda: not any("overlay.txt:1-26" in row for row in marrow.screen.display), "fold deleted")
            marrow.see(QUOTE_PROSE)
            marrow.send(b"u")
            marrow.see("overlay.txt:1-26")
            marrow.send(b"\x12")
            marrow.wait(lambda: not any("overlay.txt:1-26" in row for row in marrow.screen.display), "fold deletion redone")
            marrow.send(b"u\x19")
            assert actions(marrow, root, 3)[-1] == {"type": "send", "id": 2, "text": edited, "whenBusy": "followUp"}
            receipt(root, 2, "error")
            marrow.see("Send not confirmed")

            # Growth isn't truncated to fit. Cancel in Insert, then reject
            # an oversize committed edit and cancel from Normal as well.
            marrow.send(b"K")
            marrow.see("Pi quote · read-only")
            marrow.send(b"K")
            marrow.see("Edit Pi quote")
            marrow.send(b"ggVGccanceled")
            marrow.see("canceled")
            marrow.send(b"\x03" + SEND_KEYS)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            marrow.send(b"K")
            marrow.see(QUOTE_EDIT)
            marrow.send(b"K")
            marrow.see("Edit Pi quote")
            marrow.send(b"ggVGc" + paste("🧪" * 2048) + ESC)
            marrow.see("PI QUOTE · NORMAL")
            marrow.send(ESC)
            marrow.see("Quote edit exceeds Roam")
            marrow.send(b"\x03" + SEND_KEYS)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert len(actions(marrow, root, 3)) == 3

            marrow.send(b"K")
            marrow.see(QUOTE_EDIT)
            marrow.send(b"K")
            marrow.see("Edit Pi quote")
            marrow.send(b"ggVGd")
            marrow.wait(lambda: not any(QUOTE_EDIT in row for row in marrow.screen.display), "snapshot body cleared")
            marrow.send(ESC)
            marrow.see("overlay.txt:1-26 (empty)")
            marrow.send(b"\x19")
            assert actions(marrow, root, 4)[-1] == {"type": "send", "id": 3, "text": empty, "whenBusy": "followUp"}
            receipt(root, 3)
            marrow.see("Accepted by Roam")
            command(marrow, "pirecover")
            marrow.see("Recovered; check Roam")
            marrow.send(b"3GK")
            marrow.see(QUOTE_EDIT)
            assert len(actions(marrow, root, 4)) == 4 and not routes(root, "abort")
            marrow.send(ESC)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="3:1")
            assert source.read_bytes() == disk.encode()
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)


def no_clipboard(root, marrow):
    assert not (root / "unexpected-clipboard").exists()
    assert b"\x1b]5522;" not in marrow.output and b"\x1b]52;" not in marrow.output


def clipboard_tripwires(root):
    for name in ("wl-paste", "xclip", "pbpaste", "wl-copy", "pbcopy"):
        tool = root / "bin" / name
        tool.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                        f"Path({str(root / 'unexpected-clipboard')!r}).touch()\nraise SystemExit(90)\n")
        tool.chmod(0o700)


def register_filter(marrow, name, ratio):
    # Use a literal slot query so punctuation and similarly shaped slots do
    # not compete. Confirm only after the actual displayed result settles.
    marrow.send(b"\x14\x14" + paste(f"[{name}]"))
    marrow.see("Exact")
    marrow.see(ratio)
    marrow.read(0.06)


def picker_closed(marrow):
    marrow.wait(lambda: not any("Registers" in row for row in marrow.screen.display[:-1]), "picker closed")
    marrow.read(0.06)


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
        with start(binary, root, source.name, columns=150, rows=34) as marrow:
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b'gg"ayl2G"byy3G0l\x16j"cy5G"dyy')
            marrow.status("NORMAL", dirty=False, buffer=source.name, position="5:1")
            marrow.send(b's"')
            marrow.see("Registers")
            marrow.see("[a] Char")
            marrow.see("[b] Line")
            marrow.see("[c] Block")
            marrow.send(paste("safePreview"))
            marrow.see("2/5")
            marrow.see("safePreview�]5522;fake���")
            marrow.send(ESC + b":qa!\r")
            picker_closed(marrow)
            marrow.status("NORMAL", dirty=False, buffer=source.name)

            command(marrow, "e target.txt")
            marrow.status("NORMAL", dirty=False, buffer=target.name, position="1:1")
            # An Enter queued behind Ex or a search cannot put a row that was
            # not shown yet. A held key in a rendered picker cannot either.
            command(marrow, "reg", b"\r")
            marrow.see("Registers")
            register_filter(marrow, "a", "1/5")
            marrow.send(REPEAT_PUT)
            marrow.see("[a] Char")
            marrow.send(b"\r" + b":w\r")
            marrow.status("NORMAL", dirty=True, buffer=target.name)
            assert target.read_bytes() == base
            marrow.see("a界b")
            command(marrow, "w")
            marrow.wait(lambda: target.read_bytes() == "a界b\r\nq\r\n".encode(), "characterwise put saved explicitly")
            marrow.send(b"ugg")
            marrow.status("NORMAL", dirty=True, buffer=target.name, position="1:1")

            command(marrow, "registers")
            marrow.see("Registers")
            register_filter(marrow, "b", "1/5")
            marrow.send(b"\r")
            picker_closed(marrow)
            marrow.see("LineKept")
            command(marrow, "w")
            marrow.wait(lambda: target.read_bytes() == b"ab\r\nLineKept\r\nq\r\n", "linewise put uses CRLF")
            marrow.send(b"ugg0l")
            marrow.status("NORMAL", dirty=True, buffer=target.name, position="1:2")

            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "c", "1/5")
            marrow.send(b"\r")
            picker_closed(marrow)
            marrow.see("ab1")
            marrow.see("q 2")
            command(marrow, "w")
            marrow.wait(lambda: target.read_bytes() == b"ab1\r\nq 2\r\n", "rectangular put padded the short row")
            marrow.send(b"u")
            marrow.see("ab")
            command(marrow, "w")
            marrow.wait(lambda: target.read_bytes() == base, "one undo restores both block rows")

            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "d", "1/5")
            marrow.send(REPEAT_CLEAR)
            marrow.see("[d] Line")
            marrow.send(b"\x04")
            marrow.see("0/4")
            marrow.send(ESC)
            picker_closed(marrow)

            marrow.send(b's"')
            marrow.see("Registers")
            marrow.see("4/4")
            marrow.send(b"\x1b[O\x1b[I")
            register_filter(marrow, "a", "1/4")
            marrow.send(ESC)
            picker_closed(marrow)
            marrow.status("NORMAL", dirty=False, buffer=target.name)
            assert target.read_bytes() == base

            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "a", "1/4")
            marrow.send(b"\r\x03")
            picker_closed(marrow)
            marrow.status("NORMAL", dirty=False, buffer=target.name)

            marrow.send(b's"')
            marrow.see("Registers")
            marrow.resize(4, 34)
            marrow.read(0.1)
            marrow.send(b"\r\x04")
            marrow.resize(150, 34)
            marrow.see("4/4")
            marrow.send(paste(REG_QUERY_SECRET))
            marrow.see("0/4")
            marrow.send(b"\x03")
            picker_closed(marrow)
            no_clipboard(root, marrow)
            command(marrow, "qa")
            marrow.finish()
        assert source.read_bytes() == raw and target.read_bytes() == base
        assert wire(root) == []
        with start(binary, root, target.name, columns=150, rows=34) as marrow:
            marrow.status("NORMAL", dirty=False)
            marrow.send(b's"')
            marrow.see("No results")
            marrow.see("0/0")
            marrow.send(ESC)
            picker_closed(marrow)
            command(marrow, "qa")
            marrow.finish()


def stashed_draft_register(binary, parent):
    with case(parent, "stashed-draft") as root:
        clipboard_tripwires(root)
        source = root / "work" / "stash-source.txt"
        disk = b"fixture on disk\r\nsecond row\r\n"
        source.write_bytes(disk)
        label = f"{quote_path(source)}:1"
        with start(binary, root, source.name, columns=150, rows=34) as marrow:
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b'gg"ayy  p')
            marrow.see("running @main")
            choose_agent(marrow, REVIEW_A)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"i" + STASH_HEAD.encode() + ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"ggI" + STASH_BODY.encode() + b" " + ESC + b"ggV  a")
            marrow.see("Quote added to Pi draft; nothing sent")
            marrow.send(ESC + b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.see("stash-source.txt:1")
            marrow.send(b"GA" + STASH_TAIL.encode() + " 🧪".encode() + b"\r" + ESC)
            marrow.see(STASH_TAIL)

            # A pending recipient handoff cannot stash (or submit) the draft.
            command(marrow, "pi slow-stash", SEND_KEYS)
            marrow.see("connecting @reviewer")
            assert actions(marrow, root, 3)[-1] == op(root, "slow-stash")
            command(marrow, "pistash", SEND_KEYS)
            marrow.see("Wait for the pending Pi request")
            retained(marrow, STASH_HEAD)
            marrow.send(ESC)
            marrow.see("attachment canceled; draft kept")
            marrow.see("running @reviewer")
            assert actions(marrow, root, 3)[-1] == op(root, "slow-stash")

            command(marrow, "pistash", SEND_KEYS)
            marrow.see("Stashed Pi draft in [b]")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in marrow.screen.display)
            marrow.send(b"u")
            retained(marrow, STASH_HEAD)
            marrow.see("stash-source.txt:1")
            marrow.see(STASH_TAIL)
            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "b", "1/3")
            marrow.send(b"\x04")
            marrow.see("0/2")
            marrow.send(ESC)
            picker_closed(marrow)

            marrow.send(b"  " + REPEAT_STASH)
            marrow.see("pace Space")
            marrow.send(b"z" + SEND_KEYS)
            marrow.see("Stashed Pi draft in [b]")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert actions(marrow, root, 3)[-1] == op(root, "slow-stash")

            # It is a rich register, not plain text that can leak into a file.
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "b", "1/3")
            marrow.send(b"\r")
            marrow.see("This buffer cannot hold source annotations")
            marrow.send(ESC)
            picker_closed(marrow)
            marrow.status("NORMAL", dirty=True, buffer=source.name, position="1:1")
            assert source.read_bytes() == disk

            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer="Pi transcript")
            command(marrow, "registers")
            marrow.see("Registers need a focused editable buffer")
            marrow.send(b"  i")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            command(marrow, "pi " + OTHER, SEND_KEYS)
            marrow.see("idle @main [" + OTHER)
            choose_agent(marrow, REVIEW_B)
            marrow.see("idle @reviewer [" + REVIEW_B)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in marrow.screen.display)
            assert actions(marrow, root, 5)[-2:] == [op(root, OTHER), {"type": "select", "key": REVIEW_B}]

            # Filter for prose on the third part of the preview, not just
            # the slot or first line. Put is one undoable edit and not a send.
            command(marrow, "reg")
            marrow.see("Registers")
            marrow.send(paste(STASH_TAIL))
            marrow.see("1/3")
            marrow.see(STASH_TAIL)
            marrow.read(0.06)
            marrow.send(b"\r" + SEND_KEYS + b"  a:w\r")
            picker_closed(marrow)
            retained(marrow, STASH_HEAD)
            marrow.see(STASH_TAIL)
            marrow.see("stash-source.txt:1")
            assert not routes(root, "send") and not routes(root, "abort")
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in marrow.screen.display)
            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "b", "1/3")
            marrow.send(b"\r")
            picker_closed(marrow)
            retained(marrow, STASH_HEAD)
            marrow.send(b"gg2jK")
            marrow.see("Pi quote · read-only")
            marrow.see(STASH_BODY)
            marrow.send(b"K")
            marrow.see("Edit Pi quote")
            marrow.send(b"0ciW" + STASH_EDIT.encode() + ESC)
            marrow.see(STASH_EDIT + " fixture")
            marrow.send(ESC + SEND_KEYS)
            marrow.see("Pi quote edited; nothing sent")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt")
            no_clipboard(root, marrow)
            assert len(actions(marrow, root, 5)) == 5
            marrow.send(b"\x19")
            body = f"{STASH_EDIT} fixture on disk\r\n"
            expected = STASH_HEAD + "\n\n" + quote(label, body) + STASH_TAIL + " 🧪\n"
            assert actions(marrow, root, 6)[-1] == {"type": "send", "id": 1, "text": expected, "whenBusy": "followUp"}
            marrow.see("Waiting for receipt")
            command(marrow, "pistash")
            marrow.see("Wait for the pending Pi request")
            command(marrow, "registers")
            marrow.see("no pending handoff or receipt")
            receipt(root, 1)
            marrow.see("Accepted by Roam")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert routes(root, "send") == [(REVIEW_B, 1)] and not routes(root, "abort")

            command(marrow, "pi " + TICKET)
            marrow.see("running @main")
            choose_agent(marrow, REVIEW_A)
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in marrow.screen.display), "stash duplicated into retained drafts"
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)
        assert source.read_bytes() == disk


def full_draft_registers(binary, parent):
    with case(parent, "full-registers") as root:
        clipboard_tripwires(root)
        source = root / "work" / "named.txt"
        source.write_text("original\n")
        with start(binary, root, source.name, columns=150, rows=34) as marrow:
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"".join(b'"' + bytes([ch]) + b"yy" for ch in range(ord("a"), ord("z") + 1)) + b"  p")
            marrow.see("running @main")
            marrow.send(b"i" + STASH_HEAD.encode() + ESC + b"  z" + SEND_KEYS)
            marrow.see("All named registers are occupied")
            retained(marrow, STASH_HEAD)
            assert actions(marrow, root, 1) == [op(root)]
            marrow.send(b"u")
            marrow.status("NORMAL", dirty=False, buffer="Pi prompt", position="1:1")
            assert not any(STASH_HEAD in row for row in marrow.screen.display)
            marrow.send(b"\x12")
            retained(marrow, STASH_HEAD)
            marrow.send(b's"')
            marrow.see("Registers")
            register_filter(marrow, "m", "1/27")
            marrow.send(b"\x04")
            marrow.see("0/26")
            marrow.send(ESC)
            picker_closed(marrow)
            command(marrow, "pistash", SEND_KEYS)
            marrow.see("Stashed Pi draft in [m]")
            assert actions(marrow, root, 1) == [op(root)]
            no_clipboard(root, marrow)
            command(marrow, "qa")
            marrow.finish()
        reaped(marrow, root)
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
        with start(binary, root, source.name, columns=150, rows=34) as marrow:
            editor = "[Quickfix List] [-]"
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"  p")
            marrow.see("running @main")
            marrow.send(b"gt  r")
            assert actions(marrow, root, 2) == [op(root), {"type": "review"}]
            marrow.see("Waiting for Pi review")
            command(marrow, "tabnew")  # First watch result isn't allowed to steal focus or fill this tab.
            (root / "review-release").touch()
            marrow.wait(lambda: any(r.get("event") == "review-view" for r in wire(root, meta=True)), "first watch event")
            marrow.send(b"\x11")
            marrow.see("No Quickfix entries in this tab")
            command(marrow, "tabclose")
            if not any(source.name in row for row in marrow.screen.display[-1:]):
                marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            command(marrow, "pireview all")
            marrow.status("NORMAL", dirty=False, buffer=editor)
            marrow.see(INBOX_NOTE)
            marrow.see("[old] deleted-side-discussion")
            marrow.see("[draft] Private draft")
            marrow.see("[resolved] unloaded source")
            assert not any("FOREIGN THREAD" in line for line in marrow.screen.display)
            assert actions(marrow, root, 2) == [op(root), {"type": "review"}]

            command(marrow, "pithread")
            marrow.see("PI REVIEW")
            marrow.see(INBOX_ANCHOR)
            latest = thread | {"body": INBOX_LATER + "\n" + "\n".join(f"reply line {n}" for n in range(60))}
            review_event(root, 2, [old, latest, *unsafe, own, resolved])
            marrow.see(INBOX_LATER)
            marrow.send(b"\x04" * 8)
            marrow.see("Original quote:")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, buffer=editor, position="1:1")
            marrow.see(INBOX_NOTE)  # Not reordered or redrawn using latest text.
            marrow.send(b"j\r")
            marrow.see("Old-side Pi review")
            command(marrow, "pithread")
            marrow.see("old quote")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, buffer=editor, position="2:1")
            for message in ("source moved or changed", "Ambiguous Pi review source", "crosses a symlink",
                            "no source quote", "exceeds 4 MiB"):
                marrow.send(b"j\r")
                marrow.see(message)
            marrow.send(b"j")
            command(marrow, "piask")
            marrow.see("Use a published Pi review thread")
            command(marrow, "pithread")
            marrow.see(INBOX_DRAFT)
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, buffer=editor)
            marrow.send(b"Q")
            marrow.status("NORMAL", dirty=False, buffer=source.name)

            marrow.send(b"sq\x14\x14" + paste(str(work / "moved.txt")))
            marrow.see("1/9")
            assert not any("moved quote" in line for line in marrow.screen.display), marrow.screen.display
            marrow.send(b"\t")
            marrow.see("cannot open as a batch")
            marrow.send(b"\r")
            marrow.see("source moved or changed")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"sr")
            marrow.see("1/9")
            marrow.send(b"\r")
            marrow.see("source moved or changed")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=False, buffer=source.name)

            # A successful open works through the same bounded worker for a
            # closed file and through the live source path for dirty buffers.
            marrow.send(b"]Q")
            marrow.status("NORMAL", dirty=False, buffer="unloaded.txt", position="2:1")
            marrow.send(b"[Q")
            marrow.status("NORMAL", dirty=False, buffer=source.name, position="2:1")
            # Exact CRLF line span and uniqueness use the in-memory text.
            # Both saved source and Git index remain untouched.
            marrow.send(b"ggx[Q")
            marrow.status("NORMAL", dirty=True, buffer=source.name, position="2:1")
            marrow.send(b"x[Q")
            marrow.see("source moved or changed")
            marrow.send(b"u")
            command(marrow, "pithread")
            marrow.see(INBOX_LATER)
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            command(marrow, "bd")  # Last public command for the replay check below.
            marrow.see("Close buffer: unsaved changes")
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            command(marrow, "pireply " + INBOX_REPLY)
            request = {"type": "reviewReply", "id": 1, "comment": INBOX_ID, "body": INBOX_REPLY}
            assert actions(marrow, root, 3)[-1] == request
            assert (root / "review-wire.jsonl").read_bytes() == (
                b'{"type":"review"}\n' + json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
            command(marrow, "piresolve")
            marrow.see("pending Roam request")
            assert actions(marrow, root, 3)[-1] == request
            receipt(root, 1)
            marrow.see("Review draft saved on Roam")
            marrow.send(b"@:")  # Replays the last public close, never the private Roam reply.
            marrow.see("Close buffer: unsaved changes")
            marrow.see("s Save · d Discard")
            assert actions(marrow, root, 3)[-1] == request
            marrow.send(b"\x03")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            command(marrow, "piresolve")
            assert actions(marrow, root, 4)[-1] == dict(type="reviewResolve", id=2, comment=INBOX_ID, resolved=True)
            receipt(root, 2)
            marrow.see("Review resolved on Roam")
            review_event(root, 3, [old, latest | {"resolved": True}, *unsafe, own, resolved])
            command(marrow, "pithread")
            marrow.see("new side · resolved")
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            command(marrow, "pireopen")
            assert actions(marrow, root, 5)[-1] == dict(type="reviewResolve", id=3, comment=INBOX_ID, resolved=False)
            assert (root / "review-wire.jsonl").read_bytes().splitlines(keepends=True)[-2:] == [
                f'{{"type":"reviewResolve","id":2,"comment":"{INBOX_ID}","resolved":true}}\n'.encode(),
                f'{{"type":"reviewResolve","id":3,"comment":"{INBOX_ID}","resolved":false}}\n'.encode(),
            ]
            receipt(root, 3)
            marrow.see("Review reopened on Roam")
            review_event(root, 4, [old, latest, *unsafe, own, resolved])

            # Same-session selection uses the watch refresh for the new
            # conversation. :piask prepares only the stable thread reference.
            choose_agent(marrow, REVIEW_A)
            marrow.see("Fixture transcript for " + REVIEW_A)
            marrow.see("7 open review(s)")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            command(marrow, "piask", SEND_KEYS)
            marrow.see("Draft for @reviewer")
            marrow.see("Please check Roam review thread " + INBOX_ID)
            assert not any(INBOX_LATER in line or INBOX_DRAFT in line for line in marrow.screen.display)
            marrow.send(b"u")
            marrow.wait(lambda: not any(INBOX_ID in line for line in marrow.screen.display), "review reference undone")
            marrow.send(b"\x12")
            marrow.see("Please check Roam review thread " + INBOX_ID)
            assert actions(marrow, root, 6)[-1] == dict(type="select", key=REVIEW_A)
            marrow.send(b"gt")
            command(marrow, "piask")
            marrow.see("Use an empty current agent draft")

            # A changed/removed anchor can't use the original coordinates,
            # and an empty review updates status without replacing the snapshot.
            review_event(root, 5, [thread | {"line": 1, "endLine": 2}])
            marrow.send(b"gt")
            marrow.see("1 open review(s)")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            marrow.send(b"[Q")
            marrow.see("Pi review changed")
            review_event(root, 6, [])
            marrow.send(b"gt")
            marrow.see("0 open review(s)")
            marrow.send(b"gt")
            command(marrow, "pireview")
            marrow.see("No matching Pi review threads")
            marrow.send(b"\x11")
            marrow.see(INBOX_NOTE)
            marrow.send(b"Q")
            marrow.status("NORMAL", dirty=True, buffer=source.name)
            command(marrow, "piclose keep")
            marrow.see("Pi detached")
            marrow.send(b"[Q")
            marrow.see("Pi review changed or unavailable")
            assert actions(marrow, root, 6)[-1] == dict(type="select", key=REVIEW_A)
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)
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
        with start(binary, root, source.name, columns=150, rows=34) as marrow:
            editor = "[Quickfix List] [-]"
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            marrow.send(b"  p")
            marrow.see("running @main")
            marrow.send(b"gt  r")
            marrow.status("NORMAL", dirty=False, buffer=editor)
            marrow.send(b"\r")
            marrow.status("NORMAL", dirty=False, buffer=source.name, position="2:1")
            command(marrow, "pireply " + INBOX_REPLY)
            assert actions(marrow, root, 3)[-1]["type"] == "reviewReply"
            receipt(root, 1, "error")
            marrow.see("Review action unconfirmed")
            assert b"private error:" not in marrow.output
            assert len(wire(root)) == 3

            # A malformed checkout frame clears authority, not the snapshot.
            review_event(root, 2, [thread], repository=str(root))
            marrow.send(b"gt")
            marrow.wait(lambda: "Pi prompt" in marrow.screen.display[-1] and "open review(s)" not in marrow.screen.display[-1],
                     "review authority removed")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            command(marrow, "pireview")
            marrow.see("watch unavailable; Quickfix unchanged")
            command(marrow, "pithread")
            marrow.see("Pi review changed or unavailable")
            review_event(root, 3, [thread])
            marrow.send(b"gt")
            marrow.see("1 open review(s)")
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            command(marrow, "pireply " + INBOX_REPLY)
            assert actions(marrow, root, 4)[-1]["id"] == 2
            command(marrow, "piclose keep")
            marrow.see("Wait for pending Pi Roam requests before detaching")
            receipt(root, 2, "disconnect")
            marrow.see("Review action uncertain; check Roam before retrying")
            assert len(wire(root)) == 4
            review_event(root, 4, [thread | {"body": INBOX_LATER}])
            command(marrow, "pi " + TICKET)
            marrow.see("running @main")
            assert actions(marrow, root, 5)[-1] == op(root, TICKET)
            marrow.send(b"gt")
            marrow.status("NORMAL", dirty=False, buffer=source.name)
            command(marrow, "pireview")
            marrow.status("NORMAL", dirty=False, buffer=editor)
            assert actions(marrow, root, 6)[-1] == {"type": "review"}
            marrow.see(INBOX_LATER)
            command(marrow, "qolder")
            marrow.see(INBOX_NOTE)
            command(marrow, "pithread")
            marrow.see("Pi review changed or unavailable")
            marrow.send(b"\r")
            marrow.see("Pi review changed or unavailable")
            command(marrow, "qnewer")
            marrow.see(INBOX_LATER)
            command(marrow, "pithread")
            marrow.see("PI REVIEW")
            marrow.see(INBOX_LATER)
            marrow.send(b"q")
            marrow.status("NORMAL", dirty=False, buffer=editor)
            assert len(wire(root)) == 6
            command(marrow, "qa!")
            marrow.finish()
        reaped(marrow, root)
        assert source.read_bytes() == disk
        assert (work / ".git" / "index").read_bytes() == index


if __name__ == "__main__":
    binary = str(Path(sys.argv[1]).resolve())
    assert os.environ.get("TMPDIR"), "run with a private TMPDIR"
    with tempfile.TemporaryDirectory(prefix="marrow-pi-offline.") as directory:
        parent = Path(directory).resolve()
        tests = (availability, shortcut_coaching, sends, settings, slash_actions, transcript_find, transcript_follow, switching, shutdown, limits, resize, session_choices,
                     staged_session_switch, agent_choices, session_info, queue_reader, queue_recovery,
                     quote_selection, quote_choices, quote_stale_choices, quote_overlay, draft_images,
                     plain_register_picker, stashed_draft_register, full_draft_registers, review_inbox, review_guards)
        selected = sys.argv[2] if len(sys.argv) > 2 else None
        if selected is not None:
            assert any(test.__name__ == selected for test in tests), selected
        for test in tests:
            if selected is None or test.__name__ == selected:
                test(binary, parent)
                print(f"Pi PTY: {test.__name__} passed", flush=True)
