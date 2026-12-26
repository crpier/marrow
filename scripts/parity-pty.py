#!/usr/bin/env python3
"""Compare saved bytes from archived Rust Den (0ad1f57) and Marrow in separate PTYs.

From the repo root on POSIX with Python 3.10+:
    python3 scripts/parity-pty.py --rust-binary /path/to/rust-den --blood-binary .blood/marrow
"""

import argparse
from dataclasses import dataclass
import errno
import fcntl
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

FILE = "sample.txt"
ESC = b"\x1b[27u"  # CSI-u Escape avoids timing ambiguity when batched with the next key.
REDO = b"\x1b[114;5u"
SAVE = b"\x1b[115;5u"
CANCEL = b"\x03"
ALTERNATE = b"\x1b[54;5u"  # Ctrl-6
TIMEOUT = 8


def paste(text):
    return b"\x1b[200~" + text.encode() + b"\x1b[201~"


@dataclass(frozen=True)
class Step:
    keys: bytes
    # Await fresh terminal output (one shared marker or Rust/Blood markers).
    # With no marker for this frontend, await the exact disk snapshot instead.
    notice: bytes | tuple[bytes | None, bytes | None] | None = None
    disk: dict[str, bytes] | None = None
    other_writer: bytes | None = None


@dataclass(frozen=True)
class Case:
    name: str
    initial: dict[str, bytes]
    expected: dict[str, bytes]
    quit_keys: bytes
    steps: tuple[Step, ...] = ()
    path: str | None = FILE
    prior_visit: tuple[str, bytes] | None = None  # File and motion before an orderly exit.


def edit(name, initial, keys, expected, *, path=FILE):
    return Case(name, {path: initial}, {path: expected}, keys + b":wq\r", path=path)


SAVED = (b"Written", b"Wrote")
DIRTY_QUIT = b"Discard"
# Both editors restore their document caret after dismissing the review.
DISMISSED = b"\x1b[?25h"
# A count can be drawn while the search prompt still owns input. Observe
# it before submitting, then wait for a fresh editor mode after Enter or
# Ctrl-C; Rust can hold input while the accepted search is pending.
SEARCH_CLOSED = b"NORMAL"
TWO_INSERT_GROUPS = b"iAB\x1b[CCD" + ESC  # Right splits Insert into two edit transactions.
SUBSTITUTE_SOURCE = b"foo foo\r\nfoo bar foo\r\nfoo foo\r\nend\r\n"
RESUME_SOURCE = b"first row\nsecond row\nabcdefgh"
RESUME_EDIT = b"first row\nsecond row\nabcd!fgh"
VISIT_CARET = (FILE, b"3G4l")


CASES = (
    edit("counted-grapheme-delete", "e\u0301👩‍💻界abc".encode(), b"3x", b"abc"),
    edit("unicode-paste-and-backspace", b"seed", b"A" + paste("界e\u0301👩‍💻") + b"\x7f" + ESC,
         "seed界e\u0301".encode()),
    edit("operator-count-product", b"one two three four five six seven", b"2d3w", b"seven"),
    edit("absolute-line-and-vertical-operator", b"one\ntwo\nthree\nfour", b"3Gdk", b"one\nfour"),
    edit("counted-find-replace", b"aa:bb:cc:dd", b"2f:r|", b"aa:bb|cc:dd"),
    edit("delete-till", b"aa:bb:cc", b"dt:", b":bb:cc"),
    edit("backward-find-repeat", b"a:a:a:z", b"$F:;r|", b"a:a|a:z"),
    edit("operator-find-repeat", b"a-b-c-d", b"f-d;", b"ac-d"),
    edit("characterwise-yank-counted-put", "e\u0301👩‍💻界".encode(), b"yl2p", "e\u0301e\u0301e\u0301👩‍💻界".encode()),
    edit("linewise-yank-put-crlf", b"one\r\ntwo\r\nlast", b"yyjp", b"one\r\ntwo\r\none\r\nlast"),
    edit("linewise-yank-end-mark", "seed\r\né👩‍💻\r\nlast".encode(),
         b"lrx2yyG`]i!" + ESC, "sxed\r\né!👩‍💻\r\nlast".encode()),
    edit("backwards-yank-start-mark", b"seed\r\nalpha beta\r\nlast",
         b'j$"ay0G`[i!' + ESC, b"seed\r\n!alpha beta\r\nlast"),
    Case("counted-crlf-blank-lines", {FILE: b"indented\r\nnext"}, {FILE: b"\r\nindented\r\nnext"},
         b"uu[ :wq\r", (
        Step(b"2] j3.:w\r", SAVED, {FILE: b"indented\r\n" + b"\r\n" * 5 + b"next"}),
    )),
    edit("blank-below-unterminated-eof", b"one\r\nlast", b"G2] iend" + ESC,
         b"one\r\nlast\r\nend\r\n"),
    edit("shift-last-insert-group", b"first\r\nlast", b"iintro\rsecond\r" + ESC + b"Gyy2>pG<pu",
         b"  intro\r\n  second\r\nfirst\r\nlast"),
    edit("shift-last-linewise-put-at-eof", b"first\r\nlast", b"yyGpgg>p",
         b"first\r\nlast\r\n  first\r\n"),
    edit("shift-last-deletion-point", "head\r\nremove 🦀\r\nkeep e\u0301".encode(), b"jddgg>p",
         "head\r\n  keep e\u0301".encode()),
    edit("shift-last-unicode-append-and-undo", "1é\r\nnext".encode(),
         b"A" + "👩‍💻".encode() + ESC + b"G>p.u", "  1é👩‍💻\r\nnext".encode()),
    edit("shift-no-change-after-yank", b"first\r\nlast", b"yyG>p<p", b"first\r\nlast"),
    edit("shift-last-lands-without-an-edit", b"first\r\nlast", b"A!" + ESC + b"G<p.iB" + ESC,
         b"first!B!\r\nlast"),
    edit("shift-last-sparse-edit-includes-gap", b"one 1\r\ngap\r\nthree 3\r\nlast", b"V2jg\x01G>p",
         b"  one 2\r\n  gap\r\n  three 5\r\nlast"),
    edit("shift-last-marks-end-of-group", b"first\r\nlast", b"iintro\rsecond\r" + ESC + b"G>pG`]iB" + ESC,
         b"  intro\r\n B second\r\nfirst\r\nlast"),
    edit("blank-lines-update-change-marks-not-registers", b"head\r\nmid\r\ntail",
         b'"ayl2] G`]iB' + ESC + b'"ap', b"head\r\nBh\r\n\r\nmid\r\ntail"),
    edit("shift-last-rejects-counted-dot", b"first\r\nlast", b"iintro\rsecond\r" + ESC + b"G>pG2.",
         b"  intro\r\n  second\r\nfirst\r\nlast"),
    edit("change-word-object-and-dot", b"alpha beta gamma", b"ciwX" + ESC + b"w.", b"X X gamma"),
    edit("dot-recomputes-counted-motion", b"a bb ccc dddd end", b"2dw.", b"end"),
    edit("rust-yank-ahead-keeps-caret", "// here\nfn f() { /* 👩‍💻 */ }\n".encode(), b"yifP",
         "/* 👩‍💻 */// here\nfn f() { /* 👩‍💻 */ }\n".encode(), path="sample.rs"),
    edit("rust-whole-function-change", b"/// docs\r\n#[inline]\r\nfn run() { call(); }\r\n",
         b"cafnew" + ESC, b"new\r\n", path="sample.rs"),
    edit("rust-inner-function-crlf-dot", b"fn a() {\r\n    one()\r\n}\r\nfn b() { two() }",
         b"cif42" + ESC + b"4G0.", b"fn a() {\r\n    42\r\n}\r\nfn b() { 42 }", path="sample.rs"),
    edit("rust-function-motion-yank-with-metadata",
         b"// before\r\n/// docs\r\n#[inline]\r\nfn a() {}\r\nfn b() {}",
         b"]my]MG$p",
         b"// before\r\n/// docs\r\n#[inline]\r\nfn a() {}\r\nfn b() {}/// docs\r\n#[inline]\r\nfn a() {}",
         path="sample.rs"),
    edit("rust-function-motion-nested-ends-and-return",
         b"// before\nfn outer() {\n    fn inner() {}\n}\nfn last() {}",
         b"2]Ma // outer end" + ESC + b"\x0fA!" + ESC,
         b"// before!\nfn outer() {\n    fn inner() {}\n} // outer end\nfn last() {}",
         path="sample.rs"),
    edit("rust-function-motion-miss-keeps-return",
         b"// origin\nfn outer() {\n    fn inner() {}\n}\nfn last() {}",
         b"2]m9]m\x0fA!" + ESC,
         b"// origin!\nfn outer() {\n    fn inner() {}\n}\nfn last() {}", path="sample.rs"),
    edit("rust-function-motion-reverse-visual",
         b"// origin\nfn outer() {\n    fn inner() {}\n}\nfn last() {}",
         b"3]mv[MyG$p",
         b"// origin\nfn outer() {\n    fn inner() {}\n}\nfn last() {}}\nf", path="sample.rs"),
    # Identical consecutive write notifications can be elided by the
    # renderer. Verify the reverse swap in its own session so the undo
    # sequence never races a second asynchronous save.
    edit("rust-swap-live-arguments-crlf-reverse",
         b"fn f() { outer(inner(111, 2, 33,), 4); }\r\n", b"f1li9" + ESC + b"Sp.SP",
         b"fn f() { outer(inner(2, 1911, 33,), 4); }\r\n", path="swap.rs"),
    Case("rust-swap-live-arguments-crlf-undo-dot",
         {"swap.rs": b"fn f() { outer(inner(111, 2, 33,), 4); }\r\n"},
         {"swap.rs": b"fn f() { outer(inner(1911, 2, 33,), 4); }\r\n"}, b"SPuuu:wq\r", (
        Step(b"f1li9" + ESC + b"Sp.:w\r", SAVED,
             {"swap.rs": b"fn f() { outer(inner(2, 33, 1911,), 4); }\r\n"}),
    ), path="swap.rs"),
    Case("rust-swap-method-metadata-caret-and-undo",
         {"swap.rs": b"impl T {\n  /// first\n  #[inline]\n  fn one(&self) {}\n\n  fn two(&self) {}\n}\n"},
         {"swap.rs": b"impl T {\n  /// first\n  #[inline]\n  fn one(&self) {}\n\n  fn two(&self) {}\n}\n"}, b"uu:wq\r", (
        Step(b"4GfoSfrO:w\r", SAVED,
             {"swap.rs": b"impl T {\n  fn two(&self) {}\n\n  /// first\n  #[inline]\n  fn One(&self) {}\n}\n"}),
    ), path="swap.rs"),
    edit("jsx-swap-exported-const-with-docs",
         b"/** first */\nexport const A = () => <b/>;\n\nexport function B() {}\n",
         b"2Gf<Sf", b"export function B() {}\n\n/** first */\nexport const A = () => <b/>;\n", path="swap.jsx"),
    edit("rust-outer-function-visual-metadata",
         b"fn outer() {\n    /// docs\n    #[inline]\n    // reason\n    fn nested() { body(); }\n    nested();\n}\n",
         b"2G^vafd", b"fn outer() {\n    nested();\n}\n", path="sample.rs"),
    edit("rust-whole-function-lookahead", b"// above" + b"\n" * 10 + b"#[inline]\n\nfn f() {}\nfn g() {}\n",
         b"daf", b"// above" + b"\n" * 10 + b"fn g() {}\n", path="sample.rs"),
    edit("rust-around-typed-parameter-at-separator", "fn f(a: u8, #[allow(unused)] β: (u8, u8)) {}\r\n".encode(),
         b"f,daa", b"fn f(a: u8) {}\r\n", path="sample.rs"),
    edit("rust-inner-argument-masked-raw-string", 'fn f() { outer(inner(r##"1, 🦀 }"##, 2), 3); }'.encode(),
         b"f1cia9" + ESC, b"fn f() { outer(inner(9, 2), 3); }", path="sample.rs"),
    edit("counted-insert", b"tail", b"3i!?" + ESC, b"!?!?!?tail"),
    edit("word-delete-keeps-crlf", b"one\r\ntwo\r\n", b"dw", b"\r\ntwo\r\n"),
    edit("insert-crlf-into-unterminated-file", b"one\r\nlast", b"A!\rnext" + ESC, b"one!\r\nnext\r\nlast"),
    edit("join-with-and-without-spacing", b"a\r\n  b\r\n  c\r\nend", b"JgJ", b"a b  c\r\nend"),
    edit("visual-spaced-join-dot-count-replaces-span", b"a\r\n  b\r\nc\r\n  d\r\n\te\r\nf\r\n  g\r\nh\r\nend\r\n",
         b"2GVkJj3.j.", b"a b\r\nc d e\r\nf g h\r\nend\r\n"),
    edit("visual-literal-join-dot-count-replaces-span", b"a\r\n  b\r\nc\r\n  d\r\n\te\r\nf\r\n  g\r\nh\r\nend\r\n",
         b"v2jgJj3.", b"a  bc\r\n  d\tef\r\n  g\r\nh\r\nend\r\n"),
    edit("arrows-home-end-and-delete", b"one\nabc\nlast", b"\x1b[B\x1b[F\x1b[D\x1b[3~\x1b[HrA",
         b"one\nAc\nlast"),
    edit("insert-delete-joins-crlf", b"one\r\nlast", b"A\x1b[3~" + ESC, b"onelast"),
    edit("blocked-motion-find-and-cancelled-operator", b"one\ntwo", b"dkdf?d" + ESC + b"i!" + ESC,
         b"!one\ntwo"),
    edit("paragraph-and-word-motion", b"one\n\ntwo\nthree", b"}wx", b"one\n\nwo\nthree"),
    edit("command-looking-paste-in-insert", b"seed", b"i" + paste("top\n:q!\n") + ESC, b"top\n:q!\nseed"),
    edit("pasted-grapheme-replacement", b"abc", b"r" + paste("e\u0301"), "e\u0301bc".encode()),
    edit("append-on-empty-final-crlf-line", b"one\r\nlast\r\n", b"GA!" + ESC, b"one\r\nlast\r\n!"),
    edit("normal-open-above-and-below-crlf", b"one\r\nlast", b"joafter" + ESC + b"Obetween" + ESC,
         b"one\r\nlast\r\nbetween\r\nafter"),
    edit("normal-counted-open-line", b"root\nlast", b"3ohello" + ESC, b"root\nhello\nhello\nhello\nlast"),
    edit("normal-delete-through-matching-bracket", b"(a(b)c) tail", b"d%", b" tail"),
    edit("normal-last-nonblank-and-counted-linewise-delete", b"abc  \n  def \n  ghi\nlast", b"g_r!j2d_",
         b"ab!  \nlast"),
    edit("normal-backward-word-and-WORD-ends", b"alpha/beta gamma", b"$gEx0wwgex", b"alphabet gamma"),
    edit("visual-characterwise-grapheme-delete-and-dot", "e\u0301👩‍💻 abcdef".encode(), b"vldw.", b" cdef"),
    edit("visual-backward-change-and-reselect", b"abc def ghi", b"2lv2hcX" + ESC + b"gvd", b" def ghi"),
    edit("visual-linewise-counted-delete-undo-redo", b"one\r\ntwo\r\nthree\r\nfour", b"V2jdu" + REDO, b"four"),
    edit("visual-line-change-repeats-extent", b"one\r\ntwo\r\nthree\r\nfour", b"Vjcnew" + ESC + b"j.",
         b"new\r\nnew"),
    edit("visual-named-linewise-yank-and-put", b"one\r\ntwo\r\nlast", b'Vj"ayGyw"aP',
         b"one\r\ntwo\r\none\r\ntwo\r\nlast"),
    edit("named-register-append-and-one-shot", b"one two three", b'"ayww"Ayww"bxx"aP', b"one two one two ree"),
    edit("named-register-dot-keeps-source", b"one two", b'"ayl"apwyw.', b"oone towo"),
    edit("macro-counted-and-last-playback", b"cat dog owl bat", b"qaciW!" + ESC + b"wq2@a@@", b"! ! ! !"),
    edit("macro-uppercase-appends", b"abcdefgh", b"qaxqqAxq@a", b"efgh"),
    # tests/text_object_lookahead.rs: operators and Visual lookup leave the
    # intervening gap untouched and prefer an enclosing pair over lookahead.
    edit("object-counted-word-after-whitespace", b"  \n    one two three", b"2diw", b"  \n     three"),
    edit("object-pair-enclosing-depth", b"(x (nested))", b"5l2di(", b"()"),
    edit("object-pair-forward-past-unclosed-opener", b"lead (unclosed (ok)", b"da(", b"lead (unclosed "),
    edit("object-pair-lookahead-line-ten", b" \r\n" * 10 + b"  (pair)", b"da(", b" \r\n" * 10 + b"  "),
    edit("object-pair-lookahead-stops-before-line-eleven", b" \r\n" * 11 + b"  (pair)", b"da(",
         b" \r\n" * 11 + b"  (pair)"),
    edit("object-escaped-quote-visual-lookahead", '"earlier" x \\"ignored\n  "a\\"👩‍💻" keep'.encode(),
         b'fxxvi"d', b'"earlier"  \\"ignored\n  "" keep'),
    # tests/structural_editing.rs: remove an acronym subword, then trim the
    # text but not the indentation or CRLF of a different line.
    edit("object-identifier-acronym-and-indented-line",
         b"    alpha_beta_gamma;  \r\n    myHTTPServer;\r\n\r\nnext", b"2GfHdisggdi_",
         b"    \r\n    myServer;\r\n\r\nnext"),
    # tests/operators_repeat.rs: ys preserves a prior yank and dot resolves
    # a new target; counted yss wraps the line bodies but not the indent.
    edit("surround-motion-dot-keeps-yank", "e\u0301lan first\r\nother row".encode(), b"yiwys$)j0.gg0P",
         "e\u0301lan(e\u0301lan first)\r\n(other row)".encode()),
    edit("surround-counted-lines-keep-indentation", b"  one\r\n  two\r\n  three", b"2yss]",
         b"  [one\r\n  two]\r\n  three"),
    # tests/editing_basics.rs: a failed surround repeat preserves its recipe
    # for the next pair; Visual S wraps the selection instead of a motion.
    edit("surround-change-delete-and-dot-after-miss", "(( 界 ))\r\n{\r\n  Ω\r\n}\r\n{next}\r\n".encode(),
         b"3lds)j0cs}]4gg.5gg.", "( 界 )\r\n[\r\n  Ω\r\n]\r\n[next]\r\n".encode()),
    edit("surround-visual-word", b"cat dog owl", b'wviwS"', b'cat "dog" owl'),
    edit("surround-visual-gs-repeats-exact-graphemes", "a é界tail\r\nb 👩‍💻Ωrest\r\nlast".encode(),
         b"3lvhgs]u" + REDO + b"2G02l.3G0gs)", "a [é界]tail\r\nb [👩‍💻Ω]rest\r\n(last)".encode()),
    edit("surround-visual-gs-cancels-and-refuses", b"alpha beta",
         b"vlgs" + ESC + b"0vl2gs]" + ESC + b"0vlgsx" + ESC + b"0rA", b"Alpha beta"),
    # Separate sessions make each transaction boundary independently observable
    # without issuing another undo while an asynchronous save is still settling.
    edit("undo-latest-insert-group", b"abc", TWO_INSERT_GROUPS + b"u", b"ABabc"),
    edit("undo-both-insert-groups", b"abc", TWO_INSERT_GROUPS + b"uu", b"abc"),
    edit("redo-first-insert-group", b"abc", TWO_INSERT_GROUPS + b"uu" + REDO, b"ABabc"),
    edit("redo-both-insert-groups", b"abc", TWO_INSERT_GROUPS + b"uu" + REDO * 2, b"ABaCDbc"),
    Case("save-shortcut-in-insert", {FILE: b"tail"}, {FILE: b"+!tail"}, b"!" + ESC + b":wq\r", (
        Step(b"i+" + SAVE, SAVED, {FILE: b"+tail"}),
    )),
    Case("dirty-quit-blocked-then-save", {FILE: b"tail"}, {FILE: b"draft tail"}, b":wq\r", (
        Step(b"idraft " + ESC + b":q\r", DIRTY_QUIT, {FILE: b"tail"}),
        Step(ESC, DISMISSED),
    )),
    Case("force-quit-discards-only-unsaved-edit", {FILE: b"tail"}, {FILE: b"saved tail"},
         b"A discarded" + ESC + b":q!\r", (Step(b"isaved " + ESC + b":w\r", SAVED, {FILE: b"saved tail"}),)),
    Case("unknown-command-does-not-write", {FILE: b"tail"}, {FILE: b"draft tail"}, CANCEL + b":wq\r", (
        Step(b"idraft " + ESC + b":w!\r", (b"Not implemented", b"Unknown command"), {FILE: b"tail"}),
    )),
    Case("blocked-export-to-existing-file", {FILE: b"tail", "taken.txt": b"keep"},
         {FILE: b"draft tail", "taken.txt": b"keep"}, b":wq\r", (
        Step(b"idraft " + ESC + b":w taken.txt\r", (b"already exists", b"already exists"),
             {FILE: b"tail", "taken.txt": b"keep"}),
    )),
    Case("external-change-blocks-save-and-quit", {FILE: b"before"}, {FILE: b"other writer"}, b":q!\r", (
        Step(b"i" + paste("local ") + ESC, (b"local before", b"local before"), other_writer=b"other writer"),
        Step(b":wq\r", (b"Save failed", b"Save failed"), {FILE: b"other writer"}),
    )),
    Case("export-copy-retains-backing-path", {FILE: b"tail"},
         {FILE: b"draft tail!", "copy with spaces.txt": b"draft tail"}, b"A!" + ESC + b":wq\r", (
        # Rust can refuse :q until its async save completion arrives; Blood
        # exports synchronously, so use the disk snapshot without toast text.
        Step(b"idraft " + ESC + b":w copy with spaces.txt\r", (b"Copy written", None),
             {FILE: b"tail", "copy with spaces.txt": b"draft tail"}),
        # Check dirty state before the next edit. :wq must then update only
        # the original backing file, leaving the exported draft untouched.
        Step(b":q\r", DIRTY_QUIT, {FILE: b"tail", "copy with spaces.txt": b"draft tail"}),
        Step(ESC, DISMISSED),
    )),
    Case("buffer-cycle-keeps-edits-and-carets",
         {FILE: b"abcdef", "second.txt": b"uvwxyz", "third.txt": b"third buffer"},
         {FILE: b"abcxYf", "second.txt": b"uvwxXZ", "third.txt": b"third buffer"}, b":qa\r", (
        # Use unique document text (not the command's filename) to wait for
        # each switch, including the Rust frontend's asynchronous file opens.
        Step(b"3lrx:e second.txt\r", b"uvwxyz"),
        Step(b"$rZ:e third.txt\r", b"third buffer"),
        Step(b":bn\r", b"abcxef"),
        Step(b"lrY:bp\r", b"third buffer"),
        Step(b":bp\r", b"uvwxyZ"),
        Step(b"hrX:w\r", SAVED, {FILE: b"abcdef", "second.txt": b"uvwxXZ", "third.txt": b"third buffer"}),
        Step(b":bp\r", b"abc"),
        Step(b":w\r", SAVED, {FILE: b"abcxYf", "second.txt": b"uvwxXZ", "third.txt": b"third buffer"}),
    )),
    Case("alternate-buffer-keeps-independent-undo", {FILE: b"first", "second.txt": b"other"},
         {FILE: b"first", "second.txt": b"Other"}, b":wq\r", (
        Step(b"rx:e second.txt\r", b"other"),
        Step(b"rO" + ALTERNATE, b"xirst"),
        Step(b"u" + ALTERNATE, b"Other"),
    )),
    # Adapt the destination-newline case in tests/registers.rs to two files.
    Case("named-linewise-register-shared-across-buffers", {FILE: b"red\nstays", "second.txt": b"blue\r\nlast"},
         {FILE: b"red\nstays", "second.txt": b"blue\r\nred\r\nred\r\nlast"}, b'y$"a2p:wq\r', (
        Step(b'"ayy:e second.txt\r', b"blue"),
    )),
    Case("macro-slot-and-last-playback-shared-across-buffers", {FILE: b"spring", "second.txt": b"winter"},
         {FILE: b"ring", "second.txt": b"inter"}, b"@@:wq\r", (
        Step(b"qaxq:w\r", SAVED, {FILE: b"pring", "second.txt": b"winter"}),
        Step(b":e second.txt\r", b"winter"),
        Step(b"@a:w\r", SAVED, {FILE: b"pring", "second.txt": b"inter"}),
        Step(ALTERNATE, b"pring"),
    )),
    # tests/search.rs: a counted search lands on the second hit, 2n wraps
    # to the first, and N goes backward to the third. The edit pins the last
    # location in bytes; a canceled draft must not replace the accepted query.
    Case("search-counted-repeat-wrap-and-cancel", {FILE: b"fox cat cat cat"}, {FILE: b"fox cat cat !at"},
         b"2nNr!:wq\r", (
        Step(b"2/cat", b"2/3"),
        Step(b"\r", SEARCH_CLOSED, {FILE: b"fox cat cat cat"}),
        Step(b"?fox", b"1/1"),
        Step(CANCEL, SEARCH_CLOSED),
    )),
    # tests/substitution.rs: first per line, escaped regex/replacement, and
    # accepted Exact search reuse (the dot is literal, with smart case).
    Case("substitute-current-line-first-match", {FILE: SUBSTITUTE_SOURCE},
         {FILE: b"foo foo\r\nbar bar foo\r\nfoo foo\r\nend\r\n"}, b":wq\r", (
        Step(b"j$:s/foo/bar/\r", b"Replaced 1", {FILE: SUBSTITUTE_SOURCE}),
    )),
    Case("substitute-escaped-delimiter-and-replacement", {FILE: b"foo/a foo/b\r\nfoo/c\r\n"},
         {FILE: b"[foo/a]/&\\ [foo/b]/&\\\r\n[foo/c]/&\\\r\n"}, b":wq\r", (
        Step(rb":%s/foo\/[a-z]/[&]\/\&\\/g" + b"\r", b"Replaced 3", {FILE: b"foo/a foo/b\r\nfoo/c\r\n"}),
    )),
    Case("substitute-reuses-exact-search", {FILE: b"a.b A.B axb\na.b"}, {FILE: b"X X axb\nX"}, b":wq\r", (
        Step(b"/a.b", b"2/3"),
        Step(b"\r", SEARCH_CLOSED),
        # The trailing digit can share a cell with the old search count;
        # a partial redraw needn't print it again. The saved bytes pin the count.
        Step(b":%s//X/g\r", b"Replaced ", {FILE: b"a.b A.B axb\na.b"}),
    )),
    Case("substitute-review-is-atomic-and-undoable", {FILE: SUBSTITUTE_SOURCE},
         {FILE: b"pear foo\r\npear bar pear\r\npear pear\r\nend\r\n", "undone.txt": SUBSTITUTE_SOURCE},
         REDO + b":wq\r", (
        Step(b"G:%s/foo/pear/gc\r", ('"foo" → "pear"'.encode(), b"1/6 y/n/a"), {FILE: SUBSTITUTE_SOURCE}),
        Step(b"yna", b"Replaced 5", {FILE: SUBSTITUTE_SOURCE}),
        Step(b"u:w undone.txt\r", (b"Copy written", None), {FILE: SUBSTITUTE_SOURCE, "undone.txt": SUBSTITUTE_SOURCE}),
    )),
    Case("scratch-first-write-names-file", {}, {"notes with spaces.txt": b"draft!"}, b"A!" + ESC + b":wq\r", (
        Step(b"idraft" + ESC + b":w notes with spaces.txt\r", SAVED, {"notes with spaces.txt": b"draft"}),
    ), path=None),
    Case("new-file-save-and-quit", {}, {FILE: b"created\nlast"}, b"icreated\rlast" + ESC + b":wq\r"),
    Case("clean-quit-keeps-empty-file", {FILE: b""}, {FILE: b""}, b":q\r"),
    # The next edit witnesses the actual restored caret, not just status text.
    Case("startup-resumes-caret", {FILE: RESUME_SOURCE}, {FILE: RESUME_EDIT}, b"r!:wq\r",
         prior_visit=VISIT_CARET),
    Case("split-resumes-caret", {FILE: RESUME_SOURCE, "origin.txt": b"origin"},
         {FILE: RESUME_EDIT, "origin.txt": b"origin"}, b":qa\r", (
        Step(b":vsplit sample.txt\r", b"abcdefgh"),
        Step(b"r!:w\r", SAVED, {FILE: RESUME_EDIT, "origin.txt": b"origin"}),
    ), path="origin.txt", prior_visit=VISIT_CARET),
)


def fixture_env(root):
    # Start from an allow-list, not os.environ: no user's Git, editor, shell,
    # display, agent, or editor configuration is needed by these .txt workflows.
    env = {
        "PATH": os.defpath,
        "LANG": "C.UTF-8",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "MARROW_LSP": "off",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CEILING_DIRECTORIES": str(root),
    }
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME",
                "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_DIRS", "XDG_DATA_DIRS", "TMPDIR"):
        location = root / key.lower()
        location.mkdir(mode=0o700)
        env[key] = str(location)
    return env


class Pty:
    """The parity oracle is on disk; raw output is only for synchronization."""

    def __init__(self, binary, work, path, env):
        self.output = bytearray()
        self.master, self.slave = os.openpty()
        try:
            self.original = termios.tcgetattr(self.slave)
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", 14, 96, 0, 0))
            args = [binary] if path is None else [binary, path]
            self.child = subprocess.Popen(args, cwd=work, env=env, preexec_fn=self.controlling_terminal,
                                          stdin=self.slave, stdout=self.slave, stderr=self.slave)
        except BaseException:
            os.close(self.master)
            os.close(self.slave)
            raise

    @staticmethod
    def controlling_terminal():
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            if self.child.poll() is None:
                try:
                    os.killpg(self.child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.child.wait(timeout=TIMEOUT)
        finally:
            os.close(self.master)
            os.close(self.slave)

    def read(self, timeout=0.05):
        if select.select([self.master], [], [], timeout)[0]:
            try:
                self.output.extend(os.read(self.master, 65536))
            except OSError as error:
                if error.errno != errno.EIO:
                    raise

    def send(self, keys):
        if os.write(self.master, keys) != len(keys):
            raise AssertionError(f"short PTY write for {keys!r}")

    def wait(self, predicate, description, *, running=True):
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            exited = self.child.poll() is not None
            if running and exited:
                break
            if predicate():
                return
            self.read()
        raise AssertionError(f"did not observe {description}; exit={self.child.poll()!r}; "
                             f"PTY tail={bytes(self.output[-1200:])!r}")

    def see(self, marker, since=0):
        self.wait(lambda: self.output.find(marker, since) != -1, repr(marker))

    def ready(self):
        self.see(b"NORMAL")
        if b"\x1b[?1049h" not in self.output or termios.tcgetattr(self.slave)[3] & termios.ICANON:
            raise AssertionError("did not enter the interactive terminal")

    def finish(self):
        self.wait(lambda: self.child.poll() is not None, "clean exit", running=False)
        while select.select([self.master], [], [], 0)[0]:
            before = len(self.output)
            self.read(0)
            if len(self.output) == before:  # EOF or EIO on a revoked PTY.
                break
        if self.child.returncode != 0:
            raise AssertionError(f"exit status {self.child.returncode}; PTY tail={bytes(self.output[-1200:])!r}")
        if b"\x1b[?1049l" not in self.output:
            raise AssertionError("did not leave the alternate screen")
        if sys.platform != "darwin" and termios.tcgetattr(self.slave) != self.original:
            raise AssertionError("did not restore terminal attributes")


def disk_bytes(work):
    return {path.relative_to(work).as_posix(): path.read_bytes() for path in work.rglob("*") if path.is_file()}


def disk_matches(work, expected):
    try:
        return disk_bytes(work) == expected
    except FileNotFoundError:
        return False  # A staging file disappeared during the directory walk.


def run_case(case, binary, root, flavor):
    work = root / "work"
    work.mkdir(parents=True)
    env = fixture_env(root)
    # Saved-byte comparisons need no external tools, and archived Den does
    # not honor MARROW_LSP (including when a language server is installed).
    no_tools = root / "bin"
    no_tools.mkdir()
    env["PATH"] = str(no_tools)
    env["MARROW_SPELL"] = "off"
    for name, content in case.initial.items():
        (work / name).write_bytes(content)
    # Restart fixtures intentionally reuse only this case's private state.
    if case.prior_visit is not None:
        path, motion = case.prior_visit
        with Pty(binary, work, path, env) as marrow:
            marrow.ready()
            marrow.send(motion + b":qa\r")
            marrow.finish()
        if (actual := disk_bytes(work)) != case.initial:
            raise AssertionError(f"prior visit changed the fixture: {actual!r}")
    with Pty(binary, work, case.path, env) as marrow:
        marrow.ready()
        for step in case.steps:
            since = len(marrow.output)
            marrow.send(step.keys)
            marker = step.notice[flavor] if isinstance(step.notice, tuple) else step.notice
            if marker is not None:
                # An asynchronous save can publish bytes before the editor
                # processes its completion. Wait for the receipt first.
                marrow.see(marker, since)
                if step.disk is not None and (actual := disk_bytes(work)) != step.disk:
                    raise AssertionError(f"after {step.keys!r}: expected {step.disk!r}, got {actual!r}")
            elif step.disk is not None:
                marrow.wait(lambda: disk_matches(work, step.disk), f"disk snapshot {step.disk!r} after {step.keys!r}")
            else:
                raise AssertionError(f"missing checkpoint for {step.keys!r}")
            if step.other_writer is not None:
                (work / FILE).write_bytes(step.other_writer)
        marrow.send(case.quit_keys)
        marrow.finish()
    return disk_bytes(work)


def binary_path(value):
    path = Path(value).resolve()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise argparse.ArgumentTypeError(f"not an executable file: {path}")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rust-binary", type=binary_path)
    parser.add_argument("--blood-binary", type=binary_path)
    parser.add_argument("--case", action="append", metavar="NAME",
                        help="run a named fixture instead of the full corpus (repeatable)")
    parser.add_argument("--list", action="store_true", help="list the fixture names and exit")
    parser.add_argument("--strict", action="store_true", help="compatibility flag; all fixtures are always strict")
    args = parser.parse_args()
    names = {case.name for case in CASES}
    if args.list:
        for case in CASES:
            print(case.name)
        return 0
    if not args.rust_binary or not args.blood_binary:
        parser.error("--rust-binary and --blood-binary are required to run the fixtures")
    unknown = set(args.case or ()) - names
    if unknown:
        parser.error(f"unknown fixture(s): {', '.join(sorted(unknown))}; see --list")
    cases = [case for case in CASES if args.case is None or case.name in args.case]
    failures = 0
    with tempfile.TemporaryDirectory(prefix="marrow-parity-") as temp:
        root = Path(temp).resolve()
        for case in cases:
            results = {}
            problems = []
            for i, (name, binary) in enumerate((("Rust", args.rust_binary), ("Blood", args.blood_binary))):
                try:
                    results[name] = run_case(case, binary, root / case.name / name, i)
                except (AssertionError, OSError, subprocess.SubprocessError) as error:
                    problems.append(f"{name}: {error}")
            for name, actual in results.items():
                if actual != case.expected:
                    problems.append(f"{name}: expected {case.expected!r}, got {actual!r}")
            if len(results) == 2 and results["Rust"] != results["Blood"]:
                problems.append("Rust and Blood saved different bytes")
            if problems:
                failures += 1
                print(f"FAIL {case.name}:\n  " + "\n  ".join(problems), flush=True)
            else:
                print(f"OK   {case.name}", flush=True)
    print(f"{len(cases) - failures}/{len(cases)} matched; {failures} failure(s)")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
