"""Called by roam/bridge.test.mjs with a disposable Roam server and home."""
from pathlib import Path
import sys

from pty_session import Session


binary, directory, session_id, *options = sys.argv[1:]
root = Path(directory)
(root / 'sample.txt').touch(exist_ok=False)
editor = Session(root / 'sample.txt', {'XDG_STATE_HOME': str(root.parent)},
                 binary=binary, cwd=root, columns=120, rows=24)
try:
    editor.wait_for(b'NORMAL')
    editor.send(b':pi ' + session_id.encode() + b'\r')
    if options == ['reviews']:
        editor.wait_for(b'REVIEW_DONE')
        editor.send(b'  r')
        editor.wait_for(b'REVIEW_NOTE')
        mark = len(editor.output)
        editor.send(b':pithread\r')
        editor.wait_for(b'REVIEW_DRAFT', mark)
        editor.send(b'q')
        mark = len(editor.output)
        editor.send(b'\r')
        editor.wait_for(b'changed', mark)
        mark = len(editor.output)
        editor.send(b':pireply DEN_DRAFT\r')
        editor.wait_for(b'Changes;', mark)
        editor.send(b':qa\r')
    elif options == ['agents']:
        editor.wait_for(b'MAIN_DONE')
        editor.send(b'iMAIN_DRAFT\x1b')
        editor.send(b'  g')
        editor.wait_for(b'reviewer')
        editor.send(b'reviewer\r')
        editor.wait_for(b'CHILD_FOLLOWUP')
        editor.send(b'iCHILD_DRAFT\x1b')
        mark = len(editor.output)
        editor.send(b'  b')
        editor.wait_for(b'MAIN_DRAFT', mark)
        editor.wait_for(b'MAIN_DONE', mark)
        editor.send(b':qa!\r')
    else:
        editor.wait_for(b'HELLO_ROAM')
        editor.send(b'iAnother question\x19')
        editor.wait_for(b'DEN_RECEIVED')
        editor.send(b':qa\r')
    editor.finish()
finally:
    editor.close()
