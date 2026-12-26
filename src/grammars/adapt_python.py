"""Adapt tree-sitter-python 0.25.0 to Marrow's logical-line scanner."""

import hashlib
import json
from pathlib import Path
import sys


def adapt(src, dest):
    data = src.read_bytes()
    if hashlib.sha256(data).hexdigest() != "2adc15e78f4dae293e85de1517c45bcee2f8b075fa30a083c658925b944afec4":
        raise ValueError("unexpected Python grammar")
    grammar = json.loads(data)
    grammar["externals"] = []
    rules = grammar["rules"]
    for i, name in enumerate(("_newline", "_indent", "_dedent"), 1):
        rules[name] = {"type": "STRING", "value": chr(i)}
    # Opaque literals retain their complete byte extent. No f-string
    # expression can become a structural target via this grammar.
    rules["string"] = {"type": "PATTERN", "value": r"\x04\x05*\x06"}
    rules["_suite"]["members"].pop()
    rules["block"]["members"][0]["type"] = "REPEAT1"
    rules["_match_block"] = rules["_match_block"]["members"][0]
    rules["_match_block"]["members"][1]["type"] = "REPEAT1"
    for name in ("string_content", "interpolation", "format_specifier", "format_expression"):
        rules.pop(name, None)
    dest.write_text(json.dumps(grammar))


if __name__ == "__main__":
    adapt(Path(sys.argv[1]), Path(sys.argv[2]))
