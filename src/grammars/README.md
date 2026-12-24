# Bundled Tree-sitter grammars

Marrow embeds both tables as zlib-compressed BSTB v2 data. The executable never
reads grammar assets from the checkout, cwd or user configuration. Generation
tools are for maintainers only, not dependencies of a build or a run.

## Blood

`blood_language.blood` contains the **Blood** grammar, adapted from Anomaly's
[v0.0.22 grammar.js](https://github.com/anomalyco/blood/blob/v0.0.22/editors/tree-sitter/grammar.js)
with reference to its [scanner.c](https://github.com/anomalyco/blood/blob/v0.0.22/editors/tree-sitter/src/scanner.c),
[queries](https://github.com/anomalyco/blood/tree/v0.0.22/editors/tree-sitter/queries) and
[compiler literal scanner](https://github.com/anomalyco/blood/blob/v0.0.22/compiler/syntax/parse/string/scan.blood).
Anomaly's MIT license is in [`LICENSE.tree-sitter-blood`](LICENSE.tree-sitter-blood).

The pinned first-party `tree_sitter` package dispatches the JavaScript scanner
but not Blood's. [`adapt_blood.py`](adapt_blood.py) removes the external-token
rules and gives call argument lists their own `arguments` node. Marrow's
[`structural_blood_input.blood`](../structural_blood_input.blood) changes only
the parser input: it masks literal text, normalizes arbitrary raw hash counts,
and substitutes reserved one-byte tokens for line-leading `(`/`[` and
non-member dots. Prefix guards for `assert`, `fail`, `try`, `defer`, and
`errdefer` also prevent those words from absorbing literal operands as
postfixes. Masking leaves byte offsets and CR/LF positions intact. Ordinary
`${...}` expressions are parsed by Tree-sitter, not masked. Marrow applies all
ranges to the original unsaved bytes. No JS fallback, native scanner, runtime
fork, dynamic loading, or parser installation is involved.

### Editor scope

- `if`/`af` cover block and `=` function bodies, including qualified methods
  and definitions within service, layer, trait and impl constructs. `af` owns
  contiguous `///` docs immediately above the declaration and attributes in
  the grammar. Bodyless declarations are not editable function objects.
- `ia`/`aa` cover the innermost named argument or parameter list. `ia` excludes
  separators; `aa` takes a safe comma when applicable. It declines ambiguous
  adjacent comments, variadic markers and multiple items with only a newline
  available as separator. A caret inside an interpolation in an opaque block
  string refuses rather than selecting the outer argument. Tuple elements,
  type arguments, closure parameters and loop-state lists are not call objects.
- Operators, Visual mode, surround targets and replay use the same resolver.
  It prefers the enclosing target, with forward lookahead through the next 10
  lines when not enclosed. Recovery, invalid source ranges, and objects over
  the 8 KiB snapshot cap are refused. Above 1 KiB the resolver checks a 15 ms
  budget between phases; the pinned `parse_fresh` itself is not interruptible.
  The editor loads/parses only on an explicit structural object request.
- Line commenting uses `//`, preserving `///` docs and the shebang. Brace
  indentation uses a separate bounded lexical check with the same literal and
  comment boundaries; ordinary Enter never exports the whole buffer. Syntax
  coloring still uses Marrow's existing lexical path. The CST is not a compiler
  validator and does not model every compiler disambiguation or extension.

### Regenerate the Blood table

From the repository root, acquire the pinned input separately:

```sh
work=$(mktemp -d "${TMPDIR:-$HOME/.cache}/marrow-blood-grammar.XXXXXXXX")
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/anomalyco/blood/contents/editors/tree-sitter/grammar.js?ref=v0.0.22' \
  > "$work/upstream.js"
```

Then regenerate offline with Tree-sitter CLI **0.26.9**, Node.js and Python
3.10+ (checked in with Python 3.14.10 and zlib 1.4). `generate` emits parser
source as a table description; the recipe never compiles or loads that C code.
Use ABI 14 explicitly so discovery of `tree-sitter.json` cannot change it.

```sh
python3 src/grammars/adapt_blood.py "$work/upstream.js" "$work/grammar.js"
(cd "$work" && tree-sitter generate --abi 14 grammar.js)
python3 src/grammars/regenerate.py --language blood "$work/src/parser.c" "$work/blood_language.blood"
cmp "$work/blood_language.blood" src/grammars/blood_language.blood
```

- Upstream `grammar.js` SHA-256: `bab0fbf1c46e19cad5e2f18588ee0cd6071f73b98b110fb43ad7cbdcbf41ba1a`.
- Generated `parser.c` SHA-256: `8fec04bad88f8725e84d2ce8edf496cfd9a869546fcdfc40cfbad1eea45a3f68`.
- Inflated BSTB: 1,143,638 bytes, SHA-256 `0e49bb442f362cd82b00f16834bcdfb291135ec7eeac88c7a9b169e882759a1b`.

## JavaScript/JSX

`javascript.blood` is generated data, compiled into Marrow. It contains the base64
of a zlib-compressed BSTB v2 table (318,982 decoded bytes). Marrow validates and
loads it only for `if`/`af` or `ia`/`aa` in a JavaScript/JSX document. The
executable reads no grammar assets from disk, including the project or cwd.

- Table source: [tree-sitter-javascript v0.25.0](https://github.com/tree-sitter/tree-sitter-javascript/tree/44c892e0be055ac465d5eeddae6d3e194424e7de),
  generated `src/parser.c`, ABI 15. The data retains the upstream MIT license in
  [`LICENSE.tree-sitter-javascript`](LICENSE.tree-sitter-javascript).
- Wire format and pure Blood JavaScript scanner: [Anomaly Blood v0.0.22
  `pkg/tree_sitter`](https://github.com/anomalyco/blood/tree/v0.0.22/pkg/tree_sitter),
  MIT ([upstream license](LICENSE.tree-sitter-blood)).
  Marrow uses the pinned package, not the grammar's C scanner. The generator
  verifies that the eight external tokens are in the order that scanner expects.
- SHA-256 of `parser.c`: `67209ca7ef6e1a4f74e29e48b5928455f892fe1821a3960fbcd62f4e972f7384`.
- SHA-256 of the inflated BSTB: `e0640cfff2608513aaca6a5daa5597e8e1462352f859d4117566e9707b9f4936`.

### Regenerate the JavaScript table

From the repository root, supply a local copy of that exact `src/parser.c`.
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
python3 src/grammars/regenerate.py "$TMPDIR/javascript-parser.c" "$TMPDIR/javascript.blood.generated"
cmp "$TMPDIR/javascript.blood.generated" src/grammars/javascript.blood
```

The extractor reads a deliberately small syntax for the pinned C initializers
and lexing switches as data. It does not execute C, use a C parser binary, run a
Tree-sitter generator, or use Cargo. The generated table is specific to
Blood's BSTB v2 runner; do not retarget it by changing the language name.
