#!/usr/bin/env python3
"""Exercise Blood and JS/JSX structural objects in a real Marrow PTY from a foreign cwd."""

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
    path = "runner.blood"
    header = b"namespace demo;\r\n"
    doc = "/// Équipe 🦀\r\n".encode()
    first = b"fn Runner.first(x: str, y: str) -> str needs { Printer } {\r\n  outer(send(x, y), x)\r\n}\r\n"
    second = b"fn Runner.next(left: str, right: str) -> str {\r\n  outer(send(left, right), left)\r\n}\r\n"
    orig = {path: header + doc + first + second}
    edited_first = first.replace(b"(x: str, y", b"(middle: str, x: str, y")
    edited_second = second.replace(b"(left: str, right", b"(middle: str, right")
    changes = {path: header + doc + edited_first + edited_second}
    only_second = {path: header + edited_second}
    yield Case(
        "blood-unsaved-params-visual-whole-method-dot-undo",
        orig,
        changes,
        b":q\r",
        steps=(
            Step(b"3G0f(li" + paste("temp: str, ") + ESC + b"0f(lciamiddle: str" + ESC + b"6G0f(l.:w\r",
                 CASES["SAVED"], changes),
            Step(b"2Gvafd:w\r", disk=only_second),
            Step(b"u:w\r", disk=changes),
        ),
        path=path,
    )
    initial = b"fn run() {\n  send(wrap(1, 2), 3)\n}\nfn next() {\n  collect(1234, 5)\n}\n"
    changed = {path: initial.replace(b"wrap(1,", b"wrap(19,")}
    body = b"emit(wrap(19, 2), 3)"
    repeated = {path: b"fn run() {\n  " + body + b"\n}\nfn next() {\n  " + body + b"\n}\n"}
    yield Case(
        "blood-unsaved-nested-arguments-function-dot-undo",
        {path: initial},
        {path: initial},
        b":q\r",
        steps=(
            # Alter an inner argument without saving before selecting it.
            Step(b"2G0f1i8" + ESC + b"0f8cia19" + ESC + b":w\r", CASES["SAVED"], changed),
            Step(b"gg0cif" + body + ESC + b"4G0.:w\r", disk=repeated),
            Step(b"uu:w\r", disk=changed),
            Step(b"uu:w\r", disk={path: initial}),
        ),
        path=path,
    )
    malformed = b"namespace demo;\nfn broken() { outer(inner(1, 2), 3)\nfn valid() { 1 }"
    yield Case(
        "blood-recovery-refuses-operator-and-its-insert-payload",
        {path: malformed},
        {path: malformed + b"!"},
        b"GA!" + ESC + b"2G0cif:q!\rdd" + ESC + b"2Gf1daa:wq\r",
        path=path,
    )
    js_shaped_blood = b"function not_blood() { return 1; }\n"
    yield Case(
        "blood-does-not-use-the-javascript-grammar",
        {path: js_shaped_blood},
        {path: js_shaped_blood},
        b"daf:q\r",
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
    with tempfile.TemporaryDirectory(prefix="marrow-structural-pty-") as temp:
        for case in cases():
            root = Path(temp) / case.name
            # The existing PTY runner isolates user state and uses a foreign
            # working directory. Prepare only subdirectories for decoy files.
            work = root / "work"
            for name in case.initial:
                (work / name).parent.mkdir(parents=True, exist_ok=True)
            env = CASES["fixture_env"](root)
            # No language server or real workspace executable is needed here.
            no_tools = root / "bin"
            no_tools.mkdir()
            env["PATH"] = str(no_tools)
            env["MARROW_LSP"] = "off"
            for name, content in case.initial.items():
                (work / name).write_bytes(content)
            with CASES["Pty"](args.binary, work, case.path, env) as marrow:
                marrow.ready()
                for step in case.steps:
                    since = len(marrow.output)
                    marrow.send(step.keys)
                    if step.notice is not None:
                        marrow.see(step.notice[1], since)
                    marrow.wait(lambda: CASES["disk_matches"](work, step.disk),
                             f"saved snapshot after {step.keys!r}")
                marrow.send(case.quit_keys)
                marrow.finish()
            actual = CASES["disk_bytes"](work)
            assert actual == case.expected, (case.name, actual, case.expected)
            print(f"PASS {case.name}")


if __name__ == "__main__":
    main()
