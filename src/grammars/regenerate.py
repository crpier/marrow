#!/usr/bin/env python3
"""Embed pinned Tree-sitter parser.c *data* as Blood BSTB v2 resources.

No C preprocessor, compiler, eval of C expressions, or executed grammar code.
The supported initializer / lexer DSL is deliberately small; unknown forms fail.
Wire layout follows Anomaly Blood v0.0.20 pkg/tree_sitter/table.blood (MIT).
"""

import argparse
import ast
import base64
import hashlib
import itertools
from pathlib import Path
import re
import struct
import zlib


MAX_CP = 0x10FFFF
STOP = 65535
USE_RANGES = 65534
SKIP = 32768
PINS = {
    "python": (
        "a451d78f25b35d503ad0dec17306f614f4c8b57283a641d7b1021b51d8cc8016",
        "0cd75ffaf3a8d168152edd6ff2cc6beb9324cfda6ea2fbe2ecb3d8967daa27d5",
    ),
    "typescript": (
        "9d4f3f60f2de7797705c28468b35c81058f579a2102d22a321dd334fdb3c0194",
        "e9726b55978ec454f2f7a605c1bcf8ae71e9789b3f56951ec1ced49db94ef464",
    ),
    "tsx": (
        "71f14594a2387f5a988b65e20e7de7f6c6b2e20bf8a9b1a86a14c6e5b39df72a",
        "7a5937715f8d30020fdae93b7e54875e67a9d212877c72a839e6b8277fa7c9a5",
    ),
    "javascript": (
        "67209ca7ef6e1a4f74e29e48b5928455f892fe1821a3960fbcd62f4e972f7384",
        "e0640cfff2608513aaca6a5daa5597e8e1462352f859d4117566e9707b9f4936",
    ),
    "blood": (
        "8fec04bad88f8725e84d2ce8edf496cfd9a869546fcdfc40cfbad1eea45a3f68",
        "0e49bb442f362cd82b00f16834bcdfb291135ec7eeac88c7a9b169e882759a1b",
    ),
    "rust": (
        "39f62add1722aae0d938dd832d122238755caca6161c662a3e1bfa3308131e5f",
        "7d553d7d65d65477166bf007f59d526c1978d0dc566db0084aa3765e27847328",
    ),
}
JS_EXTERNALS = (
    "ts_external_token__automatic_semicolon", "ts_external_token__template_chars",
    "ts_external_token__ternary_qmark", "ts_external_token_html_comment",
    "ts_external_token_PIPE_PIPE", "ts_external_token_escape_sequence",
    "ts_external_token_regex_pattern", "ts_external_token_jsx_text",
)
TOKEN = re.compile(r'''\s+|//[^\n]*|/\*.*?\*/|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|'''
                   r'''-?(?:0[xX][a-fA-F0-9]+|[0-9]+)|[A-Za-z_]\w*|&&|\|\||[!=<>]=|[.(){}\[\],;=:!<>]''', re.S)


class Tokens:
    def __init__(self, src, names):
        self.items = []
        self.i = 0
        self.names = names
        pos = 0
        while pos < len(src):
            m = TOKEN.match(src, pos)
            if not m:
                raise ValueError(f"unknown token: {src[pos:pos + 50]!r}")
            pos = m.end()
            t = m[0]
            if not (t.isspace() or t.startswith(("//", "/*"))):
                self.items.append(t)

    def peek(self):
        return self.items[self.i] if self.i < len(self.items) else None

    def take(self, expected=None):
        t = self.peek()
        if t is None or expected is not None and t != expected:
            raise ValueError(f"expected {expected!r}, found {t!r} near {self.items[self.i:self.i+8]}")
        self.i += 1
        return t

    def eat(self, t):
        if self.peek() != t:
            return False
        self.i += 1
        return True

    def sequence(self, value, end):
        out = []
        while not self.eat(end):
            out.append(value())
            if not self.eat(","):
                self.take(end)
                break
        return out

    def value(self):
        t = self.take()
        if t == "{":
            return self.initializer()
        if t[0].isdigit() or t[0] == "-":
            return int(t, 0)
        if t[0] == "'":
            return ord(ast.literal_eval(t))
        if t[0] == '"':
            return ast.literal_eval(t.replace(r"\?", "?"))
        if self.eat("("):
            args = self.sequence(self.value, ")")
            if t in ("STATE", "ACTIONS"):
                a, = args
                return a
            if t == "SMALL_STATE":
                a, = args
                return a - self.names["LARGE_STATE_COUNT"]
            if t in ("SHIFT", "SHIFT_REPEAT", "SHIFT_EXTRA", "REDUCE", "ACCEPT_INPUT", "RECOVER"):
                return (t, args)
            raise ValueError(f"unknown macro {t}")
        return self.names[t]

    def initializer(self):
        out = {}
        index = 0

        def entry():
            nonlocal index
            if self.eat("."):
                key = self.take()
                self.take("=")
            else:
                if self.eat("["):
                    index = self.value()
                    self.take("]")
                    self.take("=")
                key = index
                index += 1
            if key in out:
                raise ValueError(f"duplicate initializer {key}")
            out[key] = self.value()

        self.sequence(entry, "}")
        return out


def array(data, size=None, default=0):
    if size is None:
        size = max(data, default=-1) + 1
    if any(not isinstance(i, int) or not 0 <= i < size for i in data):
        raise ValueError(f"array initializer outside declared length {size}")
    return [data.get(i, default) for i in range(size)]


def matrix(data, rows, cols):
    return [array(row, cols) for row in array(data, rows, {})]


def pack(fmt, rows):
    make = struct.Struct("<" + fmt).pack
    return b"".join(make(*row) for row in rows)


def ints(fmt, values):
    return pack(fmt, ((v,) for v in values))


def string(value):
    data = value.encode("utf-8")
    return struct.pack("<H", len(data)) + data


class Grammar:
    def __init__(self, src):
        self.src = src
        self.names = {"true": 1, "false": 0, "NULL": "", "ts_builtin_sym_end": 0}
        self.names.update((n, int(v)) for n, v in re.findall(r"^#define (\w+) ([0-9]+)$", src, re.M))
        for body in re.findall(r"^enum ts_\w+ \{\n(.*?)^\};", src, re.S | re.M):
            for k, v in re.findall(r"^\s*(\w+) = ([0-9]+),$", body, re.M):
                self.names[k] = int(v)
        self.charsets = {k: list(tuple(array(row, 2)) for row in array(self.read(k)))
                         for k in re.findall(r"^static const TSCharacterRange (\w+)\[", src, re.M)}

    def declaration(self, key):
        return re.search(r"^static const [^\n]*\b" + key + r"(?P<dims>(?:\[\w*\])+) = "
                         r"(?P<body>\{.*?^\});", self.src, re.S | re.M)

    def read(self, key):
        m = self.declaration(key)
        if not m:
            raise ValueError(f"missing initializer {key}")
        t = Tokens(m["body"], self.names)
        obj = t.value()
        if t.peek() is not None:
            raise ValueError(f"initializer did not end: {key}")
        return obj

    def declared_rows(self, key):
        m = self.declaration(key)
        dim = re.match(r"\[(\d+)\]", m["dims"])
        if not dim:
            raise ValueError(f"expected numeric row count for {key}")
        return int(dim[1])

    def dfa(self, key):
        m = re.search(r"^static bool " + key + r"\(TSLexer \*lexer, TSStateId state\) \{\n(.*?)^\}",
                      self.src, re.M | re.S)
        if not m:
            raise ValueError(f"missing lexer {key}")
        prefix = r"\s*START_LEXER\(\);\s*(?:eof = lexer->eof\(lexer\);\s*)?switch \(state\) \{"
        switch = re.match(prefix, m[1])
        if not switch:
            raise ValueError(f"unexpected lexer prologue in {key}")
        t = Tokens(m[1][switch.end():], self.names)
        state_rows, ascii_runs, unicode_ranges = [], {}, {}
        for state in itertools.count():
            if t.eat("default"):
                t.take(":"); t.take("return"); t.take("false"); t.take(";"); t.take("}")
                if t.peek() is not None:
                    raise ValueError(f"unexpected lexer epilogue in {key}")
                break
            t.take("case")
            if t.value() != state:
                raise ValueError(f"nonsequential lexer states in {key}")
            t.take(":")
            acc = STOP
            bounds = set(range(129)) | {MAX_CP + 1}
            rules = []
            while not t.eat("END_STATE"):
                op = t.take()
                t.take("(")
                if op == "ACCEPT_TOKEN":
                    if acc != STOP or rules:
                        raise ValueError("unexpected position of ACCEPT_TOKEN")
                    acc = t.value()
                    t.take(")")
                elif op == "ADVANCE_MAP":
                    args = t.sequence(t.value, ")")
                    pairs = dict(zip(args[::2], args[1::2], strict=True))
                    bounds.update(b for a in pairs for b in (a, a + 1))
                    rules.append(lambda cp, eof, pairs=pairs: pairs.get(cp))
                elif op == "if":
                    condition = condition_at(t, bounds, self.charsets)
                    t.take(")")
                    action = t.take()
                    t.take("(")
                    target = t.value()
                    t.take(")")
                    if action == "SKIP":
                        target |= SKIP
                    elif action != "ADVANCE":
                        raise ValueError(f"unknown lexer action {action}")
                    rules.append(lambda cp, eof, c=condition, a=target: a if c(cp, eof) else None)
                else:
                    raise ValueError(f"unknown lexer statement {op}")
                t.take(";")
            t.take("("); t.take(")"); t.take(";")

            def step(cp, eof=False):
                for rule in rules:
                    act = rule(cp, eof)
                    if act is not None:
                        return act
                return STOP

            def runs(spans):
                merged = []
                for lo, hi in spans:
                    act = step(lo)
                    if act == STOP:
                        continue
                    if merged and merged[-1][1] + 1 == lo and merged[-1][2] == act:
                        lo, _, _ = merged.pop()
                    merged.append((lo, hi, act))
                return tuple(merged)

            ascii_row = runs((cp, cp) for cp in range(128))
            sorted_bounds = sorted(b for b in bounds if 128 <= b <= MAX_CP + 1)
            unicode_row = runs((lo, after - 1) for lo, after in zip(sorted_bounds, sorted_bounds[1:]))
            rstart = intern(unicode_ranges, unicode_row)
            astart = intern(ascii_runs, ascii_row)
            state_rows.append((acc, step(0, True), USE_RANGES if unicode_row else STOP, 0,
                               rstart, len(unicode_row), astart, len(ascii_row)))
        for _, act, *_ in state_rows:
            if act != STOP and act & (SKIP - 1) >= len(state_rows):
                raise ValueError(f"invalid EOF target in {key}")
        sections = (pack("HHHHIIII", state_rows) + pack("BBH", flatten(ascii_runs))
                    + pack("IIH2x", flatten(unicode_ranges)))
        return (len(state_rows), sum(map(len, ascii_runs)), sum(map(len, unicode_ranges))), sections

    def extract(self, name="javascript"):
        abi, syms, aliases, tokens, ext, states, large_states, fields, prods, alias_len = (
            self.names[k] for k in ("LANGUAGE_VERSION", "SYMBOL_COUNT", "ALIAS_COUNT", "TOKEN_COUNT",
                                    "EXTERNAL_TOKEN_COUNT", "STATE_COUNT", "LARGE_STATE_COUNT", "FIELD_COUNT",
                                    "PRODUCTION_ID_COUNT", "MAX_ALIAS_SEQUENCE_LENGTH"))
        if abi not in (14, 15):
            raise ValueError(f"unsupported ABI {abi}")
        # C action indices are offsets into interleaved entry/record arrays. BSTB
        # uses separate packed arrays, so rewrite terminal cells to dense entry ids.
        original = array(self.read("ts_parse_actions"))
        ids, entries, actions = {}, [], []
        pos = 0
        while pos < len(original):
            spec = original[pos]["entry"]
            count, reusable = spec["count"], spec["reusable"]
            ids[pos] = len(entries)
            entries.append((len(actions), count, reusable))
            actions.extend(action_row(*a) for a in original[pos + 1:pos + 1 + count])
            pos += 1 + count
        if len(actions) + len(entries) != len(original):
            raise ValueError("invalid action count")

        large = matrix(self.read("ts_parse_table"), large_states, syms)
        large_rle = []
        remapped = (ids[val] if sym < tokens else val for row in large for sym, val in enumerate(row))
        for nonzero, group in itertools.groupby(remapped, bool):
            if nonzero:
                large_rle.extend(group)
            else:
                left = sum(1 for _ in group)
                while left:
                    run = min(65535, left)
                    large_rle.extend((0, run))
                    left -= run

        small_map = array(self.read("ts_small_parse_table_map"), states - large_states)
        small = array(self.read("ts_small_parse_table"))
        used = set()
        for offset in sorted(set(small_map)):
            pos = offset + 1
            for _ in range(small[offset]):
                val, count = small[pos:pos + 2]
                kinds = {sym < tokens for sym in small[pos + 2:pos + 2 + count]}
                if kinds == {True}:
                    small[pos] = ids[val]
                elif kinds != {False}:
                    raise ValueError("mixed terminal/nonterminal group")
                pos += 2 + count
            if pos > len(small) or any(i in used for i in range(offset, pos)):
                raise ValueError("invalid sparse table rows")
            used.update(range(offset, pos))
        if len(used) != len(small):
            raise ValueError("sparse table contains unused cells")

        metadata = array(self.read("ts_symbol_metadata"), syms + aliases, {})
        meta = bytes(row.get("visible", 0) | (row.get("named", 0) << 1)
                     | (row.get("supertype", 0) << 2) for row in metadata)
        symbol_names = b"".join(map(string, array(self.read("ts_symbol_names"), syms + aliases)))
        field_names = b"".join(map(string, array(self.read("ts_field_names"), fields + 1)))
        field_slices = pack("HH", ((row.get("index", 0), row.get("length", 0))
                                   for row in array(self.read("ts_field_map_slices"), prods, {})))
        field_entries = array(self.read("ts_field_map_entries"))
        fme = pack("HBB", ((row[0], row[1], row.get("inherited", 0)) for row in field_entries))
        alias_seqs = ints("H", flatten(matrix(self.read("ts_alias_sequences"), prods, alias_len)))
        modes = pack("HHH", ((row.get("lex_state", 0) % 65536, row.get("external_lex_state", 0),
                              row.get("reserved_word_set_id", 0))
                             for row in array(self.read("ts_lex_modes"), states, {})))
        main_head, main_dfa = self.dfa("ts_lex")
        kw = re.search(r"^    \.keyword_capture_token = (\w+),$", self.src, re.M)
        kw_head, kw_dfa = self.dfa("ts_lex_keywords") if kw else ((0, 0, 0), b"")
        external_rows = self.declared_rows("ts_external_scanner_states") if ext else 0
        external_data = b""
        # Blood selects the external scanner by the BSTB name. Only this
        # dispatch tag is shared; each dialect retains its own parser data.
        if name in ("typescript", "tsx"):
            name = "javascript"
        if name == "javascript" and tuple(self.names[k] for k in JS_EXTERNALS) != tuple(range(ext)):
            raise ValueError("no matching JavaScript scanner for external token order")
        if ext:
            if name != "javascript":
                raise ValueError(f"{name} grammar must have no external tokens")
            external_data = (ints("H", array(self.read("ts_external_scanner_symbol_map"), ext))
                             + bytes(flatten(matrix(self.read("ts_external_scanner_states"), external_rows, ext))))
        rw_max = self.names.get("MAX_RESERVED_WORD_SET_SIZE", 0)
        rw_rows = self.declared_rows("ts_reserved_words") if rw_max else 0
        reserved = ints("H", flatten(matrix(self.read("ts_reserved_words"), rw_rows, rw_max))) if rw_max else b""
        primary = ints("H", array(self.read("ts_primary_state_ids"), states))
        head = b"BSTB" + struct.pack(
            "<27I", 2, abi, syms, aliases, tokens, ext, external_rows, states, large_states, fields, prods,
            alias_len, *main_head, *kw_head, self.names[kw[1]] if kw else 0, rw_rows, rw_max,
            len(entries), len(actions), len(field_entries), len(small), len(large_rle), 1,
        )
        return b"".join((head, string(name), ints("H", large_rle), ints("I", small_map), ints("H", small),
                         meta, symbol_names, field_names, field_slices, fme, alias_seqs, modes,
                         pack("IBB2x", entries), pack("BBHHh", actions), main_dfa, kw_dfa,
                         external_data, reserved, primary))


def flatten(rows):
    return itertools.chain.from_iterable(rows)


def intern(table, row):
    if row not in table:
        table[row] = sum(map(len, table))
    return table[row]


def condition_at(t, bounds, charsets):
    """Generated C conditions have ||/&& precedence, comparisons, sets and eof."""
    def atom():
        if t.eat("("):
            expr = either()
            t.take(")")
            return expr
        if t.eat("!"):
            expr = atom()
            return lambda cp, eof: not expr(cp, eof)
        if t.eat("eof"):
            return lambda cp, eof: eof
        if t.eat("set_contains"):
            t.take("(")
            spans = charsets[t.take()]
            t.take(",")
            size = t.value()
            t.take(","); t.take("lookahead"); t.take(")")
            if size != len(spans):
                raise ValueError("wrong character-set size")
            bounds.update(b for lo, hi in spans for b in (lo, hi + 1))
            return lambda cp, eof: any(lo <= cp <= hi for lo, hi in spans)
        left = None if t.eat("lookahead") else t.value()
        cmp = t.take()
        right = None if t.eat("lookahead") else t.value()
        if (left is None) == (right is None):
            raise ValueError("expected one lookahead operand")
        fixed = right if left is None else left
        bounds.update((fixed, fixed + 1))
        op = {"==": int.__eq__, "!=": int.__ne__, "<=": int.__le__, "<": int.__lt__,
              ">=": int.__ge__, ">": int.__gt__}[cmp]
        if left is None:
            return lambda cp, eof: op(cp, right)
        return lambda cp, eof: op(left, cp)

    def both():
        clauses = [atom()]
        while t.eat("&&"):
            clauses.append(atom())
        return clauses[0] if len(clauses) == 1 else lambda cp, eof: all(c(cp, eof) for c in clauses)

    def either():
        clauses = [both()]
        while t.eat("||"):
            clauses.append(both())
        return clauses[0] if len(clauses) == 1 else lambda cp, eof: any(c(cp, eof) for c in clauses)

    return either()


def action_row(kind, args):
    if kind == "SHIFT":
        state, = args
        return 0, 0, state, 0, 0
    if kind == "SHIFT_EXTRA" and not args:
        return 0, 1, 0, 0, 0
    if kind == "SHIFT_REPEAT":
        state, = args
        return 0, 2, state, 0, 0
    if kind == "REDUCE":
        sym, children, precedence, production = args
        return 1, children, sym, production, precedence
    if kind == "ACCEPT_INPUT" and not args:
        return 2, 0, 0, 0, 0
    if kind == "RECOVER" and not args:
        return 3, 0, 0, 0, 0
    raise ValueError(f"unknown parser action {kind} {args}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("parser_c", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--language", choices=PINS, default="javascript")
    args = cli.parse_args()
    if args.parser_c.resolve() == args.output.resolve():
        cli.error("refusing to overwrite input parser.c")
    src = args.parser_c.read_bytes()
    source_pin, table_pin = PINS[args.language]
    if hashlib.sha256(src).hexdigest() != source_pin:
        cli.error("unexpected parser.c SHA-256; use the documented grammar regeneration")
    data = Grammar(src.decode("utf-8")).extract(args.language)
    digest = hashlib.sha256(data).hexdigest()
    if digest != table_pin:
        cli.error(f"generated an unexpected BSTB SHA-256: {digest}")
    payload = base64.b64encode(zlib.compress(data, level=9)).decode("ascii")
    prefix = args.language.upper()
    output = (
        "// Generated by grammars/regenerate.py; do not edit. See grammars/README.md.\n"
        "namespace marrow.grammars\n\n"
        f"const {prefix}_TABLE_BYTES: u64 = {len(data)}\n"
        f'const {prefix}_TABLE_ZLIB_BASE64: str = "{payload}"\n'
    )
    args.output.write_bytes(output.encode("ascii"))
    print(f"{args.output}: {len(data)} decoded bytes, BSTB SHA-256 {digest}")


if __name__ == "__main__":
    main()
