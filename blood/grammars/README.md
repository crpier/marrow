# Bundled JavaScript/JSX grammar

`javascript.blood` is generated data, compiled into Den. It contains the base64
of a zlib-compressed BSTB v2 table (318,982 decoded bytes). Den validates and
loads it only for `if`/`af` or `ia`/`aa` in a JavaScript/JSX document. The
executable reads no grammar assets from disk, including the project or cwd.

- Table source: [tree-sitter-javascript v0.25.0](https://github.com/tree-sitter/tree-sitter-javascript/tree/44c892e0be055ac465d5eeddae6d3e194424e7de),
  generated `src/parser.c`, ABI 15. The data retains the upstream MIT license in
  [`LICENSE.tree-sitter-javascript`](LICENSE.tree-sitter-javascript).
- Wire format and pure Blood JavaScript scanner: [Anomaly Blood v0.0.20
  `pkg/tree_sitter`](https://github.com/anomalyco/blood/tree/v0.0.20/pkg/tree_sitter),
  MIT ([upstream license](https://github.com/anomalyco/blood/blob/v0.0.20/LICENSE)).
  Den uses the pinned package, not the grammar's C scanner. The generator
  verifies that the eight external tokens are in the order that scanner expects.
- SHA-256 of `parser.c`: `67209ca7ef6e1a4f74e29e48b5928455f892fe1821a3960fbcd62f4e972f7384`.
- SHA-256 of the inflated BSTB: `e0640cfff2608513aaca6a5daa5597e8e1462352f859d4117566e9707b9f4936`.

## Regenerate

From the `blood/` directory, supply a local copy of that exact `src/parser.c`.
If needed, obtain it beforehand with a read-only GitHub request:

```sh
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/tree-sitter/tree-sitter-javascript/contents/src/parser.c?ref=44c892e0be055ac465d5eeddae6d3e194424e7de' \
  > "$TMPDIR/javascript-parser.c"
```

Regeneration is offline; Python 3.10+ and its standard library suffice. The
checked-in generation used Python 3.14.10 with zlib 1.4. The hashes pin the
input and inflated output regardless of the compressor build.

```sh
python3 grammars/regenerate.py "$TMPDIR/javascript-parser.c" "$TMPDIR/javascript.blood.generated"
cmp "$TMPDIR/javascript.blood.generated" grammars/javascript.blood
```

The extractor reads a deliberately small syntax for the pinned C initializers
and lexing switches as data. It does not execute C, use a C parser binary, run a
Tree-sitter generator, or use Cargo. The generated table is specific to
Blood's BSTB v2 runner; do not retarget it by changing the language name.
