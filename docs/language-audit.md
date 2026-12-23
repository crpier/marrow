# Language workflow audit · [#16](https://github.com/crpier/den/issues/16)

Historical snapshot after #15, before the approved eleven-item follow-up. The table and reproduction notes describe the starting point, **not current limitations**. See the [language rollout](design.md#language-support-rollout) for decisions and the [README](../README.md) for current behavior.

## Baseline at the audit

“Server” means Den has the request path; the selected server must supply a usable response. JS/TS includes JSX and TSX. Python includes `.pyi`. Angular means external templates, not a separate TypeScript implementation. A dash means no corresponding workflow in this scope.

| Workflow | Rust | Python | JS/TS | Angular HTML | Markdown |
|---|---|---|---|---|---|
| Bundled syntax | Yes | Yes | Yes | `.component.html` | Yes |
| Extra indent after opener (`o`, Enter) | `{` | Suite `:` | Copies indent only | Copies indent only | Copies indent only |
| `if/af` function · `ia/aa` parameter or argument | Both | Function only; also class and docstring | Neither | — | — |
| `[m` / `]m`, `[M` / `]M` function boundaries | Yes | No | No | — | Native heading motions instead |
| `Sp/SP`, `Sf/SF` swaps | Yes | Yes | Yes | — | — |
| Explicit `gq` on live text | rustfmt | Ruff safe fixes, import sort, format | Prettier | Prettier for `.component.html` | Not yet |
| Warm server, unsaved sync, `gd`, `K`, completion | rust-analyzer | ty | typescript-language-server | ngserver under `angular.json` | No server; local words and link inspection |
| `grr`, `gri`, `grs` | Server | Server | Server | Capability-dependent, not promised | Native heading outline |
| Breadcrumbs · semantic colors | Server | Server | Server | Capability-dependent | Native headings · bundled styling |
| Diagnostics, `]d` / `[d`, `g;` | Server | Server + separate Ruff lint | Version limitation below | Same limitation | No LSP diagnostics |
| Normal `Ctrl-n` / `Ctrl-p` and idle highlights | Yes | No | No | — | — |
| Import on completion | Validated Rust subset | Candidate dropped in probe | Name without import in probe | Not verified | — |
| `grn` rename · `gra` safe quick fixes | Both | Neither | Neither | Neither | — |

## Priorities and evidence

1. **Completion that needs an import — reproduced, Rust-shaped assumption.** In two disposable projects a sibling `lib` module exported `uniquely_named_helper`. In an otherwise unrelated file, typing `uniquely_nam` and pressing Tab produced different failures. Python's `ty` returned the complete `from lib import …` edit and a ` (import lib)` label; Den filtered it out and Tab indented. TypeScript returned a name edit, `./lib` detail and a cache ID. Den inserted the name alone, leaving it undefined. The [decoder](../src/lsp/completion.rs) recognizes `(use …)` for import edits and deferred resolution. **First ticket:** do not accept an unresolved external name as an ordinary completion. Test the actual server shapes, including stale resolution and overlapping edits. Keep any accepted name and import in one undo step. Do not execute arbitrary server commands.
2. **Reopen identity — accidental Rust restriction, risk not a confirmed stale display.** A temporary workspace probe opened `old`, closed the buffer, replaced disk text with `new`, then reopened the path. Disk text was correct in every case. Revision went `0 → 1` for Rust but `0 → 0` for `.py`, `.pyi`, `.js`, `.jsx`, `.ts`, `.tsx` and `.html`. Only Rust records `closed_revisions` in [panes](../src/workspace/panes.rs); the [sync loop](../src/lsp/mod.rs) skips equal revisions. If a server misses the intermediate close it can keep the old snapshot. Extend the [Rust reopen test](../tests/panes.rs) to verify actual protocol delivery with and without an intervening close. Preserve the clean-open diagnostic rule below; simply incrementing all revisions could suppress valid first diagnostics.
3. **Live diagnostics — server limitation plus intentional safety check.** In the same kind of live edit, ty published versions 1 and 5; typescript-language-server omitted versions both times. Den [accepts unversioned results only for an unmodified initial snapshot](../src/lsp/diagnostics.rs). Fresh TS findings after typing can therefore be missing even though the server sent them. Angular has the same documented constraint. Test a way to associate results with a verified snapshot before promising live parity. Do not drop the stale-result check. Ruff's independent Python-only lint pass is intentional, not a missing Rust port.
4. **Structural editing — deferred, no server needed.** Add JS/TS block indentation, then Python and JS/TS function/method motions and parameter objects; JS/TS also lacks function objects. Cover nested scopes, JSX, decorators, counts, operators and malformed live text. [Swaps](../src/editing/objects/swaps.rs) already work in these languages but do not implement [selection](../src/editing/objects.rs), [motion](../src/workspace/modal_target/operations.rs) or [indentation](../src/workspace/auto_indent.rs). Class boundaries and class swaps are separate targets, not existing Rust behavior.
5. **Same-symbol navigation — deferred with a necessary guard.** Both real servers returned references. Den's [jump and idle paths](../src/workspace/lookups.rs) require Rust and [validate exact identifiers](../src/lsp/occurrences.rs) with the Rust grammar. Start with Python, then JS/TS shorthand and alias cases. Keep declaration inclusion, current-buffer filtering, wrap, cancellation and one shared set of highlighted stops. Never substitute text matches.
6. **Safe fixes and rename — deferred, not a missing server switch.** Both servers advertised rename and code actions; that does not prove individual edits fit Den. [Request collection](../src/workspace/refactor.rs) and [edit validation](../src/lsp/refactor.rs) assume Rust files under a Cargo root. Start with direct, single-file quick fixes before multi-file rename. Preserve project boundaries, unsaved companion buffers, stale and disk checks, preview, undo, and no implicit saves. Do not infer Ruff actions from ty diagnostics.

## Shared features and intentionally different behavior

- Both real servers returned document symbols, references, completions and full semantic tokens on the test files. [Hierarchical symbols](../src/lsp/symbols.rs) enable breadcrumbs; flat lists do not establish nesting. [Token support](../src/lsp/semantic.rs) requires a full provider and a supported legend. No separate JS/TS semantic engine is missing.
- [Callable snippets](../src/lsp/call.rs) are not restricted to Rust, but only a bounded placeholder subset works. Both servers returned a plain name for a local `double` function. Signature display looks for `fn(`; these responses did not supply a call template. Separate signature-help requests and inlay hints are missing across languages, not Rust-only gaps.
- Keep Cargo edition lookup, rust-analyzer readiness retry, Python suite rules, JS/TS Deno exclusion and [Angular's different naming and workspace checks](../src/angular.rs) specific to their tools. Markdown formatting and general language tooling are recorded separately; [native breadcrumbs](design.md#symbol-breadcrumbs) need no server. Highlighting-only languages are not new tooling commitments.
- **Help drift:** [Keymaps](../src/workspace/keybindings.rs) calls Rust `grs` workspace symbols, but it requests document symbols. Normal-mode occurrence keys appear outside Rust despite the guard. [Lookup refusals](../src/workspace/lookups.rs) mention only Rust/Python. `den --help` omits Prettier from `gq` and does not qualify `gra` as Rust-only. These are discoverability fixes, not new capabilities.

## Checks and limits

478 targeted Rust tests passed (library, panes, foundation edges, structural editing), plus the [scripted LSP PTY suite](../scripts/lsp-pty.py). The latter covers roots, exclusions, warm reuse, unsaved sync, stale replies and formatting, not real provider parity. Additional Linux PTY probes used the built Den binary, temporary files and isolated editor state, observing protocol messages with ty 1.0.0 and typescript-language-server 6.0.0 (system `tsc` 6.0.3). The live probes used `.py` and `.ts`, not every extension. No new live Angular or rust-analyzer run. In this shell `ty` and `ruff` were absent from `PATH`; cached offline tools were available, and the probe explicitly supplied ty. Den does not install them. Check `:health` in the actual launch environment before treating missing tooling as an editor bug.
