#!/usr/bin/env python3
"""Exercise bundled grammars in a real Marrow PTY from a foreign cwd."""

import argparse
from pathlib import Path
import runpy
import tempfile


CASES = runpy.run_path(str(Path(__file__).with_name("parity-pty.py")))
Case, Step = CASES["Case"], CASES["Step"]
ESC, paste = CASES["ESC"], CASES["paste"]


def blood_comment_cases():
    path = "runner.blood"
    before = b"fn run() {\r\n    /// Not part of this paragraph.\r\n"
    after = b"    //\r\n    // Leave   this alone.\r\n    run() // trailing    comment\r\n}"
    # Seven prefix columns + 70 ASCII letters + a space + a two-cell crab.
    start = b"    // " + b"a" * 70
    crab = " 🦀".encode()
    initial = {path: before + start + b"\r\n    // and\r\n    // more\r\n" + after}
    typed = {path: initial[path].replace(start, start + crab)}
    wrapped = {path: before + start + crab + b"\r\n    // and more\r\n" + after}
    yield Case(
        "blood-comment-live-middle-crlf-undo",
        initial, initial, b":q\r", path=path,
        steps=(
            Step(b"3GA" + paste(" 🦀") + ESC + b"jgq:w\r", CASES["SAVED"], wrapped),
            # Reflowing again must not create another history entry.
            Step(b"gqu:w\r", disk=typed),
            Step(b"u:w\r", disk=initial),
        ),
    )
    header = b"fn before() {}\n///\n///  Different spacing.\n"
    token = b"x" * 90
    yield Case(
        "blood-doc-comment-long-word-no-final-newline",
        {path: header + b"/// one two " + token + b" three four"},
        {path: header + b"/// one two\n/// " + token + b"\n/// three four"},
        b"Ggq:wq\r", path=path,
    )
    source = (b'let s = """\n    /// literal   text\n    """\n'
              b'let t = r#"\n// raw   text\n"#\n'
              b'run() // trailing   text\n//\n// untouched   paragraph')
    yield Case(
        "blood-comment-skip-literals-trailing-and-blank",
        {path: source}, {path: source}, b"2Ggq5Ggq7Ggqjgqj2gq:q\r", path=path,
    )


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
    yield Case(
        "blood-indent-incomplete-open-enter-closers",
        {path: b"fn hello() {"},
        {path: b"fn hello() {\n    foo()\n    call(\n        [\n            x\n        ]\n    )\n"
               b"    let sum = a +\n        b\n    done()\n}"},
        b"ofoo()\rcall(\r[\rx\r]\r)\rlet sum = a +\rb\rdone()\r}" + ESC + b":wq\r",
        path=path,
    )
    yield Case(
        "blood-indent-literal-closer-paste",
        {path: b"fn f() {"},
        {path: b"fn f() {\n    }"},
        b"o" + paste("}") + ESC + b":wq\r",
        path=path,
    )
    for name, unit in (("tabs", b"\t"), ("two", b"  ")):
        start = b"fn f() {\r\n" + unit + b"call( // )"
        yield Case(
            "blood-indent-keep-" + name,
            {path: start},
            {path: start + b"\r\n" + unit * 2 + b"x\r\n" + unit + b")"},
            b"GA\rx\r)" + ESC + b":wq\r",
            path=path,
        )
    literal = b'let s = """\n\t } // keep\n """\n'
    original = {path: b'fn f() {\nfoo()\n' + literal + b'call("}") // (\nlet sum = a +\nb\n}\n'}
    fixed = {path: b'fn f() {\n    foo()\n    ' + literal + b'    call("}") // (\n    let sum = a +\n        b\n}\n'}
    yield Case(
        "blood-reindent-literal-and-single-undo",
        original, fixed, b"gg=G:wq\r",
        steps=(Step(b"gg=G:w\r", CASES["SAVED"], fixed), Step(b"u:w\r", disk=original)),
        path=path,
    )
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
    path = "runner.rs"
    header = b"impl Runner {\r\n"
    metadata = "    /** Café 🦀 */\r\n    #[inline]\r\n".encode()
    first = b"    fn run(&self, left: usize) {\r\n        call(inner(19, 2), 3);\r\n    }\r\n"
    second = b"    fn next(&self, longer: usize) { call(longer, 3); }\r\n"
    footer = b"}\r\n"
    decoy = {"grammars/rust.bstb": b"not a grammar"}
    original = {**decoy, path: header + metadata + first + second + footer}
    edited_first = first.replace(b"left: usize", b"arg: usize, left: usize")
    edited_second = second.replace(b"longer: usize", b"arg: usize")
    changed = {**decoy, path: header + metadata + edited_first + edited_second + footer}
    wrapped = {**changed, path: changed[path].replace(b"inner(19, 2)", b"inner([19], [2])")}
    cut = {**decoy, path: header + edited_second + footer}
    yield Case(
        "rust-unsaved-params-surround-dot-visual-undo",
        original,
        changed,
        b":q\r",
        steps=(
            # Insert a parameter without saving, then change
            # it and dot-repeat on a different-width parameter in the next method.
            Step(b"4G0f,wi" + paste("β: usize, ") + ESC + "0fβciaarg: usize".encode() + ESC + b"7G0f,w.:w\r",
                 CASES["SAVED"], changed),
            Step(b"5G0f1ysia]f2.:w\r", disk=wrapped),
            Step(b"uu2G^vafd:w\r", disk=cut),
            Step(b"u:w\r", disk=changed),
        ),
        path=path,
    )
    malformed = b"fn broken() { outer(inner(1, 2), 3)\r\nfn valid() {}"
    yield Case(
        "rust-recovery-refuses-operator-and-its-insert-payload",
        {path: malformed},
        {path: malformed + b"!"},
        b"GA!" + ESC + b"gg0cif:q!\rdd" + paste("not an edit") + ESC + b"f1daa:wq\r",
        path=path,
    )
    typed = b"function pair<T>(x: T, y: T): T { return x; }\r\n"
    yield Case(
        "typescript-typed-swap-and-change",
        {"sample.ts": typed},
        {"sample.ts": b"function pair<T>(y: T, x: T): T { return y; }\r\n"},
        b"f(lSpcifreturn y;" + ESC + b":wq\r",
        path="sample.ts",
    )
    view = b"export const View = (x: string) => <p>{x}</p>;\r\n"
    yield Case("tsx-typed-arrow-motion-and-swap", {"view.tsx": typed + view},
               {"view.tsx": view + typed}, b"]mSFu\x12:wq\r", path="view.tsx")
    header = b"@decorate\r\nclass Example:\r\n"
    first = b"    @classmethod\r\n    def first(cls, x, y):\r\n        return x\r\n"
    second = b"    def second(self):\r\n        return 2\r\n"
    source = header + first + second
    expected = header + second + first.replace(b"x, y", b"y, x")
    yield Case("python-live-method-swap", {"class.py": source}, {"class.py": expected},
               b"]mjfxSpSf:wq\r", path="class.py")
    yield Case("python-class-object", {"class.py": source}, {"class.py": b""},
               b"5Gdacu\x12:wq\r", path="class.py")
    doc = b'def example():\r\n    """old"""\r\n    ...'
    yield Case("python-stub-docstring", {"stub.pyi": doc}, {"stub.pyi": doc.replace(b"old", b"new")},
               b"2Gfociynew" + ESC + b":wq\r", path="stub.pyi")


def motion_cases():
    prefix = b"// " + b"x" * 80000 + b"\n" + b"registerConfiguration('large editor fixture', true);\n" * 220
    large = prefix + b"function first() { return 1; }\nfunction second() { return 2; }\n"
    edited = prefix + b"function second() { return 2; }\nfunction first() { return 1; }\n"
    yield Case("extended-structural-swap", {"large.js": large}, {"large.js": edited},
               b"]mSf:wq\r", path="large.js")
    path = "live.rs"
    source = b"// origin\n/// first\n#[inline]\nfn first() {}\nfn second() {}"
    # The third function only exists in memory. Yank it from its start to
    # its inclusive end, then be sure Ctrl-O returns to the pre-motion caret.
    keys = b"Go" + paste("fn live() {}") + ESC + b"gg3]my]M\x0fA!" + ESC + b"G$p:wq\r"
    expected = source.replace(b"origin", b"origin!") + b"\nfn live() {}fn live() {}"
    yield Case("rust-live-function-jump-yank-and-return", {path: source}, {path: expected}, keys, path=path)

    path = "component.jsx"
    prefix = b"// origin\r\n"
    exported = "/** docs */\r\nexport const View = () => () => <b>café</b>;\r\n".encode()
    rest = b"function after() {}\r\n"
    source = prefix + exported + rest
    # Two distinct starts (the export with docs and the inner arrow).
    # Visual extends through the inner arrow's closing JSX tag, not the
    # outer declaration's semicolon, and undo restores the exact CRLF bytes.
    yield Case(
        "jsx-nested-function-starts-and-visual-end",
        {path: source}, {path: source}, b":q\r",
        steps=(
            Step(b"2]m[mv]Md:w\r", CASES["SAVED"], {path: prefix + b";\r\n" + rest}),
            Step(b"u:w\r", disk={path: source}),
        ), path=path,
    )

    path = "method.js"
    source = b"// origin\nclass Job {\n  /** run */\n  @trace\n  run() {\n    function nested() {}\n  }\n}\n"
    yield Case(
        "js-decorated-method-and-previous-nested-end",
        {path: source}, {path: source.replace(b"nested() {}", b"nested() {} // inner")},
        b"2]m[m2]M[Ma // inner" + ESC + b":wq\r", path=path,
    )

    path = "change.blood"
    source = b"namespace sample;\nfn a() {}\nfn b() { 1 }\n"
    yield Case(
        "blood-function-motion-change-dot-and-undo",
        {path: source}, {path: source}, b":q\r",
        steps=(
            Step(b"]mc]M// gone" + ESC + b"j0.:w\r", CASES["SAVED"],
                 {path: b"namespace sample;\n// gone\n// gone\n"}),
            Step(b"uu:w\r", disk={path: source}),
        ), path=path,
    )

    for label, path, body in (
        ("rust-malformed", "bad.rs", b"fn bad() { let x = ; }\nfn good() {}\n"),
        ("js-malformed", "bad.js", b"function bad() { let x = ; }\nfunction good() {}\n"),
        ("blood-no-js-fallback", "bad.blood", b"function fake() {}\nfn good() {}\n"),
        ("unsupported", "bad.txt", b"function good() {}\n"),
        ("typescript-malformed", "bad.ts", b"function bad(x: ) {}\nfunction good() {}\n"),
        ("oversized", "large.rs", b"// " + b"x" * 524288 + b"\nfn good() {}\n"),
        ("dense", "dense.rs", b"fn dense() {" + b"foo();" * 2200 + b"}\n"),
        ("no-wrap", "short.rs", b"fn good() {}\n"),
    ):
        source = b"// origin\n" + body
        count = b"2" if label == "no-wrap" else b""
        # A miss cannot move the caret. Refused Change holds text, paste,
        # quit and Ctrl-S until canceled. The later explicit save is valid.
        reason = {
            "oversized": b"Function motions are limited to 512 KiB",
            "unsupported": b"Function motions require Blood, Rust, Python, JS, JSX, TS or TSX",
            "no-wrap": b"No matching function boundary",
        }.get(label, b"Cannot verify function boundaries")
        keys = b"A!" + ESC + b"0c" + count + b"]M:q!\rdd" + paste("not an edit")
        yield Case(
            label + "-function-motion-refusal",
            {path: source}, {path: source.replace(b"origin", b"origin!")},
            b":wq\r", path=path,
            steps=(
                Step(count + b"]m", reason, {path: source}),
                Step(keys + CASES["SAVE"] + CASES["CANCEL"] + b":q\r", CASES["DIRTY_QUIT"], {path: source}),
                Step(ESC, CASES["DISMISSED"], {path: source}),
            ),
        )


def motion_usage(binary, root):
    root.mkdir()
    work = root / "work"
    work.mkdir()
    no_tools = root / "bin"
    no_tools.mkdir()
    env = CASES["fixture_env"](root)
    env["PATH"] = str(no_tools)
    env["MARROW_SPELL"] = "off"
    path = "usage.rs"
    source = b"// origin\nfn a() {}\nfn b() {}\nfn c() {}\nfn d() {}\n"
    (work / path).write_bytes(source)
    with CASES["Pty"](binary, work, path, env) as marrow:
        marrow.ready()
        since = len(marrow.output)
        marrow.send(b"2y2]")
        marrow.see(b"Next function end", since)
        # A paste isn't a suffix. Invalid suffixes aren't retried in Normal
        # or Visual, and a modified suffix cannot run a workspace shortcut.
        marrow.send(paste("M") + b"M]xv]d" + ESC + b"c]" + CASES["SAVE"] + b"d]" + CASES["CANCEL"])
        marrow.send(b"v]M" + ESC + b"[m]m[M]M")
        since = len(marrow.output)
        marrow.send(b"sk")
        marrow.see(b"Keymaps", since)
        since = len(marrow.output)
        marrow.send(paste("]M"))
        marrow.see(b"Next function end", since)
        since = len(marrow.output)
        marrow.send(CASES["CANCEL"])
        marrow.see(b"NORMAL usage.rs", since)
        marrow.send(b":q\r")
        marrow.finish()
    assert (work / path).read_bytes() == source
    counts_path = Path(env["XDG_STATE_HOME"]) / "marrow/usage-blood-v1/counts"
    def counts():
        header, *rows = counts_path.read_text().splitlines()
        assert header == "MARROW-USAGE-1" and counts_path.stat().st_mode & 0o077 == 0
        return {label: int(count) for count, label in (row.split("\t") for row in rows)}

    def function_counts():
        return {label: count for label, count in counts().items() if label.endswith(("[m", "]m", "[M", "]M"))}

    expected = {f"Normal {suffix}": 1 for suffix in ("y]M", "[m", "]m", "[M", "]M")} | {"Visual ]M": 1}
    assert function_counts() == expected, counts()
    # Reload the same private state and merge an increment, not a reset.
    with CASES["Pty"](binary, work, path, env) as marrow:
        marrow.ready()
        marrow.send(b"gg]m:q\r")
        marrow.finish()
    expected["Normal ]m"] += 1
    assert function_counts() == expected, counts()
    print("PASS function-motion ownership, discovery and usage persistence")


def swap_cases():
    path = "live.blood"
    first = "/// first 🦀\r\n@inline\r\nfn one(x: i64, long: str) {}\r\n".encode()
    second = b"fn two() { outer(inner(11, 2, 333,), 4) }\r\n"
    source = first + b"\r\n" + second
    swapped = second + b"\r\n" + first
    args = swapped.replace(b"11, 2, 333,", b"2, 333, 191,")
    yield Case(
        "blood-swap-docs-nested-live-arguments-dot-and-undo",
        {path: source}, {path: source}, b":q\r", path=path,
        steps=(
            Step(b"3GfoSf:w\r", CASES["SAVED"], {path: swapped}),
            Step(b"ggf1a" + paste("9") + ESC + b"Sp.:w\r", disk={path: args}),
            Step(b"uuu:w\r", disk={path: swapped}),
            Step(b"u:w\r", disk={path: source}),
        ),
    )
    path = "split.rs"
    first = b"fn one() {\r\n    a();\r\n}\r\n"
    second = b"fn two() {}\r\n"
    yield Case(
        "rust-swap-remaps-parked-split-in-the-gap",
        {path: first + b"\r\n" + second},
        {path: second + b"// parked\r\n" + first},
        b":qa\r", path=path,
        steps=(Step(b"4G:vsplit\rggSf\x1b[104;5ui// parked" + ESC + b":w\r", CASES["SAVED"],
                    {path: second + b"// parked\r\n" + first}),),
    )
    path = "component.jsx"
    a = b"/** A */\r\nexport const A = (x, y) => <b>{x}</b>;\r\n"
    b = b"export const B = () => <p/>;\r\n"
    yield Case(
        "jsx-swap-exported-arrows-counted-repeat-refusal-and-prior-dot",
        {path: a + b}, {path: a + b}, b":q\r", path=path,
        steps=(
            Step(b"2Gf<Sf:w\r", CASES["SAVED"], {path: b + a}),
            Step(b"1SF", b"Swap takes no count", {path: b + a}),
            Step(b"ggf<2..:w\r", CASES["SAVED"], {path: a + b}),
        ),
    )
    for name, path, source, keys in (
        ("rust-swap-typed-receiver", "refuse.rs", b"impl S { fn run(self: Box<Self>, z: i32) {} }", b"fsSp"),
        ("rust-swap-back-across-receiver", "refuse.rs", b"impl S { fn run(mut self: Box<Self>, z: i32) {} }", b"fzSP"),
        ("rust-swap-ordinary-comment", "refuse.rs", b"fn a() {}\n/// docs\n// plain\n#[inline]\nfn b() {}", b"Sf"),
        ("js-swap-field-fence", "refuse.js", b"class C { a() {} field = 1; b() {} }", b"faSf"),
        ("jsx-swap-rest-parameter", "refuse.jsx", b"const A = (x, ...more) => <i/>;", b"fxSp"),
        ("blood-swap-malformed-list", "refuse.blood", b"fn f() { call(1 2) }", b"f1Sp"),
        ("unsupported-swap", "refuse.txt", b"function f(a, b) {}", b"faSp"),
    ):
        yield Case(name, {path: source}, {path: source}, b":q\r", path=path,
                   steps=(Step(keys, b"No adjacent item to swap safely", {path: source}),))


def swap_usage(binary, root):
    root.mkdir()
    work = root / "work"
    work.mkdir()
    env = CASES["fixture_env"](root)
    env["PATH"] = str(root / "bin")
    env["MARROW_SPELL"] = "off"
    path = "owner.rs"
    source = b"fn first(x: i32, yy: i32) {}\nfn second() {}\n"
    (work / path).write_bytes(source)
    with CASES["Pty"](binary, work, path, env) as marrow:
        marrow.ready()
        since = len(marrow.output)
        marrow.send(b"fxS")
        marrow.see(b"Swap with next parameter or argument", since)
        # Neither paste nor a terminal autorepeat can supply the suffix.
        marrow.send(paste("p:qa!\n") + b"\x1b[112;1:2up")
        # Invalid suffixes aren't retried as edits, commands or workspace keys.
        since = len(marrow.output)
        marrow.send(b"SxS:SiS" + CASES["SAVE"] + b"S" + ESC + b"S" + CASES["CANCEL"])
        marrow.see(b"[+]", since)
        assert (work / path).read_bytes() == source
        marrow.send(b"SP0SfSF")
        since = len(marrow.output)
        marrow.send(b"sk")
        marrow.see(b"Keymaps", since)
        since = len(marrow.output)
        marrow.send(paste("SF"))
        marrow.see(b"Swap with previous function or method", since)
        since = len(marrow.output)
        marrow.send(CASES["CANCEL"])
        marrow.see(b"NORMAL owner.rs", since)
        # Both Visual surrounds remain independent of the Normal prefix.
        marrow.send(b"0vlS):w\r")
        marrow.wait(lambda: (work / path).read_bytes() == b"(fn)" + source[2:], "Visual S saved bytes")
        marrow.send(b"u0vlgs]:w\r")
        marrow.wait(lambda: (work / path).read_bytes() == b"[fn]" + source[2:], "Visual gs saved bytes")
        marrow.send(b"u:wq\r")
        marrow.finish()
    assert (work / path).read_bytes() == source
    counts = Path(env["XDG_STATE_HOME"]) / "marrow/usage-blood-v1/counts"
    _, *rows = counts.read_text().splitlines()
    labels = {label: int(count) for count, label in (row.split("\t") for row in rows)}
    for suffix in ("Sp", "SP", "Sf", "SF"):
        assert labels.get(f"Normal {suffix}") == 1, labels
        assert f"Visual {suffix}" not in labels
    assert "Normal x" not in labels and "Normal Ctrl-s" not in labels, labels
    print("PASS structural swap input ownership, discovery and usage")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=CASES["binary_path"])
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix="marrow-structural-pty-") as temp:
        for case in (*cases(), *blood_comment_cases(), *motion_cases(), *swap_cases()):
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
            env["MARROW_SPELL"] = "off"
            for name, content in case.initial.items():
                (work / name).write_bytes(content)
            with CASES["Pty"](args.binary, work, case.path, env) as marrow:
                marrow.ready()
                for step in case.steps:
                    since = len(marrow.output)
                    marrow.send(step.keys)
                    marker = step.notice[1] if isinstance(step.notice, tuple) else step.notice
                    if marker is not None:
                        marrow.see(marker, since)
                    marrow.wait(lambda: CASES["disk_matches"](work, step.disk),
                                f"saved snapshot after {step.keys!r}")
                marrow.send(case.quit_keys)
                marrow.finish()
            actual = CASES["disk_bytes"](work)
            assert actual == case.expected, (case.name, actual, case.expected)
            print(f"PASS {case.name}")
        motion_usage(args.binary, Path(temp) / "function-motion-usage")
        swap_usage(args.binary, Path(temp) / "structural-swap-usage")


if __name__ == "__main__":
    main()
