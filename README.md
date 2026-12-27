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
| Navigate, split a buffer, search, replace and switch tabs | Verified [navigation](scripts/navigation-pty.py), [windows](scripts/windows-pty.py) and [search](scripts/search-pty.py), including Visual `//` and selected-line substitution. Verified [modal prompts](scripts/prompt-pty.py), including local undo, shared registers, guarded submission, history and cancellation while a search is pending. |
| Browse a project, open a file and return to the tree | Verified [Explorer](scripts/explorer-pty.py) placement, tab-local expansion, Git visibility, focused-file reveal, dirty buffer reuse and cancellation. |
| Review Explorer filesystem changes | Verified [plan editing and confirmation](scripts/explorer-pty.py), exclusive creation, simulated Linux Trash and partial failures. Verified atomic no-replace renames on Linux, including multi-row edits and late destination collisions. |
| Find files and project matches, then open a result | Verified [picker](scripts/picker-pty.py) filtering, marked opens, splits, project grep and editing files with non-UTF-8 names. |
| Highlight passages without changing the source | [Manual highlights](scripts/highlights-pty.py) checks notes, undo, window-local visibility, overlapping selections, picker navigation, Quickfix and restoration. |
| Pin results, review a list and visit a source line | Verified [Quickfix](scripts/quickfix-pty.py) pinning, named lists, history, independent tab positions, read-only navigation, filtered removal, relocation checks and failed batch visits. The [language-server PTY](scripts/lsp-pty.py) covers pins from hidden dirty buffers and references. |
| Run a shell, inspect output and return to the document | Verified [terminal](scripts/shell-pty.py) input, paste confirmation, resize and shutdown. |
| Copy, cut, recover and paste document text | [Clipboard checks](scripts/clipboard-pty.py) use a simulated clipboard and inspect terminal bytes. They do not establish that a real terminal accepted a write. The path-copy cases verify the exact bytes and check that local registers stay intact. Yank feedback is verified in document panes, not in auxiliary widgets or terminal output. Picker clipboard handling remains incomplete. |
| Navigate and edit functions in unsaved source | [Structural checks](scripts/structural-pty.py) cover Blood, Rust, Python, JS, JSX, TypeScript and TSX. The limit is 512 KiB, with extra checks above 8 KiB. |
| Recover when a Change or Insert cannot start | Verified [refused edits](scripts/refused-change-pty.py): queued text, paste, Ctrl-S and `:q!` cannot modify or save the document or quit. Escape or Ctrl-C ends the refusal. Ctrl-S still saves during ordinary Insert. |
| Navigate from an unsaved document and return | Verified [language navigation](scripts/lsp-pty.py) with isolated fake servers, including multiple definitions, picker splits, stale replies and shutdown. The same suite covers symbol help, diagnostic navigation and clearing stale results. |
| Format unsaved Rust, Python or web code | Normal `gq` uses installed rustfmt, Ruff or Prettier. [Interactive checks](scripts/interactive-pty.py) cover unsaved text, one-step undo, cancellation and subprocess failures. |
| Jump among uses of a Rust, Python, JavaScript or TypeScript symbol | [Occurrence checks](scripts/lsp-pty.py) verify that highlights and Ctrl-N/P use the same validated stops, including unsaved edits. |
| Complete a word, call or import in Insert | Verified [completion](scripts/completion-pty.py) using nearby words and a fake language server, including Unicode, undo and stale replies. |
| Complete or insert a local path | Verified [path completion and picker insertion](scripts/path-pty.py) in documents, command prompts and Pi drafts, including stale recipient refusal. |
| Review and apply a rename or quick fix | Verified [refactoring](scripts/refactor-pty.py) with fake servers, including stale targets, earlier unsaved edits, group undo after save and a partial save failure. The [real TypeScript smoke](scripts/rename-typescript-pty.py) covers both files open and a first rename with only the declaration file open. |
| Share a file or selected lines on GitHub | Verified [offline `:copylink`](scripts/git-pty.py) against a local upstream snapshot, including exact clipboard packets and stale or changed selections. |
| Review Git hunks, reset or stage a change | Verified [in-editor hunks](scripts/git-pty.py) in a temporary Git repository, including saved and unsaved edits, index conflicts and stale replies. |
| Edit a working file in a Git comparison | Verified [comparison tabs and Changes](scripts/git-diff-pty.py), including shared edits, undo, resizing, cancellation and unsafe paths. |
| Review staged changes before committing | Verified [read-only staged comparisons](scripts/git-staged-pty.py), including the first commit, deleted paths, stale scans and returning to unsaved work. |
| Edit prose in narrow windows | Verified [soft wrap](scripts/wrap-pty.py), including display-row movement, independent splits, resizing and exact saved CRLF bytes. |
| Read Markdown alongside unsaved edits | Verified [local reader](scripts/markdown-pty.py), including styles, independent split positions, outline search and resume, heading breadcrumbs, link inspection and stale preview recovery. |
| Follow local files and Markdown links | Verified [local navigation](scripts/follow-pty.py) on Linux, including clamped display columns, unsaved destinations, cancellation and Ctrl-O return. Opening an unloaded target requires Linux procfs. |
| Read web documents and follow URL links | Verified [web snapshots](scripts/web-pty.py) offline with a fake curl, including refetch, cancellation, child cleanup and read-only input. |
| Browse registers and stash a Pi draft | Verified [register puts and stash](src/editor_register_picker_tests.blood) and [cross-session retrieval](scripts/pi-pty.py), including editable quotes and refusal when all named registers are full. |
| Attach to Pi Roam and send a text draft | [Loopback tests](roam/bridge.test.mjs) exercise the real bridge, a disposable Roam server and a scripted model. [Offline tests](scripts/pi-pty.py) add queue browsing, expandable quotes, recovery of uncertain sends, draft handoff and detach. |
| Review a Roam ticket from Quickfix | [Editor PTYs](scripts/roam-pty.py) exercise review visits and reply drafts on disposable Roam servers. [Offline guard cases](scripts/pi-pty.py) cover stale pins, discussion, follow-up drafts and action receipts. |

The [migration checklist](docs/migration.md) compares bindings with the archived Rust editor and distinguishes missing features from deliberate differences.

**Remaining work:** the [post-migration performance audit](docs/BENCHMARKS.md#post-migration-audit-linux) found slower Lua first frames and reopens, despite earlier syntax highlighting. Native GitHub review, full session restoration and parts of language tooling remain incomplete. macOS is a target, not a verified platform.

## Run

Install Git, Clang 16 or newer, and [Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23), as pinned in the [workspace](workspace.blood). Run these commands from the repository root. `pkg fetch` downloads the first-party packages pinned in [package.lock](package.lock) and records their provenance without changing the lockfile. The [Tree-sitter runtime](pkg/tree_sitter/README.md) is included locally for parser deadlines. Blood 0.0.23 keeps its workspace store and package cache in the user cache directory. Run `pkg fetch` once after upgrading. With a complete package cache, the commands work offline.

**Use trusted workspaces or set `MARROW_LSP=off` before launch.** After the first draw, focusing a supported file can start an installed language server or Ruff lint check. Rust tooling can run workspace build scripts. Marrow does not install servers.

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

After the Blood checks, tests and build, up to four external suites run at once. Each suite keeps its own temporary directories and prints its output together on completion. Any failure fails verification. Set `MARROW_VERIFY_JOBS=1` for the original serial, live-output behavior or choose a worker count from 2 to 32.

The default suite needs no Rust binary, installed language servers or Roam credentials. The [testing guide](docs/testing.md) covers optional real-server checks and comparison against the archived editor.

## Using Marrow

Switching applications leaves shortcuts, prompts and reviews in progress. Pending work continues, and an Enter already sent can still approve a visible action. To dismiss a review, press Esc before switching away. When the terminal reports that focus has returned, Marrow rechecks files and the Git index.

After a successful `dh` or `hx`, a brief tip suggests `X` for deleting to the left. Some commands also show an equivalent shortcut: for example, `:write` suggests Ctrl-S after saving. Warnings and errors take priority.

The empty startup buffer hints at `sk` until the first input. In a document, pause for half a second after a prefix such as `g`, `s`, `z`, Space or Ctrl-W to see up to six continuations. Keep typing to finish the command, or press Escape to cancel.

Press `sk` in Normal mode to search **Keymaps**. Type a mapping such as `zz` or an action such as `bookmark`. Ctrl-T cycles Fuzzy, Regex and Exact. Ctrl-G switches between the current context and all contexts without clearing the filter. Enter shows or hides an example; it never runs the binding.

In a picker, command prompt or search prompt, press Escape to leave Insert before typing `sk`. Ctrl-C closes help and returns to the original input. Use `sr` to resume a top-level Keymaps search. Explorer, the Quickfix window, rendered Markdown, web snapshots, Git comparisons, Changes and Pi panes open their own shortcut lists without replacing the last picker search. Views that use the document editor also list shared motions, selections and yanks. Terminal inspection also supports `sk`; Terminal Input sends it to the program.

**Recall feedback.** `:messages` shows up to 64 recent messages from this session, newest first. Consecutive duplicates collapse. Messages that could include filenames, command arguments or external tool output use short summaries instead. This is not a transcript: coaching, prompt drafts and progress notices aren’t recorded.

**Check tools.** Use `:health` for the list, or `:health rg`, `:health hunspell` or `:health blood` to check a single tool. Marrow looks up executable files in the background without running them. Each entry describes its purpose and fallback. Finding a program doesn’t verify its version, dictionaries or service readiness.

**Find unused shortcuts.** `:usage` lists **Never used** first. Press `u` to jump to **Used**, most frequent first. `5j` counts once, even at the last line. Normal `j`, Visual `j` and Down have separate totals, as do `:e` and `:edit`. Replaying a macro or dot counts the invocation, not the actions it replays. A zero means no recorded use, not that a binding is safe to remove. Some specialized views still have uncounted actions.

Marrow reads saved counts on the first report request. On orderly exit it merges this session’s increments into the private `marrow/usage-blood-v1/counts` file under the state directory. It records only recognized binding names and totals, not a timeline, typed text, search terms, filenames or command arguments. It doesn’t import Den counts. Headless `--replay` leaves counts alone.

All three reports are read-only. Scroll with `j` / `k` or the arrows, move half a page with Ctrl-D / Ctrl-U and jump to the beginning or end with `g` / `G` or Home / End. Press `q`, Escape or Ctrl-C to return to the document.

In Normal mode, `:w` or Ctrl-S saves, `:wa` writes dirty named buffers, and `:wq`, `:x` or `:xit` saves and closes the focused window. `:w PATH` names a scratch buffer or exports a copy of a named buffer without changing its backing path. The destination must be unused. If the backing file changed on disk, saving is refused. The save path checks again before atomic replacement, but that last check and replacement are not a single operation. Back up important files while testing.

**Recovering from disk changes.** If another program changed a local file, run `:compare`. Review each block side by side: press `m` to keep your version or `t` to take the disk version. Use `[` / `]` to revisit blocks, and `hjkl` or the arrows to scroll. Wait for the next block to appear before choosing again. Escape, Ctrl-C or `q` cancels. Resize if both sides don’t fit.

Once every block has a choice, Enter rechecks the file and applies the changes in memory as one undoable edit. Taking the entire disk version leaves the buffer clean. To write a mixed result, use `:w`; it checks the disk version again. Comparison accepts UTF-8 up to 4 MiB and 100,000 lines per side. Large regions of repeated lines may appear as one block.

If the backing file was deleted, `:recreate` writes your buffer only if the name is still unused in the original directory. It won’t replace an existing entry, even a dangling symlink. If the original directory moves after the last check, the file can end up in that moved directory. You can also use `:w PATH` to export a copy elsewhere.

Use `:e PATH` to open another file, `:enew` for scratch, `:bn` / `:bp` to cycle, and Ctrl-^ to return to the alternate buffer. `:e` reloads the current file if clean; `:e!` discards its changes. All tabs share document buffers, including hidden ones. Use `s` then Space to find one, or `[b` / `]b` to cycle without changing tabs. Ctrl-6 returns to this window’s own alternate. Space d or `:bd` closes the document across the instance. Each affected window keeps its place in the layout and switches to its alternate, another available item or, as a last resort, scratch.

In idle Normal mode with a file or scratch buffer focused, Marrow checks visible files about once a second, starting with the active pane on focus gain. A clean buffer reloads external changes and resets undo. Automatic refresh allows up to 64 MiB of growth over the last saved or opened size; for larger increases, use `:e`. Unsaved edits stay in memory; `:compare` can review differences up to 4 MiB per side. A missing, unreadable or invalid UTF-8 file leaves the buffer intact.

**Closing and quitting.** In a document, `Q`, Ctrl-W q or `:q` closes the focused window. Closing a window or a non-final tab keeps documents and their unsaved edits available in the buffer picker. Closing the last window closes its tab, or quits Marrow if it’s the last tab. Use `:qa` to quit the whole session.

Before you lose access to unsaved work, Marrow lists the affected buffers, including hidden ones. Wait until the choices appear, then press `s` to save, `d` to mark for discard, or Escape to cancel. A scratch save asks for a new path. For a tab or session, use `j` / `k` or the arrows to select, Enter to visit instead of closing, or `a` to save all remaining entries. Each choice takes a separate keypress after the selection appears. Resize if the choices don’t fit.

The review counts **Discard on close** separately from **Saved**. Discards take effect only when the entire review succeeds. Canceling or hitting a save conflict keeps the unsaved edits; completed saves stay on disk. Saving an Explorer plan opens its own review instead of applying it. To skip review, `:bd!` forces a buffer close, `ZQ` or `:q!` forces the current window close, and `:qa!` forces session exit.

**Restore a project layout.** Run `marrow --restore` in a trusted checkout. The first run starts in scratch. Open files, arrange splits and tabs, then use `:qa` to leave the layout intact. Run the same command again to reopen current disk text, hidden files, split proportions, focus and independent carets. The project is the nearest enclosing checkout or, outside Git, the launch directory. Changing `:project` doesn’t change the saved layout.

Only `--restore` sessions read and update the private layout in `marrow/workspaces` under the state directory. Use it instead of a file, URL, `--last-file` or `--agent`. It never stores unsaved text, scratch buffers, scroll offsets or running tools. Layout files outside the project are excluded. Named Quickfix lists can still reference locations in other projects; these targets are not opened on restore. Missing, unreadable or redirected paths are skipped; empty splits and tabs collapse. Limits: 64 files, 64 MiB of file reads, 64 MiB of undo reads and 512 KiB of layout data (48 MiB total state including named Quickfix lists and manual highlights). A stale session won’t replace a newer snapshot.

Ordinary opens restore the last saved caret position. `--last-file` resumes the most recent available document or falls back to scratch. `--theme PATH` overrides the optional `theme.json` in Marrow’s config directory; invalid themes are reported before Marrow takes over the terminal. Use `--` before a filename beginning with `-`.

Use `mt` to set the project mark `t` and `` `t `` to return to it. `Ctrl-O` and `Ctrl-I` travel backward and forward through the window’s jumps; forward travel requires a terminal that distinguishes `Ctrl-I` from Tab. `:jumps` shows the list, and `:nearback` retraces recent motions. The Blood build stores navigation state privately under `marrow/navigation-blood-v1`.

To bookmark a **file** rather than a position, press `mm`. Use `ma`, `ms`, `md` and `mf` for the first four project slots. Each opens in the current window at the file’s remembered caret, reusing unsaved edits. Use `mq` to search the list. Press Escape in the picker, then `J` / `K` to move a bookmark down or up, or `dd` to remove it without deleting the file. Tab marks files for a batch, Ctrl-Q pins to Quickfix, and `sr` resumes the picker.

Marrow saves the ordered paths privately under `marrow/bookmarks-blood-v1` on orderly exit, not the contents of bookmarked files. Each project holds up to 64 bookmarks. If two running editors change the same project’s list, the later exit warns instead of overwriting the first editor’s saved list.

Use `:split` or `:vsplit` to view a buffer in two windows, or pass a path to open a different file in the new window. Move between windows with Ctrl-W followed by `h`, `j`, `k` or `l`. Windows sharing a buffer have independent carets and viewports but share text and undo. `:close` closes a window and `:only` keeps just the active one. Use `:tabnew [PATH]`, `gt`, `gT` and `:tabclose` for tabs.

The top row shows the instance’s documents and the active tab’s tools on the left and numbered tabs on the right. Each tab shows its focused buffer when space permits. A `+` on a tab means at least one of its buffers has unsaved changes, even if it’s hidden.

The status line shows local files relative to the project pin or the focused file’s checkout. A visible Explorer supplies a fallback scope when there is no focused file. Until Marrow finds a checkout in the background, it uses the launch directory. Outside the chosen root, paths are absolute or start with `~/`. A `[pin: PATH]` label shows an explicit `:project` override. These labels don’t change how file commands resolve paths.

In Normal or Visual mode, `zt`, `zz` and `zb` place the caret line near the top, center or bottom of a document pane. Marrow keeps up to four rows of context where there’s room. Prefix a line number (`42zz`) to go there first. `z` then Enter, `z.` and `z-` also move to the first nonblank character. Escape cancels a pending `z` without dropping your selection.

Ctrl-D and Ctrl-U move half a page. An explicit count changes that distance for the active pane until its height changes. Ctrl-F and Ctrl-B move full pages; their count applies only once.

**Spelling.** Marrow underlines misspelled prose in local Markdown and Git message files when Hunspell and a local dictionary are available. `yos` toggles checking in the focused window; `[os` turns it off and `]os` turns it on, including for other named local files. On an underlined word, press `z=`, select with `j` / `k` or the arrows and press Enter to replace it. Escape cancels. One `u` undoes a correction. Use `zg` to accept a word in Marrow’s private `marrow/spell/words.txt` under the state directory.

Checks start after 150 ms of inactivity. Marrow sends words to local Hunspell, not the whole document. It uses absolute PATH and DICPATH entries, skips Hunspell’s default personal dictionary and downloads nothing. Limits: 256 KiB per document, eight suggestions, two seconds per Hunspell process and 128 KiB for the personal word list. Set `MARROW_SPELL=off` to disable spelling.

Markdown source and Git commit messages wrap by default. In a document window, `yow` toggles soft wrap, `[ow` disables it and `]ow` enables it. A split inherits an explicit setting, then each window wraps independently. Wrapping changes the display, not the saved bytes.

`H`, `M` and `L` move near the top, middle and bottom of the visible pane. `H` and `L` accept counts. Standalone motions respect the context margin; operators use the actual visible rows. For example, `dH` deletes through the first visible line. With wrap on, standalone `j` / `k` in Normal and Visual modes follow screen rows, as do paging and `H` / `M` / `L`. Arrow keys and operators such as `dj` still use logical lines. Comparisons stay unwrapped. Wrapped windows omit indentation guides; resizing or jumping into a long line can require scanning it again.

In local Markdown, press `gm` or run `:render` to switch between source and a styled, read-only reader. Both views keep their positions. Search, select and yank rendered text without changing the source. For a live preview, run `:vsplit`, press `gm`, then Ctrl-H to edit on the left. The reader refreshes after 120 ms of idle time. If the source exceeds 512 KiB or the rendered text exceeds 2 MiB, the last successful preview stays visible and is marked out of date.

Use `]]` / `[[` in either view to jump between headings, or specify an exact level, such as `2]3` for the second H3 ahead. Ctrl-O returns. Press `sh` to search the outline by title or level, preview the selected heading and press Enter to jump. Use `sr` in the same window to resume. After an edit, Marrow only restores a heading if its level and title still identify it uniquely.

When space permits, the status line shows enclosing headings such as `# Guide > # Install`. Source breadcrumbs follow unsaved edits; reader breadcrumbs follow the displayed snapshot. In the reader, `K` shows the link destination and a second `K` focuses it. Press `gf` to follow an anchor or local link relative to the document. Linked Markdown opens in the reader, including unsaved edits if already loaded. Use `]i` / `[i` for images and GIFs or `]v` / `[v` for video labels. These jumps accept counts. Local readers show source Git signs; `]c` / `[c` jump between hunks.

Wide tables wrap individual cells independently in each pane. Resizing preserves the text used for searches and yanks. Use `[ow` to turn wrapping off and `]ow` to restore it. Tables wider than 16,384 cells or too wide to allow three cells per column scroll horizontally with the caret.

With FFmpeg on `PATH`, standalone local PNGs, JPEGs, GIFs and explicit `<video>` clips get previews beside the text in panes at least 42 columns wide and four rows high. Direct Ghostty and Kitty sessions can display native RGB placements over the half-block fallback. Press Enter on a video label to pause or resume silent playback. Select one decoded image with `V` and `y` to send a PNG to the terminal clipboard (OSC 5522). Mixed selections yank text. Unsupported media and narrow panes retain the labels. FFmpeg uses its temporary cache to seek within captured video bytes. Each render attempts up to 16 images (8 MiB each) and two videos (32 MiB each), with 8 MiB shared across retained frames and clipboard PNGs. GIFs and videos loop up to 160 and 200 frames respectively at 10 fps.

In source, `gf` follows a local filename beside the document, falling back to the launch directory only if the first path is missing. Use `gF` for positions such as `file:42`, `file @ 42`, `file:42:7` or `file#L42`. Lines and display columns start at one. Ctrl-O returns to the previous position. Escape or Ctrl-C cancels a pending open. Neither command creates a missing file.

Opening an unloaded file this way requires Linux procfs and is limited to 32 MiB. References must fit on a line of at most 16 KiB, paths are limited to 4 KiB, and explicit columns require a destination line no longer than 512 KiB. Cancellation prevents a late result from opening a buffer but cannot interrupt a filesystem call already in progress.

Run `marrow URL` or `:e URL` to open a read-only HTTP(S) snapshot. Use `:sp URL`, `:split URL` or `:new URL` to open below, or `:vs URL`, `:vsplit URL` or `:vnew URL` to open on the right. The split opens only after a successful fetch. Reopening the URL reuses the loaded buffer. Use `:e` with no argument to refetch it. Escape or Ctrl-C cancels; a failed or canceled refetch leaves the previous view intact. The status shows the fetch time in UTC and omits the query and fragment. Tab commands still take local paths.

`gf` and `gF` also follow URLs. `gF` honors line anchors such as `#L42`. GitHub blob links open as raw text. Relative links in web Markdown resolve on the web, never as local filenames. Fetches require `curl` on PATH and accept up to 2 MiB of UTF-8 text within eight seconds. Rendering Markdown still has a 512 KiB source limit.

In a Blood, Rust, Python, JS, JSX, TS or TSX file up to 512 KiB, use `if` / `af` for a function body or the whole function, and `ia` / `aa` for a parameter or argument. Try `cif` to replace the body, `vaf` to select the function or `daa` to delete an argument and its separator. Marrow parses the unsaved text on demand with its [embedded Tree-sitter grammars](src/grammars/README.md). Above 8 KiB it can refuse dense or deeply nested input before parsing. Structural edits require a complete parse within the time budget.

In Python and stubs, `ic` / `ac` select the class body or entire class, including decorators. Within a module, class or function docstring, `iy` selects the content and `ay` includes the quotes. For adjacent literals, only `ay` works. Mixed indentation and complex interpolated strings can prevent parsing.

In Rust, `af` includes attached outer docs and attributes. It selects whole lines only when there’s no other code or comment alongside the function. If you’re outside a function, Marrow looks ahead up to ten lines. For `ia` and `aa`, put the caret inside the parameter or argument list. A comma targets the next item, and an empty nested call won’t redirect the edit to its parent. Marrow won’t delete a comment to reach a separator. These objects work without rust-analyzer; search `sk` for examples.

In the same languages, use `[m` / `]m` for the previous / next function or method start and `[M` / `]M` for the previous / next end. Starts include attached metadata; declarations without a body are skipped. Try `2]m` to jump forward two starts and Ctrl-O to return. Counts don’t wrap or stop partway. In Visual mode these motions extend the selection. With an operator, starts are exclusive and ends inclusive: `y]M` yanks through the next end, which can be a nested function’s closing brace. Use `yaf` instead for the whole enclosing function.

To reorder adjacent items in Normal mode, put the caret on the item to move:

| Keys | Move the current item |
| --- | --- |
| `Sp` / `SP` | Swap a parameter or call argument with the next / previous one. |
| `Sf` / `SF` | Swap a function or method with the next / previous one in the same scope. |

The caret follows the item. Use `.` to repeat on the current text or `u` to undo one swap. Counts aren’t accepted. These are local edits, not refactors: swapping parameters **doesn’t update callers**. Attached docs and attributes move with the function. Marrow refuses ambiguous comments, receiver and rest parameters, and swaps across intervening fields. In Blood, it keeps the first parameter of qualified methods and trait or impl declarations fixed. Both versions must pass the structural checks above. Visual `S` still surrounds a selection.

In an editable buffer, use `s"`, `:registers` or `:reg` to search populated workspace registers. Search covers the first 512 Unicode scalars or 24 lines of each value, whichever comes first. Enter puts the selection like `p` without consuming it. Ctrl-D clears only the selected register. Listing registers never reads the system clipboard.

In a file or scratch buffer, `y!` reports Marrow’s working directory without yanking. A pinned project doesn’t change it. Use `:copypath` in a local file to copy its resolved absolute path without a trailing newline. It works with unsaved edits, leaves registers and disk alone, and is silent on success. Scratch buffers, generated views and unsafe paths are refused.

When the caret is on a bracket, Marrow highlights its matching pair if both ends are visible in the focused document pane. The scan stops at 64 KiB. Visual selections and search matches take priority.

Yanked text briefly lights up for 150 ms. For an explicit clipboard yank, that means the write was sent, not that the terminal accepted it. Ordinary yanks and deletes stay local. After a yank in a document, use `` `[ `` and `` `] `` to jump to the first and last copied characters. Yanking does not replace the last change (`` `. ``) or dot repeat. Use Space then `y` with a target, Visual Space then `y`, or the `"+` register with `y`, `d` or `c` to send text via OSC 5522. A write is unconfirmed: use `:retrycut` to resend a cut or `:putcut` to recover it locally. `:copy` sends the unnamed register. If a copy exceeds the 64 KiB terminal limit, `:copyfile PATH` exports the retained text (up to 16 MiB) privately without overwriting an existing file. `:paste` explicitly requests text from an OS helper; input or a focus change cancels insertion of a late result.

The `:`, `/` and `?` prompts start in Insert. Escape leaves Insert or Visual first, then dismisses from Normal. Ctrl-C dismisses immediately. A prompt has its own undo and dot-repeat but shares the document’s registers and completed macros. Up and Down preview suggestions; Escape restores the prior draft, Tab accepts the preview without submitting, and Enter submits the visible input. Command recall saves only selected built-in names without operands in `marrow/prompt-blood-v1/commands`. `@:` repeats the last eligible command from this session, never one loaded from disk. Local path arguments offer suggestions relative to the launch directory. Tab accepts a path without executing the command.

In the draft’s Normal mode, use `/` or `?` to search within the draft. Enter accepts the inner search and returns to editing. `n` and `N` repeat within the draft, leaving the document search intact.

For file-local search, use `/` or `?`, then Enter to accept or Ctrl-C to cancel. Ctrl-T cycles Exact, Fuzzy and Regex. `n` / `N` repeat the search; `*` / `#` search the word under the caret. `:s/old/new/` substitutes on the current line. `:%s/old/new/gc` reviews matches across the buffer and applies accepted edits together. Blood’s regex and fuzzy engines differ from PCRE2 and Nucleo. A worker previews Fuzzy, Regex and Exact searches over 64 KiB; smaller Exact previews run after a batch of input. Canceling a preview restores the original caret and viewport. A document revision change cancels the draft. Direct word searches and uncached repeats can still block input.

In Visual mode, press `//` to find the next literal occurrence of the selection without yanking. It searches forward from the end of the selection, including for a backwards selection. Use `n` / `N` to repeat, even in another buffer. A multi-row block isn't contiguous, so use character or line selection instead.

To replace text on selected lines, press `:` in Visual mode. Leave the prefilled `'<,'>` in place and type `s/old/new/gc`. This reviews every match on those **whole lines**, not just the selected columns. Press `q` during review to cancel and restore the selection. One `u` undoes the accepted batch. As you type a valid substitution, Marrow previews the replacement in the focused pane only. The original text stays visible in other splits. Ctrl-C cancels without changing the buffer. Enter applies the replacement or, with the `c` flag, returns to the original text for review. The status line shows the match number, choices and, where space permits, the old and new text. Nothing is saved automatically.

Use Space e (`:exploreleft`) to open or focus Explorer on the left edge of the tab. Space E (`:explore`) opens it in the current window. In Git Changes, Space e focuses Changes and Space E opens Explorer alongside it. Enter expands or collapses a directory, or opens a file. From the left split, files open to the right. Ctrl-O returns to the tree. A visible Explorer reveals the focused file without moving the tree’s own caret. Use `gf` in Explorer to move that caret to the highlight.

Each tab keeps its own tree. Use `[b`, `]b`, Ctrl-6 or Open Buffers to switch back to it. Search, Visual selection and yank operate on filenames without the icons or Git marks. Git status and ignored paths reflect the last scan; `:e` refreshes them. Explorer skips symlinks. Opening an unloaded file requires Linux procfs and is limited to 32 MiB.

Use `o` for a new empty file or `O` for a directory, then type a name and press Escape. Marrow adds the entry inside a selected directory, beside a file, or at the root of an empty tree. Apply a new directory before adding children. Edit filenames with `cw` or Visual Block deletion, and use `dd` to queue a regular file for Trash. Hiding the tree does not discard the plan. Use `u` to undo changes, or `:e!` to discard them after a successful refresh.

In Explorer, `:w` or Normal Ctrl-S reviews up to 128 operations. Scroll with `j` / `k`, use `g` to visit the first displayed operation, or press `q`, Escape or Ctrl-C to cancel. Press Enter separately after the review is visible to apply. On Linux, each same-directory file rename uses libc `renameat2` with `RENAME_NOREPLACE`. If the operation is unsupported, Marrow refuses rather than falling back to an overwriting rename. The destination is protected atomically, but another process can still change the source name between the last check and the rename. Marrow refuses changed sources, occupied destinations and affected buffers with unsaved edits. A batch is not atomic; on partial failure, Marrow reports completed operations and keeps the remaining plan.

Linux Trash requires `gio` on PATH. Marrow never falls back to permanent deletion. Another process can still change a path between Marrow’s final check and GIO’s lookup. The offline tests use a fake `gio`, not the desktop Trash.

Use `sp` to find Git projects. Enter opens Git Files for that checkout without changing the working directory or the `:project` pin. After opening a file, unpinned tools follow its checkout. Cancel a pending visit to stay in Projects; `sr` resumes a dismissed picker.

Marrow looks at the launch directory, recent files, the pinned root and four default locations: `~/Projects`, `~/.config/nvim`, `~/.dotfiles` and `~/vault`. Set `MARROW_PROJECT_DIRS` to a colon-separated list of absolute directories to replace those four defaults, or an empty value to skip them. Discovery is bounded and may miss deeply nested projects.

Open Git files with `sf` / `:files`, files outside Git with `sF`, changed files with `sgc`, and open buffers with `s` then Space / `:buffers`. `sr` resumes the last picker. Use Tab to mark results, Enter to open and Ctrl-S or Ctrl-V for a split. In Open Buffers, Ctrl-O focuses an existing window. Ctrl-T cycles independent Fuzzy, Regex and Exact filters. Escape leaves Insert first, then dismisses from Normal; Ctrl-C dismisses immediately.

Project grep uses ripgrep. `s/` submits a literal, `s?` submits a whole word and `sw` searches the word under the caret. `sl` and `sW` update regex results as you type. If you’ve marked hits, use Ctrl-G to review them. Pin with Ctrl-Q or clear with Ctrl-Z before editing the live query, changing case or toggling disk-only search. `:project PATH` pins the search root; `:project!` follows the focused document again. Discovery runs off the input thread. Previews and opening results can still block briefly.

On Unix, the picker can open regular files with non-UTF-8 names. Marrow displays escaped names and keeps the original path bytes for `:w` and `:e`. Text must be UTF-8 and at most 16 MiB on open or reload. Symlink targets with byte-only names are refused. These buffers have in-session undo but skip persistent history, automatic disk refresh and tools requiring a UTF-8 path.

`s/` and `s?` share the last 64 distinct queries submitted in this session. Type to filter history, use Up or Down to select a match and Tab to copy it into the draft. Enter always submits the draft. Case and disk options stay with the current search.

Use `]t` and `[t` to jump to the next or previous tag **in a comment** in the current document. They use the live syntax highlights, accept counts and stop at either end. Ctrl-O returns after a jump. Tags are `TODO`, `FIXME`, `HACK`, `NOTE`, `BUG` and `XXX`.

Use `sto` to find those tags **anywhere in project text**, not just in comments. The picker shows the first tag on each matching line. It includes hidden files and edits to eligible named files, respects ignores and skips Git metadata. Ctrl-D toggles disk-only results. Filter, mark, open in a split or resume with `sr` as in project grep.

Press Ctrl-Q in a file, recent-file, buffer, highlights, TODO or project grep picker to pin marked locations (including hidden marks), or all filtered results if none are marked. The tab’s read-only Quickfix split opens without jumping. Lists hold up to 4,096 local locations. If there isn’t room, resize and press Normal Ctrl-Q to show the retained list. Use `:qolder`, `:qnewer` or `:qswap` to revisit lists. Each tab keeps up to eight earlier lists, limited to 8,192 previous entries and 32 MiB of history.

**Named Quickfix lists.** Use `:qname Deployment pipeline` to keep the current results beyond history eviction or rename the current list. `:qnew NAME` creates an empty current list. Open one from any tab with `:qlists` (type to filter, Enter to choose) or `:qopen NAME`. The picker shows each list’s position in this tab and total entry count. Names are case-insensitively unique, up to 256 bytes. `:qunname` removes the shared name and keeps the entries as an ordinary list in this tab. `:qdelete NAME` deletes the shared list everywhere.

To collect results without leaving the source picker, use Ctrl-X (also Ctrl-Shift-Q on terminals with distinct key reporting). Enter appends marked rows or all filtered results to the selected list. To create a list instead, type its name and press Ctrl-N. Ctrl-C cancels. Appends skip duplicate file, line, byte column and description combinations. The result reports both counts. Tabs share changes but keep independent selections. Removing the selected entry selects the next, or the previous at the end. Removing every entry keeps the empty list. The instance holds up to 128 named lists with a combined 32 MiB entry budget.

`--restore` retains names, IDs, locations, descriptions and positions for restored tabs. It omits private review pins, captured source lines and transient excerpts. Restored locations use coordinates without prior line evidence. Fresh instances don’t load named lists.

In Quickfix, use motions, exact `/` or `?` search, Visual yank, Enter to visit in the previous editor, `dd` to remove one entry, and `q` or `Q` to hide the split. From the editor, `[q` / `]q` step without wrapping; `[Q` / `]Q` visit the first or last entry. Marrow checks captured lines against the destination, including unsaved edits. Repeat a visit to confirm a unique match within 50 lines. Blank lines and lines over 4 KiB cannot be relocated. File-only entries open at 1:1. Unloaded targets require Linux procfs and are limited to 32 MiB.

Use `sq` to search the tab’s Quickfix list. Enter visits the selection; Ctrl-S splits below and Insert-mode Ctrl-V splits right. Normal `dd` removes the selected entry even under a filter. `sr` resumes by entry identity. Marked visits check every location before opening anything, including distinct hits in the same file. A batch can include up to 64 rows and 64 MiB of newly loaded text. Quickfix cannot pin itself.

Use `sd` to search current diagnostics in loaded local buffers, including hidden ones. Ctrl-Q pins diagnostics or language-server picker results at their original coordinates. Diagnostics on lines over 4 KiB and results with truncated source previews retain coordinates without a line check. [Roam review pins](#roam-review) have stricter visit rules.

### Manual highlights

Select text with `v` or whole lines with `V` in an editable document. Press `Space h` to highlight the passage or `Space a` to attach a note. Neither changes the source file. In the note editor, Enter inserts a line break, Ctrl-S accepts and Ctrl-C cancels. Escape returns to Normal mode; Escape in Normal mode accepts the note.

1. **Read.** Notes appear above the passage. `yov` toggles notes and all manual highlights in this window. Git comparisons show the tint but omit note rows to keep changes aligned. `[ov` hides them and `]ov` shows them. Split the same file to keep one view clean.
2. **Revisit.** `]h` and `[h` jump to distinct highlight starts in this buffer; counts work and Ctrl-O returns. Use `sH` or `:highlights` to search filenames, highlighted text and notes across the instance. Enter visits a result. Use Ctrl-Q to pin file locations to Quickfix or Ctrl-X to collect them in a named list. Removing Quickfix entries does not remove highlights.
3. **Revise.** In Normal mode `Space a` edits the note under the cursor and `Space h` removes the highlight and its note. When several passages overlap, choose one from the picker. In the global highlights picker, Normal `dd` removes marked results or the selected result.
4. **Clear.** `:highlightclear` clears this buffer; `:highlightclear!` clears the instance. `u` and Ctrl-R undo and redo highlight changes alongside text edits. After clearing multiple files, undo in each buffer separately. Deleting the entire highlighted passage also deletes its note; undo restores both.

Highlights belong to this task. Closing and reopening a saved file keeps them. To retain them between runs, start with `--restore` and return with `--restore`. The private workspace snapshot stores notes and fingerprints, not copies of highlighted text. Only eligible files inside the saved project are restored. An unchanged file retains its highlights; in changed files Marrow keeps only confidently relocated passages. **Ambiguous, missing or substantially rewritten passages lose their notes.** A fresh instance starts without highlights.

Limits: 4,096 highlights per buffer, 16 KiB per note. External relocation uses unique exact matches with a 128 MiB scan budget per file; highlights beyond the budget need unchanged file contents. The picker has a 64 MiB results budget. It skips closed files whose text did not fit the 64 MiB in-memory cache until reopened. Blockwise selections are not supported.

### Explorations

Press `su` to start or resume an exploration. Choose a file (`:coverage`), the paths pinned in this tab (`:coverage quickfix`) or project files (`:coverage project`). Only the active exploration collects visits. A movement followed by a 350 ms pause marks the destination and up to four visible lines on each side. `:coverage status` reports touched files and visited lines. `:coverage previous` switches back.

1. `sU` lists files by progress. `]u` / `[u` move between unseen regions, wrapping across files. The picker commands are `:coverage menu`, `:coverage files` and `:coverage exclude`.
2. `Space xv` / `Space xu` mark a file or Visual selection visited or unseen. `Space xs` toggles line-number colors.
3. `Space xp` pauses or resumes. `Space xe` excludes a file or directory. `Space xr` rescans the scope. In `su`, Ctrl-R resets and Ctrl-D deletes a selected set after confirmation. `:coverage stop` deletes the active set.

Use `:coverage unstaged`, `:coverage staged`, `:coverage commit HEAD` or `:coverage range main...HEAD` to open a Git review. Inside an existing comparison, `:coverage` starts a fresh review. Added and removed rows count independently. Context and ordinary source visits earn no credit. `]u` can focus a removed line in the hunk reader; Esc returns to the working file. Live project and Git scopes rescan about every three seconds while focused. Use `:gitdiffrefresh` to update a stale comparison. Reopen the matching comparison to navigate a saved Git review.

Normal exit saves paths, comparison names, digests and visit flags in private state. Resume explicitly after restarting. The limits are 64 sets, 256 pinned paths or 8,192 project files, 256 MiB per source scan, 4 MiB and 262,144 lines per source file, and 64 MiB of stored state. Git projects use tracked and non-ignored untracked files; other directories require ripgrep. Unreadable and unsupported files are skipped. A single edit preserves visits outside the affected rows. A changed snapshot or a complex edit can reset that file's visits. Git review scans have a five-second budget between files and conservative limits of 300,000 rows and 32 MiB across comparison inputs. Transfer across staging requires unique matching rows and at most one destination review.

## Language tooling

For `.blood` files, Marrow starts `blood lsp` at the nearest enclosing `workspace.blood` so `gd` can cross member packages. Without a workspace it uses the nearest `package.blood`. It checks an explicit absolute `BLOOD`, then `~/.blood/bin/blood`, then absolute PATH entries. Use `K`, `gd` and `grs` for hover, definition and document symbols. Unsaved package edits and versioned diagnostics are supported. A Git checkout alone doesn’t enable Blood language tooling. Blood 0.0.23 does not advertise server completion, rename, code actions, references or implementations.

If the server supports workspace symbols, press `grS` (uppercase S), type a name and press Enter. Filter the results in **Workspace Symbols**, press Enter to visit one, then Ctrl-O to return. An empty query browses a limited list. Narrow the initial query for large projects: Blood 0.0.23 returns at most 200 symbols.

Use `gd` to jump to one distinct definition or choose from several in a picker. `grr`, `gri` and `grs` open references, implementations and document symbols. New input cancels a pending lookup. Ctrl-O follows ordinary jump history. In Normal mode, Ctrl-T returns to the last definition origin in this pane; inside a picker, it still cycles filter modes.

**Wrap a Blood comment.** In a `.blood` file, press `gq` in Normal mode on a `//` or `///` comment to reflow its paragraph at 80 display cells. Only standalone comment lines with matching prefixes wrap together. This preserves the prefix and surrounding code. Words don’t split, and files over 1 MiB are excluded. It doesn’t need a formatter or language server.

**Format the current buffer in other languages.** Press `gq` in Normal mode to format unsaved text in a named local file. Marrow runs the tool in the file’s directory and applies only the final result as one undoable edit. It preserves LF or CRLF and whether the file ends with a newline. It never saves. A second format that changes nothing adds no undo step.

| File | What `gq` runs |
| --- | --- |
| `.rs` | rustfmt. Standalone files use edition 2021. Otherwise offline, locked Cargo metadata must identify the package for the nearest `Cargo.toml`, including inherited editions. |
| `.py`, `.pyi` | Ruff safe fixes, import sorting (`I001`), then formatting. Unsafe fixes are explicitly disabled, even if enabled in the project. Removing the last unused import can empty a file. |
| `.js`, `.jsx`, `.ts`, `.tsx`, `*.component.html` | Prettier with the resolved filename for parser and project settings. Other HTML and Markdown are excluded. |

Use `:health rustfmt`, `:health cargo`, `:health ruff` or `:health prettier` to check availability. Supply tools on absolute PATH entries; Marrow won’t install or substitute one. **Run `gq` only in trusted workspaces.** External tools can load project configuration and plugins even with `MARROW_LSP=off`. Formatting never runs on save. Editing, changing focus or opening another view cancels the request. The input, metadata and each stage’s output have a 1 MiB limit. All stages share a five-second budget. No count, selection or language server is involved.

**Jump within a symbol.** In a `.rs`, `.py`, `.pyi`, `.js`, `.jsx`, `.ts` or `.tsx` file that passes the structural checks above, pause on an identifier in Normal mode. Ctrl-N and Ctrl-P cycle forward and backward through the highlighted occurrences in this file, including the declaration. They wrap and accept counts. Ctrl-O returns after a jump. New input cancels a pending jump. In Insert, the same keys still select completions.

Marrow asks the language server for references and checks the exact identifier ranges against the [bundled grammars](src/grammars/README.md). It skips ambiguous roles such as shorthand fields, Rust macro arguments and unaliased JavaScript import specifiers. Python string contents, including interpolation, are excluded. If rust-analyzer starts reindexing, old highlights clear and jumps wait for fresh results. New input still cancels the jump. Marrow won’t guess from spelling if references are unavailable, the parse needs recovery or fewer than two verified stops remain. Blood 0.0.23 lacks server references.

In Insert, type at the end of a word or press Ctrl-Space. Up/Down or Ctrl-N/P selects without editing. Tab accepts a visible suggestion; Ctrl-E dismisses it for this word. Ctrl-Space with the menu open toggles supplied documentation. For simple calls, type over an argument placeholder and press Tab to advance. A same-file import and the completed name undo together. Nothing saves automatically.

For path suggestions in Insert, start a quoted or unquoted path with `./`, `../` or `/`. Bare paths such as `src/` and URLs do not trigger directory scans. Tab completes only the last segment; a folder keeps its trailing slash. Relative paths start beside the current file, in the launch directory for scratch, or in the verified Roam folder for a Pi draft. Scans stop at 4,096 entries, 64 matches or a cooperative 75 ms budget.

In Files (`sf`), Filesystem (`sF`), Changed Files (`sgc`) or Recent Files (`so`), clear any marks and press Ctrl-Y to insert the selected path at the original caret instead of opening the file. Pi pickers search Marrow’s project, but paths outside the attached Roam folder insert as absolute paths. Ctrl-Y in the picker never sends a draft.

Local completion looks up to 2 KiB on either side of the prefix and works without a server. Automatic language-server completion is limited to 512 KiB documents. Explicit requests use the 8 MiB synchronization limit. Completion does not execute commands or apply multi-file edits.

Press `K` for help with the symbol at the caret, or `g;` for diagnostics on the current line. Repeat the binding to focus the preview. Use `j` / `k` or Ctrl-D / Ctrl-U to scroll, and Escape to close. Counted `[d` / `]d` wrap between diagnostic positions, open details and add a Ctrl-O return point.

Inline diagnostic messages follow edits while the server catches up. Underlines and jumps require current results. New results arriving in Insert wait until you leave Insert; an empty result clears that provider’s messages. Error underlines keep the syntax foreground. Marrow retains up to 64 undo checkpoints per buffer for restoring message positions.

For `.py` and `.pyi` files up to 1 MiB, Ruff checks unsaved text after a pause outside Insert. It respects project exclusions and runs without fixes or cache writes. Ruff and `ty` findings share the diagnostics display. For an edited Angular template or TypeScript companion, Marrow can briefly start a second `ngserver` to check the focused template against a fixed set of unsaved snapshots.

When the server supplies hierarchical document symbols, the status line shows enclosing scopes as space allows. Moving the caret reuses the outline. Edits to a declaration hide its old label until a fresh outline arrives.

Rust and Python start with the bundled syntax colors. When rust-analyzer or `ty` supplies semantic tokens, Marrow overlays recognized roles such as parameters, fields and enum members for that revision. Editing immediately drops stale colors. Navigation and completion can interrupt the background request.

Servers that report background work show their active tasks, progress and details at the top right. Completed tasks briefly show a check mark. The display yields to the caret, pickers and prompts.

In Normal mode, `grn` asks for a new name. Submit the name, inspect the proposed edits, then press Enter again to apply them in memory. Escape cancels the preview. Marrow checks every target before editing any buffer. `gra` offers same-buffer text fixes only; it never runs server commands.

After a multi-file rename, use `j` / `k` and Enter to visit a buffer. Escape hides the list; `:renamereview` returns to the latest group in this session. Press `s` to save the group, or `u` to undo the rename in memory, even after saving. Earlier unsaved edits survive undo and require an individual `:w` before group save. Later edits, closing or reloading a target, or a disk conflict block group actions. Saving checks all baselines first but is atomic **per file**, not across the group. A failure stops the remaining writes and reports how many succeeded.

Marrow looks on `PATH` for `cargo` and `rust-analyzer` for Cargo projects, `ty` for Python, `typescript-language-server` for eligible JS/TS files and `ngserver` for Angular HTML. It keeps up to four language/workspace pairs warm. A sync includes up to 24 documents totaling at most 8 MiB, prioritizing the current buffer, then modified companions. A lookup can omit disk targets beyond the worker’s file, byte or undo limits.

## Git

**Share a GitHub link.** In a local file, run `:copylink` to copy a whole-file URL without a line anchor. For a line or range, select text in Visual mode, press `:`, leave the prefilled `'<,'>` in place and type `copylink`. Even a rectangular selection links **whole lines**. The live lines must match the upstream file at the same line numbers, ignoring LF versus CRLF and a final newline (1 MiB per side). Unrelated edits are fine. The selection, registers and file stay unchanged.

Marrow checks the current branch’s configured `github.com` upstream using local Git data only. It never guesses a remote, fetches or opens a browser. The URL follows the upstream **branch**, not a commit: the local ref may already be stale and later edits can shift the lines. A new key or paste while checking cancels the copy. Success silently sends OSC 5522; the terminal decides whether to accept it.

For a focused tracked UTF-8 file up to 1 MiB, Git signs compare unsaved text against the index. Use `]c` / `[c` to jump between hunks with counts and wrapping. Press `g/` to preview a hunk or `gl` for line blame; repeat to focus. The `ih` text object selects added or modified lines: try `vih`, `yih`, `dih` or `cih`. A deletion-only sign has no lines to select.

Use `gL` to see the commit message and matching historical hunk. Repeat to focus. `:blame`, `:gitblame` and `:Git blame` show attribution beside the live file, up to 4,096 lines per side. In either view, `~` inspects the first parent. Marrow follows recorded renames and shows a corresponding line only when it can map it unambiguously. Changed and inserted lines are marked uncommitted.

`sgb` lists up to 4,096 local branches. Filter and press Enter to switch. Marrow checks for unsaved buffers, staged changes, modified files and untracked paths, then verifies the selected branch still points to the displayed revision. Git runs without forcing a switch or overwriting ignored files.

`gA` stages saved changes across the selected checkout, including untracked files and deletions. It stages immediately unless the checkout contains dirty buffers, the selected scope is narrower than the checkout, or the focused file belongs to another checkout. In review, scroll with `j`/`k`, press `s` to stage or `q` to cancel. Approval covers the listed paths; Git reads their saved contents when staging. Marrow refuses conflicts, nested repositories, non-UTF-8 targets and plans above 16,384 paths.

Use `g,` to restore one hunk or `g<` to restore all hunks from the index. This edits the buffer as one undo step without saving. In a saved buffer, `g.` stages one hunk and `g>` stages the file’s hunks. Staging checks the disk and index and pauses document input during publication. Untracked and conflicted files are excluded. Unstaging is not available in this build.

Open `:gitdiff` to compare the current buffer with the index in another tab. The working side is the same editable buffer, with the same undo history. Removed rows and alignment gaps are display only. Use `--here` instead to stay in the current pane; `:q` or `:close` restores the previous view. Layout follows the available width unless you choose `--unified` or `--side-by-side`.

Use `:gitdiff --tree` for an expandable Changes sidebar beside the current file. Enter toggles a directory or opens a file. Search and yank use the visible names. `gf` reveals the compared file, expanding its parent directories. `:gitdiff --no-tree` hides the sidebar. File jumps still follow the full path order.

Use `gD` / `:gitdiffall` for a flat Changes list, including unsaved-only edits and non-ignored untracked files marked `+`. Jump with counted `]f` / `[f` even with `--no-tree`. Press Ctrl-H or Space e to focus Changes, Enter to open a selection, Ctrl-L to return to the comparison. Use `gf` in the list to reveal the compared file. Motions, Visual selection, yank and `/` / `?` / `n` / `N` operate on the displayed paths, excluding counts and markers. `:gitdiffrefresh` rescans the list. The scan computes `+added −removed` counts for up to 64 entries during its first two seconds. The open comparison updates its counts as you edit. Counts hide when space is tight.

Working review requires an existing index and regular UTF-8 files up to 1 MiB per side. It omits staged-only paths and skips missing working files that still have an open buffer. Deleted paths (`-`) show the index text read-only. Conflicts (`!`) compare Ours with a read-only working snapshot including unsaved edits. Use `:diffbase`, `:diffours` or `:difftheirs` to inspect another stage. An absent stage is labeled explicitly. These commands never resolve the conflict.

An unambiguous exact rename (`→`) compares the editable destination with the old index text until the next scan. Edited or ambiguous candidates stay separate on rescan. Pairing requires nonempty text and is bounded to 64 candidates, 16 MiB and one second. Other untracked files compare against empty text. Hunk staging and reset are unavailable for untracked files and rename comparisons.

Press `g/` in a working or deleted-file comparison to preview the current hunk. Repeat `g/` to read every row with Changes still visible. Use `j` / `k`, Ctrl-D / Ctrl-U and `gg` / `G` to move, `0` / `$` to inspect long lines, and `q` or Escape to return. If a clean working file reloads while you read, the reader keeps the original text and labels it as a snapshot.

Use `:gitdiffall --staged` to read the index against HEAD, or against an empty baseline before the first commit. This snapshot ignores working files and unsaved edits. Search, select and yank either added or removed text. Use `[c` / `]c` for hunks, `[f` / `]f` for files and `gf` or `gF` to open an existing working file in another tab, reusing any unsaved edits. Deleted paths stay deleted. Use `:gitdiffrefresh` to update the snapshot.

The same read-only controls work for historical reviews. `:gitdiffall --commit=HEAD` compares one commit with its first parent (empty for a root commit). Refresh keeps that commit pinned. `:gitdiffall --range=main..HEAD` compares the two tips directly; `--range=main...HEAD` starts at their unique merge base. Refresh resolves both range endpoints again. Use full commit IDs to keep a range fixed.

Staged review requires Git 2.36 or newer with files-backed refs. It skips unresolved entries and lists rename endpoints separately. The limit is 1 MiB per side and for `gf` targets. Scans are bounded to 8,192 paths, 32 MiB of blob reads and five seconds. The single-file `:gitdiff` command does not accept `--staged`.

## Embedded terminals

Press `mg` in Normal mode to open a project shell in the current pane. Other splits stay visible. Repeat `mg` from another pane or tab in that project to reuse the same process, including any `cd` or environment changes. Marrow starts the shell at the `:project` pin, otherwise the focused file’s nearest enclosing `.git` marker. With no focused file a visible Explorer can supply the root. Without a marker it uses the file’s directory or, for scratch, the launch directory. Escape cancels a pending open.

Use `:term` or `:terminal` for a **fresh** shell in Marrow’s launch directory, even with a project pin. `Space lg` opens a fresh LazyGit session in the effective project. Both use the current pane. LazyGit must be installed on an absolute PATH entry; `:health lazygit` checks without running it. Use `gD` for built-in Git review.

1. **Inspect.** Ctrl-\ then Ctrl-N enters read-only inspection; `i` returns to the program. Ctrl-H/J/K/L from a pane shell moves between panes. LazyGit receives those keys itself. From project shell or LazyGit inspection, `ma` / `ms` / `md` / `mf` opens a project bookmark.
2. **Switch.** In Normal mode, `:bp` / `:bn` or `[b` / `]b` cycles through documents and in-pane jobs in this tab. Ctrl-6 returns to this pane’s alternate. `:hide` reveals the parked document without stopping the job. The separate Ctrl-/ bottom shell stays outside this cycle. Ctrl-/ in pane input enters inspection; in bottom shell input it hides the shell.
3. **Close or restart.** `:bd` releases this tab’s job, stopping it only when no other tab holds it. `:stop` ends it everywhere. A successful shell exit restores the documents behind its views. LazyGit keeps its output even on success. Use `:restart` after a failure to start a new process in the original directory. For a cleanly exited LazyGit, use `Space lg` instead.

**Read and copy output.** Press Ctrl-\ then Ctrl-N, then `gg` to reach the oldest retained row or `G` to follow the tail. Search with `/` or `?`, Enter and `n` / `N`. Search is exact and case-sensitive, within one physical terminal row at a time; it doesn’t cross soft wraps. Esc or Ctrl-C cancels. Use `viw` then `y` to copy a word, `V` for lines or Ctrl-V for a rectangle. Yanks use local registers only. For example, after a pane-shell yank, Ctrl-6 can take you back to the previous file to put with `p`. A changed or evicted selection may need to be selected again. Return to a live program with `i`, `I`, `a` or `A` from Normal.

**Find a hidden job.** In a document or Normal terminal inspection, use `s` then Space or `:buffers`. Filter by name, job number (such as `#2`) or state (`hidden · running`, `failed`, `exited`). Enter shows the selected job here without starting a new process. Ctrl-O focuses an existing view, including in another tab. The tab row lists jobs alongside documents. Terminal previews show metadata only. Jobs can’t be marked, opened in a picker split or pinned to Quickfix. The bottom shell stays outside the list. In terminal inspection, `sr` resumes only an Open Buffers search.

Ctrl-\ then Ctrl-Q checks for unsaved buffers before quitting. Multiline terminal paste requires separate confirmation. Views of a job share one viewport. The outer terminal uses Blood’s `terminal` package; [embedded terminals](docs/SHELL.md) use `pty` and `vt`.

## Local agent control

For agents, the [Marrow skill](.agents/skills/marrow/SKILL.md) covers choosing the right editor, inspecting live code and leading a repository tour. To use it across projects, copy `.agents/skills/marrow/` into your agent’s skills directory.

Start `marrow --listen FILE` to let other processes running as your OS user inspect unsaved source text and guide navigation. This is **off by default**. Set `listen = true` in `$XDG_CONFIG_HOME/marrow/config.toml` (default `~/.config/marrow/config.toml`) to enable it for ordinary launches. `--no-listen` overrides the setting. No network listener, simulated keystrokes, arbitrary commands or text edits are exposed.

Use `marrow ctl list` to see instance IDs, projects and current files. Other commands prefer `--instance ID`, then `MARROW_SOCKET` (set in embedded shells), then the only live editor. An unavailable explicit target or multiple candidates is an error. Each instance has a private Unix socket under `$XDG_RUNTIME_DIR/marrow/ctl`, falling back to the Marrow state directory when no absolute runtime directory is set. Both peers check the OS user. Don't enable this if other programs running as you shouldn't see unsaved documents.

From another shell, with one listening editor:

```sh
marrow ctl context
marrow ctl navigate src/main.blood 3 1
marrow ctl vsplit src/frontend.blood 1
marrow ctl layout
printf '%s\n' '[{"path":"src/main.blood","line":3,"column":1,"description":"Start with the command line"}]' | marrow ctl quickfix set
marrow ctl quickfix inspect
```

1. `context [BUFFER]` returns live source text, mode, revision, dirty state, cursor, selection, visible logical lines for the active document and changed blocks relative to the last saved baseline, including removed text. Offsets and half-open spans use UTF-8 bytes. `layout` lists document buffers and window, tab and buffer IDs. Generated buffers and Pi drafts are not source text. Context is limited to 1 MiB per side and 100,000 lines.
2. `navigate`, `split` (below), `vsplit` (right) and `tab` take `PATH [LINE [COLUMN]]`. Coordinates are one-based lines and UTF-8 byte columns, defaulting to 1:1. Relative paths start at the **editor’s launch directory**. New opens require regular files up to 4 MiB. `focus window ID` and `focus tab ID` use layout IDs. `scroll top|center|bottom [LINE]` positions a line without moving the caret, subject to normal caret visibility and scroll margins.
3. `quickfix set` and `quickfix append` read an array like the example from stdin. Set preserves the preceding list in the tab’s normal history. Neither takes focus. Use Ctrl-Q to show the list or `]q` to step through it. `quickfix inspect` reports entries and the selected row. Open sources supply line evidence for later visits; unopened sources use coordinates only.
4. For a background tour use `quickfix create --name "Deployment pipeline"`, then `quickfix append --id ID` with the same JSON input. Use the returned list ID, not a row number. `quickfix list` reports names, IDs, counts, current status and one-based selections in the active tab. `quickfix inspect --id ID` reads a specific list. `quickfix activate --id ID [--tab TAB_ID]` makes it current without switching tabs. `quickfix rename --id ID --name NAME` keeps the ID; `quickfix delete --id ID` removes the list from every tab.
5. Inspection works during editing. Actions require an idle Normal document; a busy editor rejects the request rather than scheduling a jump. Commands print JSON on success and report errors on stderr. The encoded request limit is 256 KiB and replies are capped at 8 MiB. A timeout does not guarantee the action failed; inspect before retrying.

See the [two-instance PTY test](scripts/control-pty.py). For a file literally named `ctl`, use `marrow -- ctl`.

## Pi Roam

Pi is optional. Follow the [Roam setup](docs/roam.md) and put Node on PATH. Set `MARROW_ROAM_BRIDGE` to the absolute path of a trusted [bridge script](roam/bridge.mjs). Ordinary startup does not launch it. Use `marrow --agent` or `:pi` (Space Space p) to start or return to Pi. `:pi ID` attaches to a Roam session without sending.

Use `:pisessions` (Space Space s) to search by name, directory or ID. The initial list matches the effective folder exactly. Ctrl-F toggles all accessible local sessions. Enter rechecks the selection before attaching. Use `:piagents` (Space Space g) to choose a local agent, `:pimain` (Space Space b) to return to the main conversation, or `:pinew` (Space Space n) to start fresh in the attached folder when idle with an empty queue.

Check the selected `@name` before sending or requesting Stop. Switching neither sends nor stops work. Each conversation keeps its own draft, including edits made while waiting for a switch. Once sent to the bridge, an agent switch or new-session request cannot be recalled. Marrow blocks sends until it knows the recipient.

Use `:piprompt` (Space Space i) to focus the multiline draft below the read-only transcript. Ctrl-S or `:w` keeps text in memory. Ctrl-C or `:wq` returns to the transcript with the draft intact. Ctrl-Y sends or queues a follow-up, as does Ctrl-Enter when the terminal distinguishes it from Enter. Ctrl-G steers. Only the matching receipt clears the submitted revision. If delivery is uncertain, check Roam before resending. Marrow never retries automatically.

`:pifind` (Space Space f) searches prompts and previews the exchange. Ctrl-F includes replies in search results. `:pitools` (Space Space t) searches tool calls and outputs. Enter jumps to a result. In the transcript, Enter expands or collapses arguments or output, and `K` inspects up to 32 KiB of text. `:pithinkingview` (Space Space T) toggles thinking text supplied by Roam.

Use `:picommands` (Space Space /) for actions and Roam prompt templates. Selecting a template prepends it to the draft without sending. `:pimodel` and `:pithinking` (Space Space m/h) open the model and effort pickers. `:pimodelnext` and `:pithinkingnext` (Space Space M/H) cycle the choices. `:piname NAME` (Space Space N) renames the session. `:picompact [instructions]` (Space Space C with no instructions) asks Roam to compact the conversation. Use the matching bridge from this checkout for request IDs.

Start an empty draft with `/` and press Tab on a suggestion to insert a template or open an action. Ctrl-Y on `/model`, `/thinking`, `/resume`, `/new` or `/name` opens the corresponding control and keeps the draft. Ctrl-Y on `/compact [instructions]` requests compaction and clears the submitted draft only after a matching receipt.

Press `Space Space S` to inspect the selected Pi conversation, including its working directory, model, context, usage and queue. Repeat to refresh the snapshot. Press `q` or Ctrl-6 to return to the transcript. A `~` marks estimated context usage. If upgrading an existing bridge, rerun `node roam/setup.mjs` to link the context estimator.

In the transcript, press `gf` on a file reference, Markdown link or tool header to open the working file. Use `gF` for a specific line and display column, for example `src/main.blood:12:3`. Relative paths start in the attached Pi session’s directory, never a fallback checkout. Marrow reuses unsaved buffers and focuses an existing window or opens a tab. Web links open read-only snapshots. Return with `:pihistory live`.

In the transcript, jump to the next prompt, reply, tool output or error with `]p`, `]a`, `]t` or `]e`. Use `[` for previous and a count to skip entries. These jumps pause tail following; `G` resumes it.

With Pi attached, make a characterwise or linewise Visual selection in a document or transcript and press Space Space a. Marrow appends an editable fenced quote to the recipient’s draft as one undo step. The quote includes unsaved text, not a later read of the file. Focus and selection stay in the source. **In Normal mode, Space Space a requests Stop instead.**

If the quote would exceed the 8 KiB send limit, choose `e` for a shorter excerpt or `r` for a file-and-lines reference when offered. A reference omits unsaved changes. Escape cancels. Neither choice sends anything.

In the Pi draft, a captured quote occupies one caret stop. Press `K` on its label to inspect the captured text and `K` again to edit it. Escape leaves Insert or Visual first; Escape from Normal commits the edit as one draft undo step. Ctrl-C cancels. Clearing the body leaves an empty quote. Neither the preview nor the editor sends anything.

Marrow counts and sends the full fenced Markdown, not the label. Internal yank and put preserve the compact quote in Pi drafts. Plain buffers reject rich puts, rectangular operations cannot cross a quote, and clipboard text does not recreate a fold. The preview supports movement and paging but not `/` search.

To reuse a draft in another conversation, focus the Pi prompt and use `:pistash` (Space Space z). Marrow stores the full draft and editable quotes in the first free named register and clears the prompt in one undoable edit. If all slots are occupied, the draft stays intact. Use `s"` in the destination prompt to put the draft without sending it. Registers last only for this process.

Use `:piqueue` (Space Space u) to read, search, select and yank queued messages. Roam owns the listed steers and follow-ups; Marrow cannot withdraw or reorder them. The separate local section previews up to 512 bytes per retained draft without shortening the draft itself. Escape returns to the prompt.

With an empty prompt and no pending request, use `:pirecover` on an uncertain submission to restore it for its original recipient without sending it. On an inactive draft in this session, the command switches back to the original agent. For another session, return through `:pisessions` and, if necessary, `:piagents`.

`:piabort` requests Stop. `:piclose` detaches without stopping work. Unsent drafts and outstanding requests guard ordinary quit. `:piclose keep` detaches but retains drafts in this process; `:piclose!` abandons them.

In the Pi draft, `Space Space o` attaches a local PNG or JPEG and `Space Space v` pastes a Wayland clipboard PNG. Both require FFmpeg. Use `[i` / `]i` to navigate, `K` to enlarge and `x` to remove. **Images stay local:** Roam refuses sends containing attachments and keeps the draft. See [Pi controls and limits](docs/roam.md).

### Roam review

With Pi attached, use `Space Space r` or `:pireview` in an editing tab to pin open review threads from the attached checkout to Quickfix. `:pireview all` includes resolved threads and your own draft threads. Live updates change the count and discussion, not the pinned rows. Run the command again for a new snapshot. An empty result preserves the previous list. Refresh after reattaching.

On a review row, `:pithread` shows the latest discussion and original quote, even for an old-side thread. Scroll with `j` / `k` and close with `q`. Visits require a unique, nonblank new-side quote at the original lines, including in an unsaved buffer. No relocation, file previews, symlink traversal or batch opens. Files are limited to 4 MiB. Visits require Linux, plus procfs for unloaded files.

On a published thread, `:piask` puts a reference in the selected agent’s empty draft without sending anything. **`:pireply TEXT` saves a draft on Roam**, not in the local prompt. Review all drafts in Changes before publishing them together. `:piresolve` and `:pireopen` change the thread immediately. Marrow checks the latest watch update it has received; the bridge cannot check and change a thread atomically. If a receipt is missing, check Roam before retrying. Marrow never retries automatically. See [Review a ticket](docs/roam.md#review-a-ticket).

## History and replay

Macros retain the recorded find for `;` and `,` and the accepted query for document searches. A missing search target stops playback before the next edit. Exact, regex and fuzzy searches share a 16 MiB scan budget across playback; cached repeats cost the 16 KiB step minimum. The usual match and work limits still apply. Paging and `H`/`M`/`L` replay relative row distances at the current wrap width. Screen operators retain logical line distances and refuse a range past the document edge. A recorded `zt`, `zz` or `zb` anchors the viewport where it ran. Replay follows later movements, keeping up to 32 recent endpoints and direction changes so that stepping back after a long motion preserves the scroll.

To recover an edit from another undo branch, run `:history` in a file or scratch pane. Move with `j` / `k`, the arrows or Home / End. Each revision shows its parent and preferred redo branch. The current and saved revisions are marked. The preview shows what a visit would remove and add; on the current revision it shows the edit that created it.

Press Enter to visit the selected revision in memory. All views of the buffer update, but nothing is saved until you write. Press `q`, Escape or Ctrl-C to leave without changing the text, caret or redo branch. The preview shows excerpts of up to 256 bytes per side and can skip large changes without preventing a visit.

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
| Normal or Visual | `zt zz zb`, `z` Enter, `z. z-` | Position the caret line at the top, center or bottom with context. The last three also move to the first nonblank. |
| Normal or Visual | `H M L`, Ctrl-D/U, Ctrl-F/B | Go to a screen row or move by half or full pages. |
| Normal | `w b e ge`, `W B E gE`, `gg G`, `{ }`, `f F t T` | Navigate words, lines, paragraphs and characters. |
| Normal | `d c y`, `dd cc yy`, `D C Y`, `p P` | Combine operators and motions with counts (`2d3w`), use word objects (`ciw`) and put from the unnamed register. |
| Normal or Visual | `i` / `a` with an operator or selection | Select words, identifier parts, quoted text, paired delimiters, lines or paragraphs. For example, `di(` deletes inside parentheses. |
| Normal | `gs`, `ds`, `cs`, `ys`, `yss` | Add, delete or change surrounds. `ysiw]` wraps a word in square brackets. |
| Visual | `S` or `gs` followed by a delimiter | Surround the selection. |
| Visual | `J`, `gJ` | Join selected rows with normalized spacing or literally. After a join, `.` repeats its row count; `3.` joins three rows. |
| Normal | `i a I A o O` | Insert at the caret or a line edge, or open a line. |
| Normal | `[` Space, `]` Space | Insert blank lines above or below without entering Insert. A count such as `3]` Space is one undo step. |
| Normal | `>p`, `<p` | Indent or unindent the rows of the last change, even after moving elsewhere. A yank does not replace that change. |
| Normal | `r`, `J gJ`, `.` | Replace, join, or repeat the last edit. |
| Normal | `x` / `<Del>`, `X` | Delete one grapheme forward or backward without crossing a line break. |
| Normal | `u`, `<C-r>` | Undo/redo one edit transaction. |
| Normal | `v`, `V`, `<C-v>`, `gv` | Start a characterwise, linewise or blockwise selection, or restore the previous one. |
| Normal | `"a`, `qa`, `q`, `@a`, `@@` | Select a register, record or stop a macro, play it, or repeat playback. |
| Insert | Text, `<Enter>`, `<BS>`, `<Del>`, `<Esc>` | Type text, insert a line break, delete backward or forward (including a line break), or return to Normal. |
| Both | `<Left>` `<Right>` `<Up>` `<Down>` `<Home>` `<End>` | Move the caret. Insert can reach the boundary after a line's last grapheme. |

Token names are case-sensitive. Use `<<` to type a literal `<`; LF, CR or CRLF in the script is also an Enter key. Other Unicode scalars are replayed individually.

## Editing semantics and limits

In `.blood` files, `o`, `O` and Insert Enter indent inside brackets and after continuation operators, even in unfinished functions. Marrow uses the file’s detected indentation or four spaces if detection is inconclusive. Use `=` with a motion or Visual selection, `==` for the current line or `gg=G` for the whole file. The indentation scan is limited to 64 KiB and 128 nested frames. Reindentation ignores delimiters in strings and comments and leaves multiline string contents alone. These edits work with `MARROW_LSP=off`.

In Python files (`.py` and `.pyi`), `o`, Insert Enter and `gco` add an indentation level after recognized suite headers such as `if ready:`. `O` and `gcO` inherit the existing indentation. This is a lexical check, not a Python parser. Ambiguous input, nesting beyond 64 delimiters and documents over 64 KiB fall back to inherited whitespace. Pasting never reindents the text.

- Carets are UTF-8 byte offsets on extended-grapheme boundaries using Blood's `std.text`. Vertical motion uses std grapheme widths (at least one cell) and two-cell tab stops. The tests cover combining accents, emoji joiners, flags and a non-Latin conjunct.
- Existing LF, CRLF and final-newline bytes survive untouched unless explicitly edited. An empty buffer and the position after a final newline are editable lines. New breaks use the style of the original buffer's first LF/CRLF (LF by default); Insert text passed directly to the core normalizes its own line breaks the same way. Enter and `o` / `O` inherit whitespace; syntax-aware indentation is limited.
- Insert groups text changes until Escape or a successful explicit motion. A no-net-change group leaves history alone. Undo and redo restore the recorded caret rather than wherever the user last moved. Editing after undo keeps alternate branches. The history tree stores reversible changes without hashing the entire file on every key. The editor keeps indexed UTF-8 pieces. Edits and undo publish ordered byte and line changes for split carets, marks and redraw. Save and cold search can still export contiguous text, and projecting a caret far along one long line can still scan its prefix.
- The [pre-migration editor](https://github.com/crpier/marrow/tree/0ad1f57cc77a2e1f204c480d051a754589c9a0ff) is available in Git history for comparison. It is not a dependency or fallback.
