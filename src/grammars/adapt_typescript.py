"""Adapt tree-sitter-typescript 0.23.2 to the Blood JavaScript scanner."""

import hashlib
import json
from pathlib import Path
import sys


PINS = {
    "typescript": "99dc4b95424dff47c89acb50d5d3f25b081b07eaff43994b7881dccd4186b214",
    "tsx": "f98a7830b67be266c9e9effb673a5fc154ad6aa26f87f7c6d4a9191e09d8b357",
}


def adapt(src, dest):
    data = src.read_bytes()
    grammar = json.loads(data)
    if hashlib.sha256(data).hexdigest() != PINS[grammar["name"]]:
        raise ValueError("unexpected TypeScript grammar")
    # The last two externals specialize signature endings and recovery.
    # Use ordinary ASI in signatures; recovered trees are rejected by Marrow.
    grammar["externals"] = grammar["externals"][:8]
    dest.write_text(json.dumps(grammar).replace("_function_signature_automatic_semicolon", "_automatic_semicolon"))


if __name__ == "__main__":
    adapt(Path(sys.argv[1]), Path(sys.argv[2]))
