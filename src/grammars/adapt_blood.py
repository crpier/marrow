#!/usr/bin/env python3
"""Adapt Anomaly's pinned v0.0.22 grammar to Marrow's scanner-free Blood input.

Upstream grammar and scanner: Copyright (c) 2026 Anomaly, MIT.
See LICENSE.blood and README.md. Only for offline regeneration.
"""

import argparse
import hashlib
from pathlib import Path

UPSTREAM = "bab0fbf1c46e19cad5e2f18588ee0cd6071f73b98b110fb43ad7cbdcbf41ba1a"


def adapt(src: str) -> str:
    # The same bytes must survive in the CST as the original delimiters. Marrow
    # substitutes SOH/STX/ETX only at *non*-postfix opens and detached dots.
    # The control tokens are not whitespace and are impossible in source input.
    begin = src.index("  // Scanned in src/scanner.c:")
    end = src.index("  conflicts:", begin)
    src = src[:begin] + src[end:]
    src = src.replace("choice(alias($._no_nl_lparen, '('), '(')", "'('")
    src = src.replace("alias($._no_nl_lparen, '(')", "POSTFIX_PAREN")
    src = src.replace("alias($._no_nl_lbracket, '[')", "POSTFIX_BRACKET")
    src = src.replace("alias($._member_dot, '.')", "MEMBER_DOT")
    src = src.replace("'('", "choice('(', alias('\\x01', '('))")
    src = src.replace("'['", "choice('[', alias('\\x02', '['))")
    src = src.replace("'.'", "choice('.', alias('\\x03', '.'))")
    # Dotted names outside expressions aren't subject to postfix guards, so
    # the ordinary dot replacements above also apply to type / bare paths.
    src = src.replace("POSTFIX_PAREN", "'('")
    src = src.replace("POSTFIX_BRACKET", "'['")
    src = src.replace("MEMBER_DOT", "'.'")
    src = src.replace("choice($._no_postfix_open, $._expr)", "$._expr")
    src = src.replace("choice($._no_postfix_open, $._no_member_dot, field('operand', $._expr))", "field('operand', $._expr)")
    src = src.replace("choice($._no_postfix_open, $._no_detached_dot, $._expr)", "$._expr")
    # The lexical adapter masks plain fragments and normalizes raw literals.
    # Interpolation expressions and escapes still use upstream grammar rules.
    src = src.replace("    string: $ => seq(", r'''    raw_string: _ => token(/r"[^"]*"/),

    string_content: _ => token.immediate(/[^"\\$]+/),

    string: $ => seq(''')
    # Give call arguments their own tree node (not the callee or type args).
    src = src.replace("_call_arg_list", "arguments")
    # CR is a line break for the upstream scanner, not part of a comment.
    for token in ("#!", r"\/\/\/", r"\/\/"):
        src = src.replace(token + r"[^\n]*", token + r"[^\r\n]*")
    # The compiler accepts physical breaks in b"..." / c"..." as well.
    # The lexical adapter validates the escapes and C-string restrictions.
    for token in ('b"', 'c"'):
        src = src.replace(token + r'''([^"\\\n]|\\[^\n])*"''', token + r'''([^"\\]|\\[^\r\n])*"''')
    return src


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("upstream", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    if args.upstream.resolve() == args.output.resolve():
        cli.error("refusing to overwrite the upstream grammar")
    source = args.upstream.read_bytes()
    if hashlib.sha256(source).hexdigest() != UPSTREAM:
        cli.error("unexpected upstream grammar.js SHA-256")
    args.output.write_bytes(adapt(source.decode("utf-8")).encode("utf-8"))


if __name__ == "__main__":
    main()
