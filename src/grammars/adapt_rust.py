#!/usr/bin/env python3
"""Adapt pinned tree-sitter-rust 0.24.2 to scanner-free Blood input (MIT).

See LICENSE.tree-sitter-rust and README.md. Only for offline regeneration.
"""

import argparse
import hashlib
from pathlib import Path

UPSTREAM = "e2b851418e14e3bacec9ef5993e0f8f05196a76641a5e1d488ab86d6973b3dc4"


def replace_section(src, start, end, replacement):
    first = src.index(start)
    last = src.index(end, first + len(start))
    return src[:first] + replacement + src[last:]


def adapt(src):
    src = replace_section(src, "  externals:", "  supertypes:", "")
    # The input adapter translates Rust's wide Pattern_White_Space to
    # same-width ASCII spaces outside literals and comments.
    src = src.replace(r"    /\s/,", r"    /[\t-\r ]/,", 1)
    # The input adapter checks escape/character boundaries, rewrites only the
    # bodies and delimiters of raw strings and nested block comments, and
    # refuses ambiguous decimal trailing dots. No grammar rules are inferred
    # from that scan; the rest of the Rust productions remain upstream.
    src = replace_section(src, "    string_literal:", "    boolean_literal:", r'''    string_literal: _ => token(/[bc]?"([^"\\]|\\[\s\S])*"/),

    raw_string_literal: _ => token(/[bc]?r"[^"]*"/),

    char_literal: _ => token(/b?'([^'\\\r\n\t]|\\(u\{[0-9a-fA-F_]+\}|x[0-9a-fA-F]{2}|[^xu]))'/),

    // Do not eat the dot in 1.method() or 1..2. The adapter refuses
    // unsupported trailing-dot numbers rather than parsing them as fields.
    float_literal: _ => token(seq(
      /[0-9][0-9_]*/,
      choice(
        seq(/\.[0-9][0-9_]*/, optional(/[eE][+-]?_*[0-9][0-9_]*/)),
        /[eE][+-]?_*[0-9][0-9_]*/,
      ),
      optional(choice('f32', 'f64')),
    )),

''')
    src = replace_section(src, "    line_comment:", "    _path:", r'''    line_comment: _ => token(/\/\/[^\n]*/),

    block_comment: _ => token(/\/\*([^*]|\*+[^*/])*\*+\//),

''')
    # Only the adapter may mark a conventional byte-zero shebang. In
    # particular, a broken `#! [...]` must not disappear as a shebang.
    return replace_section(src, "    shebang:", "    _reserved_identifier:", r'''    shebang: _ => /\x01[^\n]*\n/,

''')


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
