# Bundled Tree-sitter grammars

Marrow embeds the grammar tables as zlib-compressed BSTB v2 data. The executable never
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
  the 512 KiB snapshot cap are refused. Above 1 KiB the resolver checks a 15 ms
  budget between phases, rising to 45 ms above 8 KiB. The [runtime](../../pkg/tree_sitter/README.md)
  also checks inside parsing loops. Above 8 KiB, [admission](../structural.blood)
  limits estimated nesting to 128 and work to the greater of 8,192 units
  and one third of the byte count. Each 16-byte
  chunk of an ASCII word costs one unit, as does each other byte except space,
  tab and CR. Delimiters in comments and strings count too.
  The editor loads this grammar only for explicit objects, function motions and swaps.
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
loads it for `if`/`af`, `ia`/`aa`, function motions, swaps and [occurrence validation](../structural_occurrences.blood)
in JavaScript/JSX documents within the limits above. For occurrences, the language server
supplies the references; a worker checks their syntax roles, including after
an idle pause. The executable reads no grammar assets from disk.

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

## Rust

[`rust.blood`](rust.blood) is the Rust grammar from [tree-sitter-rust 0.24.2,
commit `e2bee85`](https://github.com/tree-sitter/tree-sitter-rust/tree/e2bee853694a1d3e0f6ef308fe3674542fec95d7),
adapted for the first-party Blood runner. The upstream MIT license is in
[`LICENSE.tree-sitter-rust`](LICENSE.tree-sitter-rust). The local crate is only a
source of grammar and license data. Marrow never builds Rust or loads the native
scanner, and the executable needs no grammar files at runtime.

[`adapt_rust.py`](adapt_rust.py) replaces the external lexical productions.
[`structural_rust_input.blood`](../structural_rust_input.blood) normalizes only the
parser input: raw string delimiters (including byte/C prefixes and up to 255
hashes), opaque raw string and nested block comment bodies, wide Rust whitespace
outside literals/comments, and a conventional `#!/` shebang at byte zero. Byte
counts and CR/LF positions stay intact; ranges are checked against the original
UTF-8 buffer. The adapter checks string/character escapes and distinguishes
lifetimes from character literals; the CST parses the Rust structure. Doc block
comments remain opaque comments. Scanner-dependent syntax without a safe
translation is refused, including trailing-dot decimals, unmatched delimiters,
unsupported shebangs and inputs with bare CR or the reserved sentinel. The CST
checks syntax roles, not Rust compiler semantics or macro expansion.

For `.rs` buffers within the limits above, [function objects, motions and swaps](../structural_rust_functions.blood)
and [parameter and argument operations](../structural_arguments.blood) parse the
current text on demand. Function ranges include attached outer docs and
attributes for `af`; `if` trims ASCII whitespace inside the braces. Argument
selection uses the innermost real list. A macro token tree is not itself a
list, though the macro invocation can be an argument of an enclosing call.

The occurrence worker uses the same table on synchronized text. It vetoes
shorthands, macro token trees (including attribute arguments), lifetimes/labels
and incomplete/recovered syntax. It never infers a reference. Syntax coloring
does not use this table.

### Regenerate the Rust table (offline)

From the repository root with a local copy of the exact 0.24.2 crate (the example
uses an existing cache, not `cargo`), Node.js, Python 3.10+ and Tree-sitter CLI
**0.26.9**. The C output is only a table description; do not compile it.

```sh
upstream="$HOME/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/tree-sitter-rust-0.24.2"
work=$(mktemp -d "${TMPDIR:-$HOME/.cache}/marrow-rust-grammar.XXXXXXXX")
python3 src/grammars/adapt_rust.py "$upstream/grammar.js" "$work/grammar.js"
(cd "$work" && tree-sitter generate --abi 14 grammar.js)
python3 src/grammars/regenerate.py --language rust "$work/src/parser.c" "$work/rust.blood"
cmp "$work/rust.blood" src/grammars/rust.blood
cmp "$upstream/LICENSE" src/grammars/LICENSE.tree-sitter-rust
```

- Upstream `grammar.js` SHA-256: `e2b851418e14e3bacec9ef5993e0f8f05196a76641a5e1d488ab86d6973b3dc4`.
- Upstream `src/scanner.c` (reference only) SHA-256: `9609a2f92dbb7c32bc056fd8fb94e5478428f04496696aa08b048a9b66caf283`.
- Upstream `LICENSE` SHA-256: `31d5b6f4243d5c7c6e1c4ebbbb9f6407bd1457a08bcc4f706521710341acba36`.
- Adapted `grammar.js` SHA-256: `d0a5cf1f9e1128ee933c2f64c191ad2f69c3a0663bcf7f5896068ed78d197d28`.
- Generated `parser.c` SHA-256: `39f62add1722aae0d938dd832d122238755caca6161c662a3e1bfa3308131e5f`.
- Inflated BSTB: 606,625 bytes, SHA-256 `7d553d7d65d65477166bf007f59d526c1978d0dc566db0084aa3765e27847328`.
- Checked in with Python 3.14.10 and zlib 1.4; hashes pin the inflated output.

## TypeScript and TSX

The [TypeScript adapter](adapt_typescript.py) consumes the two distinct grammar
descriptions from [tree-sitter-typescript 0.23.2](https://github.com/tree-sitter/tree-sitter-typescript/tree/v0.23.2)
([MIT license](LICENSE.tree-sitter-typescript)). It uses ordinary automatic semicolon
insertion for signature endings and drops the recovery-only external token.
Blood dispatches the scanner by the BSTB name `javascript`; the extractor checks
all eight scanner token positions. The parser tables remain dialect-specific.
Signature overloads and semicolon inference can differ from the native scanner.

## Python

The [Python adapter](adapt_python.py) uses [tree-sitter-python 0.25.0](https://github.com/tree-sitter/tree-sitter-python/tree/v0.25.0)
([MIT license](LICENSE.tree-sitter-python)). The [Blood scanner](../structural_python_input.blood)
inserts logical newline, indent and dedent markers before trailing trivia.
Ranges map back to the original bytes before any motion, edit or highlight.
It masks strings, including f-string fields, and declines ambiguous prefixes,
complex interpolation, mixed indentation, nesting deeper than 64 levels and
reserved control bytes. Docstrings use the original delimiters and the parsed
statement position. Neither adapter performs semantic validation.

### Regenerate the Python and TypeScript tables

Use Tree-sitter 0.26.9, Python 3.10+ and a clean temporary directory. Set
`py` and `ts` to the unpacked crate roots for the versions above. Input
and output hashes are pinned in the adapters and [extractor](regenerate.py).

```sh
work=$(mktemp -d)
for lang in python typescript tsx; do
  dir="$work/$lang"
  mkdir "$dir"
  if [ "$lang" = python ]; then
    python3 src/grammars/adapt_python.py "$py/src/grammar.json" "$dir/grammar.json"
    cp "$py/tree-sitter.json" "$dir/"
    abi=15
  else
    python3 src/grammars/adapt_typescript.py "$ts/$lang/src/grammar.json" "$dir/grammar.json"
    abi=14
  fi
  (cd "$dir" && tree-sitter generate --abi "$abi" grammar.json)
  python3 src/grammars/regenerate.py --language "$lang" "$dir/src/parser.c" "$dir/$lang.blood"
  cmp "$dir/$lang.blood" "src/grammars/$lang.blood"
done
```
