#!/usr/bin/env python3
"""Exercise JS/JSX structural text objects in a real Den PTY from a foreign cwd."""

import argparse
from pathlib import Path
import runpy
import tempfile


CASES = runpy.run_path(str(Path(__file__).with_name("parity-pty.py")))
Case, Step = CASES["Case"], CASES["Step"]
ESC, paste = CASES["ESC"], CASES["paste"]


def cases():
    path = "component.jsx"
    header = b"// before\r\n"
    doc = b"/** first */\r\n"
    first = b"export const First = (x, y) => <p>Hi {x}</p>;\r\n"
    second = b"export const Next = (left, right) => <p>Bye {left}</p>;\r\n"
    edited_first = first.replace(b"(x, y)", b"(middle, x, y)")
    edited_second = second.replace(b"(left, right)", b"(middle, right)")
    decoys = {"grammars/javascript.bstb": b"not a grammar", "tables/javascript.bstb": b"not a grammar"}
    after_changes = {**decoys, path: header + doc + edited_first + edited_second}
    after_visual = {**decoys, path: header + edited_second}
    yield Case(
        "jsx-unsaved-params-visual-undo-dot",
        {**decoys, path: header + doc + first + second},
        after_changes,
        b":q\r",
        steps=(
            # Insert an unsaved parameter. Change exactly it, then repeat at
            # another parameter with a different extent. Neither command can
            # succeed via a stale parse or a hard-coded replay span.
            Step(b"3G0f(li" + paste("β, ") + ESC + "0fβciamiddle".encode() + ESC + b"4G0f(l.:w\r",
                 CASES["SAVED"], after_changes),
            Step(b"3G^vafd:w\r", disk=after_visual),
            Step(b"u:w\r", disk=after_changes),
        ),
        path=path,
    )
    malformed = b"function broken() { return <div>;"
    yield Case(
        "malformed-change-swallows-queued-body",
        {path: malformed},
        {path: malformed + b"!"},
        b"A!" + ESC + b"0cif:q!\rdd" + ESC + b":wq\r",
        path=path,
    )
    js_shaped_ts = b"function not_js() { return 1; }\n"
    yield Case(
        "typescript-does-not-use-the-javascript-grammar",
        {"sample.ts": js_shaped_ts},
        {"sample.ts": js_shaped_ts},
        b"daf:q\r",
        path="sample.ts",
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=CASES["binary_path"])
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix="den-structural-pty-") as temp:
        for case in cases():
            root = Path(temp) / case.name
            # The existing PTY runner isolates user state and uses a foreign
            # working directory. Prepare only subdirectories for decoy files.
            work = root / "work"
            for name in case.initial:
                (work / name).parent.mkdir(parents=True, exist_ok=True)
            env = CASES["fixture_env"](root)
            for name, content in case.initial.items():
                (work / name).write_bytes(content)
            with CASES["Pty"](args.binary, work, case.path, env) as den:
                den.ready()
                for step in case.steps:
                    since = len(den.output)
                    den.send(step.keys)
                    if step.notice is not None:
                        den.see(step.notice[1], since)
                    den.wait(lambda: CASES["disk_matches"](work, step.disk),
                             f"saved snapshot after {step.keys!r}")
                den.send(case.quit_keys)
                den.finish()
            actual = CASES["disk_bytes"](work)
            assert actual == case.expected, (case.name, actual, case.expected)
            print(f"PASS {case.name}")


if __name__ == "__main__":
    main()
