# Marrow

Marrow is a keyboard-driven modal editor for code, documents, and embedded shells. It’s written in [Blood](https://github.com/anomalyco/blood). The terminal editor and headless replay share the same editing core. Marrow builds and runs without Rust, Zig or libghostty.

[Build and run](#run) · [Commands](#using-marrow) · [Language tooling](#language-tooling) · [Verification](#verification) · [Benchmarks](#compare-release-performance)

The [design guide](docs/design.md) and [glossary](GLOSSARY.md) describe the project. See [contributor instructions](AGENTS.md) before making changes.

Performance is a migration requirement. Compare release builds using the same interactive workloads and verified output. Measure startup, typical and tail input latency, edit throughput, CPU time and peak resident memory separately. Report trade-offs rather than hiding a slow workload in an overall score.

## Workflow status

The [workflow specification](docs/workflows.md) records the intended behavior, including features still to be ported. “Verified” below means that the Linux terminal editor completed the stated scenario, not that every related command has shipped.

| Workflow | Evidence and remaining work |
| --- | --- |
| Edit a document, save, reopen and undo | Verified [editing](scripts/interactive-pty.py), [persistent undo](scripts/history-pty.py) and [interior edits](scripts/range-edit-pty.py) with indexed text. The [latest Linux measurements](docs/testing.md#blood-migration-performance-baseline) show faster editing but slower small disk-backed saves. Large-file startup is not consistently faster. |
| Navigate, split a buffer, search, replace and switch tabs | Verified [navigation](scripts/navigation-pty.py), [windows](scripts/windows-pty.py) and [search](scripts/search-pty.py). Verified [modal prompts](scripts/prompt-pty.py), including local undo, shared registers, guarded submission, history and cancellation while a search is pending. Visual `//` is still missing. |
| Browse a project, open a file and return to the tree | Verified [Explorer](scripts/explorer-pty.py) placement, tab-local expansion, Git visibility, focused-file reveal, dirty buffer reuse and cancellation. |
| Review Explorer filesystem changes | Verified [plan editing and confirmation](scripts/explorer-pty.py), exclusive creation, simulated Linux Trash and partial failures. Verified atomic no-replace renames on Linux, including multi-row edits and late destination collisions. |
| Find files and project matches, then open a result | Verified [picker](scripts/picker-pty.py) filtering, marked opens, splits and project grep. Opening non-UTF-8 paths remains outstanding. |
| Pin results, review a list and visit a source line | Verified [Quickfix](scripts/quickfix-pty.py) pinning, history, tab isolation, read-only navigation, filtered removal, relocation checks and failed batch visits. The [language-server PTY](scripts/lsp-pty.py) covers pins from hidden dirty buffers and references. |
| Run a shell, inspect output and return to the document | Verified [terminal](scripts/shell-pty.py) input, paste confirmation, resize and shutdown. |
| Copy, cut, recover and paste document text | [Clipboard checks](scripts/clipboard-pty.py) use a simulated clipboard and inspect terminal bytes. They do not establish that a real terminal accepted a write. Picker clipboard handling, path copy and yank highlighting remain incomplete. |
| Change a function or argument in unsaved Blood or JavaScript | [Structural checks](scripts/structural-pty.py) cover Blood, JS and JSX edits, repeat, Visual selection, undo and refusal. The current limit is 8 KiB per document. TypeScript, TSX, Rust and Python need their own scanners. |
| Recover when a Change or Insert cannot start | Verified [refused edits](scripts/refused-change-pty.py): queued text, paste, Ctrl-S and `:q!` cannot modify or save the document or quit. Escape or Ctrl-C ends the refusal. Ctrl-S still saves during ordinary Insert. |
| Navigate from an unsaved document and return | Verified [language navigation](scripts/lsp-pty.py) with isolated fake servers, including multiple definitions, picker splits, stale replies and shutdown. The same suite covers symbol help, diagnostic navigation and clearing stale results. |
| Complete a word, call or import in Insert | Verified [completion](scripts/completion-pty.py) using nearby words and a fake language server, including Unicode, undo and stale replies. |
| Complete or insert a local path | Verified [path completion and picker insertion](scripts/path-pty.py) in documents, command prompts and Pi drafts, including stale recipient refusal. |
| Review and apply a rename or quick fix | Verified [refactoring](scripts/refactor-pty.py) with fake servers, including stale targets, earlier unsaved edits, group undo after save and a partial save failure. The [real TypeScript smoke](scripts/rename-typescript-pty.py) covers both files open and a first rename with only the declaration file open. |
| Review Git hunks, reset or stage a change | Verified [in-editor hunks](scripts/git-pty.py) in a temporary Git repository, including saved and unsaved edits, index conflicts and stale replies. |
| Edit a working file in a Git comparison | Verified [comparison tabs and Changes](scripts/git-diff-pty.py), including shared edits, undo, resizing, cancellation and unsafe paths. |
| Review staged changes before committing | Verified [read-only staged comparisons](scripts/git-staged-pty.py), including the first commit, deleted paths, stale scans and returning to unsaved work. |
| Edit prose in narrow windows | Verified [soft wrap](scripts/wrap-pty.py), including display-row movement, independent splits, resizing and exact saved CRLF bytes. |
| Read Markdown alongside unsaved edits | Verified [local reader](scripts/markdown-pty.py), including styles, independent split positions, outline search and resume, heading breadcrumbs, link inspection and stale preview recovery. |
| Follow local files and Markdown links | Verified [local navigation](scripts/follow-pty.py) on Linux, including clamped display columns, unsaved destinations, cancellation and Ctrl-O return. Opening an unloaded target requires Linux procfs. |
| Read web documents and follow URL links | Verified [web snapshots](scripts/web-pty.py) offline with a fake curl, including refetch, cancellation, child cleanup and read-only input. |
| Browse registers and stash a Pi draft | Verified [register puts and stash](src/editor_register_picker_tests.blood) and [cross-session retrieval](scripts/pi-pty.py), including editable quotes and refusal when all named registers are full. |
| Attach to Pi Roam and send a text draft | Verified [Pi tab](scripts/pi-pty.py) offline with a fake bridge, including receipts, session and agent pickers, queue browsing, expandable quotes, recovery of uncertain sends, draft handoff and detach. Real Roam interoperability is unverified. |
| Review a Roam ticket from Quickfix | Verified [review inbox and guard cases](scripts/pi-pty.py) against a fake bridge, including exact quote visits, stale pins, discussion, follow-up drafts and action receipts. |

**Remaining work:** the [performance target](docs/testing.md#blood-migration-performance-baseline) is not met on every workload. Smaller disk-backed saves remain slower; the undo directory flush stays in place. GitHub, full session restoration and parts of language tooling remain incomplete. macOS is a target, not a verified platform.

## Run

Install Git, Clang 16 or newer, and [Blood 0.0.22](https://github.com/anomalyco/blood/releases/tag/v0.0.22), as pinned in the [manifest](package.blood). Run these commands from the repository root. `pkg fetch` downloads the first-party packages pinned in [package.lock](package.lock) and records their provenance without changing the lockfile. With a complete package cache, the commands work offline.

**Use trusted workspaces or set `MARROW_LSP=off` before launch.** After the first draw, focusing a supported file can start an installed language server. Rust tooling can run workspace build scripts. Marrow does not install servers.

```sh
BLOOD="$HOME/.blood/bin/blood"  # or use blood from PATH
"$BLOOD" pkg fetch
"$BLOOD" check
mkdir -p .blood
"$BLOOD" build --release --frozen -o .blood/marrow

# Interactive: omit the path to start in scratch.
./.blood/marrow notes.txt

# Headless: delete two words, undo, then redo. Prints 'three'.
printf 'one two three' | ./.blood/marrow --replay '2dwu<C-r>'
```

### Moving from Den

The executable is now `marrow`. Update shell aliases and use `MARROW_LSP=off` instead of `DEN_LSP=off` to disable language servers. If you use `DEN_ANGULAR_PROBE`, rename it to `MARROW_ANGULAR_PROBE`. For Roam, set `MARROW_ROAM_BRIDGE` to the trusted bridge’s absolute path.

Marrow uses `marrow/` instead of `den/` under the XDG config and state directories (by default `~/.config` and `~/.local/state` on Linux). It leaves the old directories untouched. To keep your settings and Blood history, close both editors, back up your data, and move the configuration and the `undo-blood-v1`, `navigation-blood-v1` and `prompt-blood-v1` directories to their corresponding new locations. Preserve private permissions and don’t overwrite existing files. Sign in to Roam again rather than copying device credentials.

## Verification

Before verifying, fetch the locked Blood packages as above. Run `./scripts/verify.sh` with Git, ripgrep, Node, Python 3.10+ and uv on PATH. It checks the package, lint, Blood tests, isolated interactive PTYs and benchmark correctness. Only Marrow’s `unwired_export` warnings are advisory. Set `BLOOD` to an absolute compiler path to override the default lookup. If `/tmp` has limited space, set `TMPDIR` to an existing directory on disk outside the checkout.

The default suite needs no Rust binary, installed language servers or Roam credentials. The [testing guide](docs/testing.md) covers optional real-server checks and comparison against the archived editor.

## Using Marrow

In Normal mode, `:w` or Ctrl-S saves, `:q` quits if clean, `:wq` saves and quits, and `:q!` discards unsaved edits. `:w PATH` names a scratch buffer or exports a copy of a named buffer without changing its backing path. The destination must be unused. If the backing file changed on disk, saving is refused. The save path checks again before atomic replacement, but that last check and replacement are not a single operation. Back up important files while testing.

Use `:e PATH` to open another file, `:enew` for scratch, `:bn` / `:bp` to cycle, and Ctrl-^ to return to the alternate buffer. `:e` reloads the current file if clean; `:e!` discards its changes. `:bd` closes the current buffer, `:wa` writes dirty named buffers, and `:qa` checks all buffers before quitting.

Ordinary opens restore the last saved caret position. `--last-file` resumes the most recent available document or falls back to scratch. `--theme PATH` overrides the optional `theme.json` in Marrow’s config directory; invalid themes are reported before Marrow takes over the terminal. Use `--` before a filename beginning with `-`.

Use `mt` to set the project mark `t` and `` `t `` to return to it. `Ctrl-O` and `Ctrl-I` travel backward and forward through the window’s jumps; forward travel requires a terminal that distinguishes `Ctrl-I` from Tab. `:jumps` shows the list, and `:nearback` retraces recent motions. The Blood build stores navigation state privately under `marrow/navigation-blood-v1`.

Use `:split` or `:vsplit` to view a buffer in two windows, or pass a path to open a different file in the new window. Move between windows with Ctrl-W followed by `h`, `j`, `k` or `l`. Windows sharing a buffer have independent carets and viewports but share text and undo. `:close` closes a window and `:only` keeps just the active one. Use `:tabnew [PATH]`, `gt`, `gT` and `:tabclose` for tabs.

Markdown source and Git commit messages wrap by default. In a document window, `yow` toggles soft wrap, `[ow` disables it and `]ow` enables it. A split inherits an explicit setting, then each window wraps independently. Wrapping changes the display, not the saved bytes.

With wrap on, standalone `j` / `k` in Normal and Visual modes follow screen rows, as do paging and `H` / `M` / `L`. Arrow keys and operators such as `dj` still use logical lines. Comparisons stay unwrapped. Wrapped windows omit indentation guides; resizing or jumping into a long line can require scanning it again.

In local Markdown, press `gm` or run `:render` to switch between source and a styled, read-only reader. Both views keep their positions. Search, select and yank rendered text without changing the source. For a live preview, run `:vsplit`, press `gm`, then Ctrl-H to edit on the left. The reader refreshes after 120 ms of idle time. If the source exceeds 512 KiB or the rendered text exceeds 2 MiB, the last successful preview stays visible and is marked out of date.

Use `]]` / `[[` in either view to jump between headings, or specify an exact level, such as `2]3` for the second H3 ahead. Ctrl-O returns. Press `sh` to search the outline by title or level, preview the selected heading and press Enter to jump. Use `sr` in the same window to resume. After an edit, Marrow only restores a heading if its level and title still identify it uniquely.

When space permits, the status line shows enclosing headings such as `# Guide > # Install`. Source breadcrumbs follow unsaved edits; reader breadcrumbs follow the displayed snapshot. In the reader, `K` shows the link destination and a second `K` focuses it. Press `gf` to follow an anchor or local link relative to the document. Linked Markdown opens in the reader, including unsaved edits if already loaded. Inline media, wrapping individual table cells and Git signs in the reader are not connected yet.

In source, `gf` follows a local filename beside the document, falling back to the launch directory only if the first path is missing. Use `gF` for positions such as `file:42`, `file @ 42`, `file:42:7` or `file#L42`. Lines and display columns start at one. Ctrl-O returns to the previous position. Escape or Ctrl-C cancels a pending open. Neither command creates a missing file.

Opening an unloaded file this way requires Linux procfs and is limited to 32 MiB. References must fit on a line of at most 16 KiB, paths are limited to 4 KiB, and explicit columns require a destination line no longer than 512 KiB. Cancellation prevents a late result from opening a buffer but cannot interrupt a filesystem call already in progress.

Run `marrow URL` or `:e URL` to open a read-only HTTP(S) snapshot. Reopening the URL reuses the loaded buffer. Use `:e` with no argument to refetch it. Escape or Ctrl-C cancels; a failed or canceled refetch leaves the previous view intact. The status shows the fetch time in UTC and omits the query and fragment. Open the URL before splitting; split and tab path arguments do not fetch URLs.

`gf` and `gF` also follow URLs. `gF` honors line anchors such as `#L42`. GitHub blob links open as raw text. Relative links in web Markdown resolve on the web, never as local filenames. Fetches require `curl` on PATH and accept up to 2 MiB of UTF-8 text within eight seconds. Rendering Markdown still has a 512 KiB source limit.

In a Blood, JS or JSX file, use `if` / `af` for the inside or entirety of a function and `ia` / `aa` for an argument, with an operator or in Visual mode. For example, `cia` changes the current argument. Marrow parses the unsaved text on demand with its [embedded Tree-sitter grammars](src/grammars/README.md). It refuses malformed or oversized input rather than guessing a range. Blood syntax coloring remains lexical; structural edits use the parse tree.

In an editable buffer, use `s"`, `:registers` or `:reg` to search populated workspace registers. Search covers the first 512 Unicode scalars or 24 lines of each value, whichever comes first. Enter puts the selection like `p` without consuming it. Ctrl-D clears only the selected register. Listing registers never reads the system clipboard.

Ordinary yanks and deletes stay local. Use Space then `y` with a target, Visual Space then `y`, or the `"+` register with `y`, `d` or `c` to send text via OSC 5522. A write is unconfirmed: use `:retrycut` to resend a cut or `:putcut` to recover it locally. `:copy` sends the unnamed register. If a copy exceeds the 64 KiB terminal limit, `:copyfile PATH` exports the retained text (up to 16 MiB) privately without overwriting an existing file. `:paste` explicitly requests text from an OS helper; input or a focus change cancels insertion of a late result.

The `:`, `/` and `?` prompts start in Insert. Escape leaves Insert or Visual first, then dismisses from Normal. Ctrl-C dismisses immediately. A prompt has its own undo and dot-repeat but shares the document’s registers and completed macros. Up and Down preview suggestions; Escape restores the prior draft, Tab accepts the preview without submitting, and Enter submits the visible input. Command recall saves only selected built-in names without operands in `marrow/prompt-blood-v1/commands`. `@:` repeats the last eligible command from this session, never one loaded from disk. Local path arguments offer suggestions relative to the launch directory. Tab accepts a path without executing the command.

For file-local search, use `/` or `?`, then Enter to accept or Ctrl-C to cancel. Ctrl-T cycles Exact, Fuzzy and Regex. `n` / `N` repeat the search; `*` / `#` search the word under the caret. `:s/old/new/` substitutes on the current line. `:%s/old/new/gc` reviews matches across the buffer and applies accepted edits together. Blood’s regex and fuzzy engines differ from PCRE2 and Nucleo. A worker previews Fuzzy, Regex and Exact searches over 64 KiB; smaller Exact previews run after a batch of input. Canceling a preview restores the original caret and viewport. A document revision change cancels the draft. Direct word searches and uncached repeats can still block input.

Use Space e (`:exploreleft`) to open or focus Explorer on the left edge of the tab. Space E (`:explore`) opens it in the current window. In Git Changes, Space e focuses Changes and Space E opens Explorer alongside it. Enter expands or collapses a directory, or opens a file. From the left split, files open to the right. Ctrl-O returns to the tree. A visible Explorer reveals the focused file without moving the tree’s own caret. Use `gf` in Explorer to move that caret to the highlight.

Each tab keeps its own tree. Use `[b`, `]b`, Ctrl-6 or Open Buffers to switch back to it. Search, Visual selection and yank operate on filenames without the icons or Git marks. Git status and ignored paths reflect the last scan; `:e` refreshes them. Explorer skips symlinks. Opening an unloaded file requires Linux procfs and is limited to 32 MiB.

Use `o` for a new empty file or `O` for a directory, then type a name and press Escape. Marrow adds the entry inside a selected directory, beside a file, or at the root of an empty tree. Apply a new directory before adding children. Edit filenames with `cw` or Visual Block deletion, and use `dd` to queue a regular file for Trash. Hiding the tree does not discard the plan. Use `u` to undo changes, or `:e!` to discard them after a successful refresh.

In Explorer, `:w` reviews up to 128 operations. Scroll with `j` / `k`, use `g` to visit the first displayed operation, or Escape to cancel. Press Enter separately after the review is visible to apply. On Linux, each same-directory file rename uses libc `renameat2` with `RENAME_NOREPLACE`. If the operation is unsupported, Marrow refuses rather than falling back to an overwriting rename. The destination is protected atomically, but another process can still change the source name between the last check and the rename. Marrow refuses changed sources, occupied destinations and affected buffers with unsaved edits. A batch is not atomic; on partial failure, Marrow reports completed operations and keeps the remaining plan.

Linux Trash requires `gio` on PATH. Marrow never falls back to permanent deletion. Another process can still change a path between Marrow’s final check and GIO’s lookup. The offline tests use a fake `gio`, not the desktop Trash.

Open Git files with `sf` / `:files`, files outside Git with `sF`, changed files with `sgc`, and open buffers with `s` then Space / `:buffers`. `sr` resumes the last picker. Use Tab to mark results, Enter to open and Ctrl-S or Ctrl-V for a split. In Open Buffers, Ctrl-O focuses an existing window. Ctrl-T cycles independent Fuzzy, Regex and Exact filters. Escape leaves Insert first, then dismisses from Normal; Ctrl-C dismisses immediately.

Project grep uses ripgrep. `s/` submits a literal, `s?` submits a whole word and `sw` searches the word under the caret. `sl` and `sW` update regex results as you type. `:project PATH` pins the search root; `:project!` follows the focused document again. Discovery runs off the input thread. Previews and opening results can still block briefly. Non-UTF-8 paths can be listed and previewed but not opened yet.

Press Ctrl-Q in a file, recent-file, buffer or project grep picker to pin marked locations (including hidden marks), or all filtered results if none are marked. The tab’s read-only Quickfix split opens without jumping. Lists hold up to 4,096 local locations. If there isn’t room, resize and press Normal Ctrl-Q to show the retained list. Use `:qolder`, `:qnewer` or `:qswap` to revisit lists. Each tab keeps up to eight earlier lists, limited to 8,192 previous entries and 32 MiB of history.

In Quickfix, use motions, exact `/` or `?` search, Visual yank, Enter to visit in the previous editor, `dd` to remove one entry, and `q` or `Q` to hide the split. From the editor, `[q` / `]q` step without wrapping; `[Q` / `]Q` visit the first or last entry. Marrow checks captured lines against the destination, including unsaved edits. Repeat a visit to confirm a unique match within 50 lines. Blank lines and lines over 4 KiB cannot be relocated. File-only entries open at 1:1. Unloaded targets require Linux procfs and are limited to 32 MiB.

Use `sq` to search the tab’s Quickfix list. Enter visits the selection; Ctrl-S splits below and Insert-mode Ctrl-V splits right. Normal `dd` removes the selected entry even under a filter. `sr` resumes by entry identity. Marked visits check every location before opening anything, including distinct hits in the same file. A batch can include up to 64 rows and 64 MiB of newly loaded text. Quickfix cannot pin itself.

Use `sd` to search current diagnostics in loaded local buffers, including hidden ones. Ctrl-Q pins diagnostics or language-server picker results at their original coordinates. Diagnostics on lines over 4 KiB and results with truncated source previews retain coordinates without a line check. [Roam review pins](#roam-review) have stricter visit rules.

## Language tooling

For `.blood` files, Marrow starts `blood lsp` in the nearest package containing `package.blood`. It checks an explicit absolute `BLOOD`, then `~/.blood/bin/blood`, then absolute PATH entries. Use `K`, `gd` and `grs` for hover, definition and document symbols. Unsaved package edits and versioned diagnostics are supported. Standalone files need a package. Blood 0.0.22 does not advertise server completion, rename, code actions, references or implementations.

Use `gd` to jump to one distinct definition or choose from several in a picker. `grr`, `gri` and `grs` open references, implementations and document symbols. New input cancels a pending lookup. Ctrl-O follows ordinary jump history. In Normal mode, Ctrl-T returns to the last definition origin in this pane; inside a picker, it still cycles filter modes.

In Insert, type at the end of a word or press Ctrl-Space. Up/Down or Ctrl-N/P selects without editing. Tab accepts a visible suggestion; Ctrl-E dismisses it for this word. Ctrl-Space with the menu open toggles supplied documentation. For simple calls, type over an argument placeholder and press Tab to advance. A same-file import and the completed name undo together. Nothing saves automatically.

For path suggestions in Insert, start a quoted or unquoted path with `./`, `../` or `/`. Bare paths such as `src/` and URLs do not trigger directory scans. Tab completes only the last segment; a folder keeps its trailing slash. Relative paths start beside the current file, in the launch directory for scratch, or in the verified Roam folder for a Pi draft. Scans stop at 4,096 entries, 64 matches or a cooperative 75 ms budget.

In Files (`sf`), Filesystem (`sF`), Changed Files (`sgc`) or Recent Files (`so`), clear any marks and press Ctrl-Y to insert the selected path at the original caret instead of opening the file. Pi pickers search Marrow’s project, but paths outside the attached Roam folder insert as absolute paths. Ctrl-Y in the picker never sends a draft.

Local completion looks up to 2 KiB on either side of the prefix and works without a server. Automatic language-server completion is limited to 512 KiB documents. Explicit requests use the 8 MiB synchronization limit. Completion does not execute commands or apply multi-file edits.

Press `K` for help with the symbol at the caret, or `g;` for diagnostics on the current line. Repeat the binding to focus the preview. Use `j` / `k` or Ctrl-D / Ctrl-U to scroll, and Escape to close. Counted `[d` / `]d` wrap between diagnostic positions, open details and add a Ctrl-O return point.

Inline diagnostic messages follow edits while the server catches up. Underlines and jumps require current results. New results arriving in Insert wait until you leave Insert; an empty result clears messages immediately. Error underlines keep the syntax foreground. Marrow retains up to 64 undo checkpoints per buffer for restoring message positions. The Angular-specific recheck and Ruff lint integration are not available yet.

In Normal mode, `grn` asks for a new name. Submit the name, inspect the proposed edits, then press Enter again to apply them in memory. Escape cancels the preview. Marrow checks every target before editing any buffer. `gra` offers same-buffer text fixes only; it never runs server commands.

After a multi-file rename, use `j` / `k` and Enter to visit a buffer. Escape hides the list; `:renamereview` returns to the latest group in this session. Press `s` to save the group, or `u` to undo the rename in memory, even after saving. Earlier unsaved edits survive undo and require an individual `:w` before group save. Later edits, closing or reloading a target, or a disk conflict block group actions. Saving checks all baselines first but is atomic **per file**, not across the group. A failure stops the remaining writes and reports how many succeeded.

Marrow looks on `PATH` for `cargo` and `rust-analyzer` for Cargo projects, `ty` for Python, `typescript-language-server` for eligible JS/TS files and `ngserver` for Angular HTML. It keeps up to four language/workspace pairs warm. A sync includes up to 24 documents totaling at most 8 MiB, prioritizing the current buffer, then modified companions. A lookup can omit disk targets beyond the worker’s file, byte or undo limits.

## Git

For a focused tracked UTF-8 file up to 1 MiB, Git signs compare unsaved text against the index. Use `]c` / `[c` to jump between hunks with counts and wrapping. Press `g/` to preview a hunk or `gl` for line blame; repeat to focus. The `ih` text object selects added or modified lines: try `vih`, `yih`, `dih` or `cih`. A deletion-only sign has no lines to select.

Use `g,` to restore one hunk or `g<` to restore all hunks from the index. This edits the buffer as one undo step without saving. In a saved buffer, `g.` stages one hunk and `g>` stages the file’s hunks. Staging checks the disk and index and pauses document input during publication. Untracked and conflicted files are excluded. Full blame and unstaging are not available in this build.

Open `:gitdiff` to compare the current buffer with the index in another tab. The working side is the same editable buffer, with the same undo history. Removed rows and alignment gaps are display only. Use `--here` instead to stay in the current pane; `:q` or `:close` restores the previous view. Layout follows the available width unless you choose `--unified` or `--side-by-side`.

Use `gD` / `:gitdiffall` for a flat Changes list, including unsaved-only edits. Jump with counted `]f` / `[f` even with `--no-tree`. Press Ctrl-H or Space e to focus Changes, Enter to open a selection, Ctrl-L to return to the comparison. `:gitdiffrefresh` rescans the list. This view currently covers tracked, regular UTF-8 files up to 1 MiB per side. It omits untracked, deleted, conflicted and staged-only paths.

Use `:gitdiffall --staged` to read the index against HEAD, or against an empty baseline before the first commit. This snapshot ignores working files and unsaved edits. Search, select and yank either added or removed text. Use `[c` / `]c` for hunks, `[f` / `]f` for files and `gf` to open an existing working file in another tab, reusing any unsaved edits. Deleted paths stay deleted. Use `:gitdiffrefresh` to update the snapshot.

Staged review requires Git 2.36 or newer with files-backed refs. It skips unresolved entries and lists rename endpoints separately. The limit is 1 MiB per side and for `gf` targets. Scans are bounded to 8,192 paths, 32 MiB of blob reads and five seconds. The single-file `:gitdiff` command does not accept `--staged`.

## Embedded terminals

Run `:term` for a new shell in the launch directory. Ctrl-/ toggles a reusable bottom shell. Ctrl-\ then Ctrl-N enters read-only inspection; `i` returns to the program. From inspection, `:hide` keeps the job running and `:stop` ends it. Ctrl-\ then Ctrl-Q checks for unsaved buffers before quitting. Multiline shell paste requires a separate confirmation. The outer terminal uses Blood’s `terminal` package; [embedded shells](docs/SHELL.md) use `pty` and `vt`.

## Pi Roam

Pi is optional. Follow the [Roam setup](docs/roam.md) and put Node on PATH. Set `MARROW_ROAM_BRIDGE` to the absolute path of a trusted [bridge script](roam/bridge.mjs). Ordinary startup does not launch it. Use `marrow --agent` or `:pi` (Space Space p) to start or return to Pi. `:pi ID` attaches to a Roam session without sending.

Use `:pisessions` (Space Space s) to search by name, directory or ID. The initial list matches the effective folder exactly. Ctrl-F toggles all accessible local sessions. Enter rechecks the selection before attaching. Use `:piagents` (Space Space g) to choose a local agent, `:pimain` (Space Space b) to return to the main conversation, or `:pinew` (Space Space n) to start fresh in the attached folder when idle with an empty queue.

Check the selected `@name` before sending or requesting Stop. Switching neither sends nor stops work. Each conversation keeps its own draft, including edits made while waiting for a switch. Once sent to the bridge, an agent switch or new-session request cannot be recalled. Marrow blocks sends until it knows the recipient.

Use `:piprompt` (Space Space i) to focus the multiline draft below the read-only transcript. Ctrl-S keeps text in memory, Ctrl-C returns to the transcript, Ctrl-Y sends or queues a follow-up, and Ctrl-G steers. Only the matching receipt clears the submitted revision. If delivery is uncertain, check Roam before resending. Marrow never retries automatically.

With Pi attached, make a characterwise or linewise Visual selection in a document or transcript and press Space Space a. Marrow appends an editable fenced quote to the recipient’s draft as one undo step. The quote includes unsaved text, not a later read of the file. Focus and selection stay in the source. **In Normal mode, Space Space a requests Stop instead.**

If the quote would exceed the 8 KiB send limit, choose `e` for a shorter excerpt or `r` for a file-and-lines reference when offered. A reference omits unsaved changes. Escape cancels. Neither choice sends anything.

In the Pi draft, a captured quote occupies one caret stop. Press `K` on its label to inspect the captured text and `K` again to edit it. Escape leaves Insert or Visual first; Escape from Normal commits the edit as one draft undo step. Ctrl-C cancels. Clearing the body leaves an empty quote. Neither the preview nor the editor sends anything.

Marrow counts and sends the full fenced Markdown, not the label. Internal yank and put preserve the compact quote in Pi drafts. Plain buffers reject rich puts, rectangular operations cannot cross a quote, and clipboard text does not recreate a fold. The preview supports movement and paging but not `/` search.

To reuse a draft in another conversation, focus the Pi prompt and use `:pistash` (Space Space z). Marrow stores the full draft and editable quotes in the first free named register and clears the prompt in one undoable edit. If all slots are occupied, the draft stays intact. Use `s"` in the destination prompt to put the draft without sending it. Registers last only for this process.

Use `:piqueue` (Space Space u) to read, search, select and yank queued messages. Roam owns the listed steers and follow-ups; Marrow cannot withdraw or reorder them. The separate local section previews up to 512 bytes per retained draft without shortening the draft itself. Escape returns to the prompt.

With an empty prompt and no pending request, use `:pirecover` on an uncertain submission to restore it for its original recipient without sending it. On an inactive draft in this session, the command switches back to the original agent. For another session, return through `:pisessions` and, if necessary, `:piagents`.

`:piabort` requests Stop. `:piclose` detaches without stopping work. Unsent drafts and outstanding requests guard ordinary quit. `:piclose keep` detaches but retains drafts in this process; `:piclose!` abandons them. Image attachments are not yet connected.

### Roam review

With Pi attached, use `Space Space r` or `:pireview` in an editing tab to pin open review threads from the attached checkout to Quickfix. `:pireview all` includes resolved threads and your own draft threads. Live updates change the count and discussion, not the pinned rows. Run the command again for a new snapshot. An empty result preserves the previous list. Refresh after reattaching.

On a review row, `:pithread` shows the latest discussion and original quote, even for an old-side thread. Scroll with `j` / `k` and close with `q`. Visits require a unique, nonblank new-side quote at the original lines, including in an unsaved buffer. No relocation, file previews, symlink traversal or batch opens. Files are limited to 4 MiB. Visits require Linux, plus procfs for unloaded files.

On a published thread, `:piask` puts a reference in the selected agent’s empty draft without sending anything. **`:pireply TEXT` saves a draft on Roam**, not in the local prompt. Review all drafts in Changes before publishing them together. `:piresolve` and `:pireopen` change the thread immediately. Marrow checks the latest watch update it has received; the bridge cannot check and change a thread atomically. If a receipt is missing, check Roam before retrying. Marrow never retries automatically. See [Review a ticket](docs/roam.md#review-a-ticket).

## History and replay

After saving a backing file, Marrow writes branching undo under `marrow/undo-blood-v1` in the state directory, separate from Rust’s history. It verifies the saved bytes and replays every branch before restoring. History files are limited to 64 MiB and 100,000 revisions, not 64 MiB of source text. Marrow separately bounds replay to 128 MiB of document or intermediate text, 262,144 splices, 256 MiB of byte work and 8,388,608 piece visits. Exceeding a limit warns without undoing a successful document save or trimming live history. `:e` resets undo. Named registers and completed macros follow you across buffers within a session; undo and dot-repeat stay with the buffer.

Replay reads at most 256 KiB of UTF-8 from stdin and takes one UTF-8 argument of keystrokes, starting in Normal mode at byte zero. It emits only the edited text, with no added newline. It does not open or save files. Invalid UTF-8, unknown tokens and unsupported keys fail without emitting text; script errors report a zero-based byte offset. An empty script copies the input unchanged; an unfinished Insert emits the text typed so far.

## Compare release performance

Run the [interactive benchmark](scripts/benchmark.py) on the current release without any historical checkout. The first run for each editor and fixture warms the caches; the output file includes the raw runs and executable hashes.

```sh
~/.blood/bin/blood pkg fetch
~/.blood/bin/blood check
mkdir -p .blood
~/.blood/bin/blood build --release --frozen -o .blood/marrow-release
uv run --no-project scripts/benchmark.py \
  --blood-binary .blood/marrow-release --repeats 7 --output .blood/comparison.json
```

For a paired comparison, [build the historical reference separately](docs/BENCHMARKS.md#historical-reference), set `RUST_DEN` to its absolute path and add `--rust-binary "$RUST_DEN"` to the benchmark command. Audit the paired report with `python3 scripts/benchmark_compare.py .blood/comparison.json`. By default each metric needs a 5% improvement both overall and in a strict majority of at least five measured pairs. This is a practical noise guard, not a significance test. Exit `0` means all supplied cases won on every measured metric, `1` means they did not, and `2` means invalid or insufficient evidence. A passing subset says nothing about omitted cases. The basic timing report alone cannot certify undo persistence.

Repeat with `--batch-size 1` for a visible checkpoint after each edit. Omit `--rust-binary "$RUST_DEN"` for Blood alone. The [initial results](docs/testing.md#blood-migration-performance-baseline) distinguish the 1 MiB regression from the smaller-file improvements. Use the same fixtures, batch size, temporary filesystem and hardware when comparing builds.

Run `uv run --no-project scripts/benchmark_workflows.py --rust-binary "$RUST_DEN" --blood-binary .blood/marrow-release --output .blood/workflows.json` to add Lua syntax and verify undo after reopening a saved file. Run `python3 scripts/benchmark_compare.py .blood/workflows.json` to check the paired results. A confirmed undo `no-op` on reopen in either editor (including warm-up) rejects that workload as unmatched, even if the save was fast. This suite uses the system temporary directory (or `TMPDIR`); the basic benchmark uses `/tmp`. Do not compare save times across filesystems.

For larger files, run `uv run --no-project scripts/benchmark_files.py --rust-binary "$RUST_DEN" --blood-binary .blood/marrow-release --output .blood/files.json`. This measures opening, replacing the first character and saving 8 and 64 MiB files, and checks all resulting bytes. Every trial also reopens the file in a new process, checks the cursor and document after `u`, then saves and verifies every byte again. The initial resource measurements exclude that second process. Missing history, a confirmed undo no-op or a visible history-write warning disqualifies the comparison. Select `--case plain-64m-plus` to test 8,193 bytes above 64 MiB. Its fixtures default to `~/.cache`; pass `--temp-dir` to choose another filesystem. Audit the paired report with `python3 scripts/benchmark_compare.py .blood/files.json`. This workload measures a single edit per session, not sustained throughput or a key latency distribution.

For a growing edit in the middle of a 64 MiB file, run `uv run --no-project scripts/range-edit-pty.py --binary .blood/marrow-release --binary "$RUST_DEN" --mib 64 --keys 24 --repeats 7 --temp-dir "$HOME/.cache" --output .blood/interior.json`. Each trial checks text and caret after every key, performs a same-size replacement, saves, restarts, undoes both changes and resaves. It verifies all saved bytes, including that undo alone did not write. The report excludes warm-ups and samples live peak RSS **before** save. This is a separate diagnostic, not input to `benchmark_compare.py`. Keep the timed binaries’ hashes with the report.

To isolate cached redraw cost from edits, run `~/.blood/bin/blood bench --frozen -k view_redraw`. Use `-k syntax_refresh` instead to measure incremental highlighting on code and Markdown, or `-k picker` for filtering 10,000–50,000 nested paths. Do not treat the benchmark runner’s memory use as editor RSS.

## Supported keys

| Mode | Keys | Action |
| --- | --- | --- |
| Normal | `h l j k`, `0 $` | Move by grapheme, logical line, or to the line edges. Horizontal motion stops at the last grapheme. Vertical motion keeps the desired display column through short lines. |
| Normal | `w b e ge`, `W B E gE`, `gg G`, `{ }`, `f F t T` | Navigate words, lines, paragraphs and characters. |
| Normal | `d c y`, `dd cc yy`, `D C Y`, `p P` | Combine operators and motions with counts (`2d3w`), use word objects (`ciw`) and put from the unnamed register. |
| Normal or Visual | `i` / `a` with an operator or selection | Select words, identifier parts, quoted text, paired delimiters, lines or paragraphs. For example, `di(` deletes inside parentheses. |
| Normal or Visual | `gs`, `ds`, `cs`, `ys`, `yss`, Visual `S` | Add, delete or change surrounds. `ysiw]` wraps a word in square brackets. |
| Normal | `i a I A o O` | Insert at the caret or a line edge, or open a line. |
| Normal | `r`, `J gJ`, `.` | Replace, join, or repeat the last edit. |
| Normal | `x` / `<Del>`, `X` | Delete one grapheme forward or backward without crossing a line break. |
| Normal | `u`, `<C-r>` | Undo/redo one edit transaction. |
| Normal | `v`, `V`, `<C-v>`, `gv` | Start a characterwise, linewise or blockwise selection, or restore the previous one. |
| Normal | `"a`, `qa`, `q`, `@a`, `@@` | Select a register, record or stop a macro, play it, or repeat playback. |
| Insert | Text, `<Enter>`, `<BS>`, `<Del>`, `<Esc>` | Type text, insert a line break, delete backward or forward (including a line break), or return to Normal. |
| Both | `<Left>` `<Right>` `<Up>` `<Down>` `<Home>` `<End>` | Move the caret. Insert can reach the boundary after a line's last grapheme. |

Token names are case-sensitive. Use `<<` to type a literal `<`; LF, CR or CRLF in the script is also an Enter key. Other Unicode scalars are replayed individually.

## Editing semantics and limits

- Carets are UTF-8 byte offsets on extended-grapheme boundaries using Blood's `std.text`. Vertical motion uses std grapheme widths (at least one cell) and two-cell tab stops. The tests cover combining accents, emoji joiners, flags and a non-Latin conjunct.
- Existing LF, CRLF and final-newline bytes survive untouched unless explicitly edited. An empty buffer and the position after a final newline are editable lines. New breaks use the style of the original buffer's first LF/CRLF (LF by default); Insert text passed directly to the core normalizes its own line breaks the same way. Enter and `o` / `O` inherit whitespace; syntax-aware indentation is limited.
- Insert groups text changes until Escape or a successful explicit motion. A no-net-change group leaves history alone. Undo and redo restore the recorded caret rather than wherever the user last moved. Editing after undo keeps alternate branches. The history tree stores reversible changes without hashing the entire file on every key. The editor keeps indexed UTF-8 pieces. Edits and undo publish ordered byte and line changes for split carets, marks and redraw. Save and cold search can still export contiguous text, and projecting a caret far along one long line can still scan its prefix.
- The [pre-migration editor](https://github.com/crpier/marrow/tree/0ad1f57cc77a2e1f204c480d051a754589c9a0ff) is available in Git history for comparison. It is not a dependency or fallback.
