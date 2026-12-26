"""Called by roam/bridge.test.mjs with a disposable Roam server and home."""

import os
from pathlib import Path
import sys

from pty_session import Session


def run(binary, directory, session_id, scenario="messages"):
    if scenario not in {"messages", "agents", "reviews"}:
        raise ValueError(f"Unknown Roam PTY scenario: {scenario}")
    root = Path(directory).resolve(strict=True)
    home = root.parent  # The JS fixture stores its device under home/marrow/roam.
    bridge = Path(os.environ["MARROW_ROAM_BRIDGE"])
    if not bridge.is_absolute():
        raise ValueError("MARROW_ROAM_BRIDGE must be an absolute path")
    env = {
        "HOME": str(home), "XDG_STATE_HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
        "XDG_CACHE_HOME": str(home / "cache"), "MARROW_LSP": "off",
        "PATH": os.environ["PATH"], "MARROW_ROAM_BRIDGE": str(bridge),
    }
    sample = root / "sample.txt"
    sample.touch(exist_ok=False)
    with Session(binary, root, sample, env) as editor:
        editor.wait_for(b"NORMAL")
        editor.send(b":pi " + session_id.encode() + b"\r")
        if scenario == "reviews":
            editor.wait_for(b"REVIEW_DONE")
            mark = len(editor.output)
            editor.send(b"gt  r")  # The Quickfix review inbox belongs to the editing tab.
            editor.wait_for(b"REVIEW_NOTE", mark)
            mark = len(editor.output)
            editor.send(b":pithread\r")
            editor.wait_for(b"REVIEW_DRAFT", mark)
            editor.wait_for(b"changed line", mark)
            editor.send(b"q")
            if sys.platform == "linux":  # Blood's safe source visit needs procfs.
                mark = len(editor.output)
                editor.send(b"\r")
                editor.wait_for(b"changed line", mark)
            mark = len(editor.output)
            editor.send(b":pireply MARROW_DRAFT\r")
            editor.wait_for(b"Review draft saved on Roam", mark)
        elif scenario == "agents":
            editor.wait_for(b"MAIN_DONE")
            editor.send(b"iMAIN_DRAFT\x1b[27u")
            editor.wait_for(b"MAIN_DRAFT")
            mark = len(editor.output)
            editor.send(b"  g")
            editor.wait_for(b"Pi agents", mark)
            editor.wait_for(b"@reviewer", mark)
            editor.send(b"reviewer\r")
            editor.wait_for(b"CHILD_FOLLOWUP", mark)
            editor.send(b"iCHILD_DRAFT\x1b[27u")
            editor.wait_for(b"CHILD_DRAFT", mark)
            mark = len(editor.output)
            editor.send(b"  b")
            editor.wait_for(b"MAIN_DRAFT", mark)
            editor.wait_for(b"MAIN_DONE", mark)
        else:
            (root / "result.txt").write_text("First line\nFOLLOW_TARGET\n")
            editor.wait_for(b"HELLO_ROAM")
            mark = len(editor.output)
            editor.send(b"iAnother question\x1b[27u\x19")
            editor.wait_for(b"Accepted by Roam", mark)
            editor.wait_for(b"MARROW_RECEIVED", mark)
            mark = len(editor.output)
            editor.send(b"  S")
            editor.wait_for(b"Pi session info", mark)
            editor.wait_for(b"faux-1", mark)
            editor.wait_for(b"128000", mark)
            mark = len(editor.output)
            editor.send(b"q")
            editor.wait_for(b"MARROW_RECEIVED", mark)
            editor.send(b"gg/result.txt\r")
            editor.wait_for(b"1/1", mark)
            editor.send(b"gF")
            editor.wait_for(b"FOLLOW_TARGET", mark)
        editor.finish(b":qa!\r" if scenario == "agents" else b":qa\r")


if __name__ == "__main__":
    run(*sys.argv[1:])
