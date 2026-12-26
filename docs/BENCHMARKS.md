# Interactive Marrow benchmarks

The performance target is for Marrow to respond faster, sustain more edits per second, and use less CPU and memory than Rust Den on matched work. These are end-to-end comparisons of the supplied executables, not a language benchmark or evidence of full feature parity.

## Post-migration audit, Linux

Blood `2d257810acd4` (commit `37a873f`) vs archived Rust `44b308244468`, pinned to CPUs 4, 6, 8 and 10. Eleven alternating pairs per case after warm-up, one 24-edit batch run and one paced run (batch 1) for the basic fixtures, plus workflows and large files. The unchanged 5% rule passed 76 of 78 workload/metric combinations. Basic, paced and large-file audits passed. The workflow audit **did not pass**. Local reports: `.blood/{basic,paced,workflows,files,interior}.json`.

| Workload and measure | Rust | Blood |
| --- | ---: | ---: |
| 1 MiB plain, paced edits/s | 1,193 | 5,101 |
| 1 MiB plain, paced key p95 | 0.188 ms | 0.042 ms |
| 48 KiB Unicode, paced key p95 | 0.153 ms | 0.056 ms |
| 48 KiB Lua, first frame | 2.273 ms | 3.259 ms |
| 48 KiB Lua, first styled keyword | 10.357 ms | 3.259 ms |
| 48 KiB Lua, reopen | 3.055 ms | 3.785 ms |
| 64 MiB plain, save | 198.99 ms | 104.11 ms |
| 64 MiB plain, peak RSS | 253,220 KiB | 145,048 KiB |
| 64 MiB interior insertion, growing key p95 | 0.518 ms | 0.109 ms |

Only Lua first frame and reopen regressed. First styled keyword and the separate interior insertion diagnostic are not in the 78 audited metrics. Reopened undo restored all tested files, including warm-ups. PTY times are not display latency. In an additional instrumented Blood run, all 16 Lua open/reopen observations had a 4,095-byte first large read. A median 2,043 more bytes were already waiting while processing that chunk took about 1.31 ms in the Python reader. This can delay the next timestamp. Do not subtract it from the official results or trade away first-frame syntax to improve that number.

**Before/after, not Rust parity.** The first Blood build with the Pi fixes (`2ebc48eed615`) regressed on Lua and on reopening 1 MiB after 31 edits. A separate 25-pair repeat confirmed those misses. We then avoided repeated row lookups when sampling indent guides and lowered the threshold for concurrent startup work from 8 to 1 MiB. In 21 paired workflow runs against that earlier Blood build (`.blood/before-after.json`, previous Blood in the Rust slot), 1 MiB reopen improved 16.1% after 31 edits and 15.3% after 192 edits, clearing 5% in every pair. Lua edit throughput improved 15.2% and CPU time fell 9.1%; Lua startup and reopen were near ties. These compare the combined changes, not their individual contributions.

### Lua startup investigation, Linux

**Keep first-frame highlighting.** On the same releases and CPU set, Blood delivered a styled Lua frame to the PTY sooner than Rust delivered its unstyled frame at the median. The historical reader includes Python screen emulation *between* reads, which disproportionately affects the larger first frame. This explains the direction change without subtracting any estimated overhead. It does not change the audit above. A separate 25-pair rerun with the original workflow still gave a startup near tie (Rust 4.369 vs Blood 4.320 ms) and a reopen regression (3.459 vs 4.283 ms).

[Startup probe](../scripts/benchmark_startup.py), 49,235-byte workflow fixture, 104×24, warm caches, fresh processes, one warm-up pair then 25 alternating measured pairs. Milliseconds, median / nearest-rank p95. The reopen tail was worse for Blood; with only 25 observations the p95 is the second slowest sample.

| PTY receipt milestone | Rust | Blood |
| --- | ---: | ---: |
| First document frame | 2.928 / 4.833 | 2.592 / 4.436 |
| First distinguishable `local` keyword | 11.321 / 16.405 | 2.592 / 4.436 |
| Launch to first visible `rX` replacement | 9.814 / 15.223 | 2.827 / 5.261 |
| Sending `rX` to that replacement | 6.719 / 11.293 | 0.365 / 0.625 |
| Reopen after saved workflow | 3.270 / 5.570 | 2.838 / 6.096 |

The probe timestamps raw reads and replays them through the screen oracle afterwards. It checks document rows, cursor, status and source-cell colors. A separate process receives `rX` at the cursor positioning/show sequence (opposite orders in these releases); replay must find a ready frame before input and a dirty Normal frame with the replacement after it. This measures a two-key command, not steady-state typing. Undo and file bytes are checked. Reopen uses the original workflow's saved edits, readiness predicate, undo and resave checks. Read boundaries may split or combine frames; the timestamps include process launch, scheduling and PTY transport, not terminal rendering. In private Ghostty recordings at 40 fps both first sampled file frames were styled; 25 ms sampling cannot resolve these differences.

1. **Output.** Median bytes / SGR sequences through first paint: Rust 4,609 / 91, Blood 6,018 / 232. Through first styling: Rust 10,465 / 280, Blood unchanged. A 4,095-byte read preceded first paint in 11/25 Rust and 24/25 Blood launches.
2. **Reader control.** In a separate 19-round experiment on CPUs 12–15, feeding the partial 4,095-byte Blood chunk to pyte took a median 1.478 ms on open and 1.453 ms on reopen. Draining immediately available chunks before emulation moved Blood's open/reopen medians from 4.181/4.451 to 2.832/2.958 ms; Rust went from 4.027/3.732 to 3.052/3.501 ms. The byte-identical `.txt` Blood control changed by under 0.03 ms. Draining can coalesce distinct frames; this is a control, not the probe or a new scoring rule.
3. **Editor work.** Temporary monotonic markers in a separate Blood release build (19 rounds, CPUs 12–15) put main entry to first terminal show completion at 870 µs open, 1,088 µs reopen. Initial syntax refresh took 16 µs for the visible prefix; the resumed cursor required a full refresh taking 222 µs. History took 10/73 µs, terminal encoding 24/23 µs. These are real costs, measured separately from the unmodified binaries. The markers were removed.

**Breadth check.** Seven pairs per cell, first-frame / launch-to-edit medians in ms (Rust → Blood). These synthetic fixtures vary in structure and syntax density; only Lua 48 KiB is the original workflow. The isolated tool path can trigger missing-server notices on the right in Rust. This is not a ranking of language implementations.

| Source | 8 KiB | 48 KiB | 256 KiB |
| --- | --- | --- | --- |
| Lua | 2.65/8.88 → 2.29/2.58 | 2.80/9.42 → 2.50/2.73 | 2.99/9.57 → 2.78/4.27 |
| Blood | 2.69/8.91 → 2.28/2.51 | 2.76/8.90 → 2.42/2.86 | 2.91/8.96 → 2.70/4.57 |
| Rust | 2.66/9.36 → 2.31/2.46 | 2.69/9.38 → 2.44/2.98 | 2.80/9.47 → 2.57/4.57 |
| Python | 2.68/9.56 → 2.38/2.52 | 2.76/9.32 → 2.43/2.97 | 2.96/9.75 → 2.74/4.51 |
| TypeScript | 2.74/9.33 → 2.39/2.52 | 2.71/9.42 → 2.42/3.08 | 2.97/9.64 → 2.73/5.11 |
| Markdown | 3.00/10.35 → 2.42/2.59 | 2.98/9.26 → 2.46/2.60 | 3.01/9.17 → 2.70/3.50 |
| Plain text | 2.69/8.81 → 2.27/2.24 | 2.61/8.68 → 2.24/2.22 | 2.81/8.78 → 2.45/2.45 |

Blood's first frame passed the color probe on all 126 syntax-bearing samples. Rust did not show the selected contrast within the capture window for Blood sources, Python 48/256 KiB or Lua 256 KiB. Missing contrast is not a latency or proof that no styling occurred. Plain text has no color probe. The JSON includes fixture and binary fingerprints, per-read timestamps and byte counts, individual observations and medians; `null` means unavailable, including incomplete sets.

```sh
taskset -c 4,6,8,10 uv run --no-project scripts/benchmark_startup.py \
  --rust-binary "$R" --blood-binary "$B" --settle-ms 125 --repeats 25 --output .blood/raw.json
taskset -c 4,6,8,10 uv run --no-project scripts/benchmark_startup.py \
  --rust-binary "$R" --blood-binary "$B" --settle-ms 125 --repeats 7 --output .blood/matrix.json \
  --language lua --language py --language blood --language ts --language md --language rs --language txt \
  --kib 8 --kib 48 --kib 256
```

## Explicit visibility, Linux, 2026-12-26

Release `75f6f8ec1cf1` vs Rust `44b308244468`: seven pairs passed all basic metrics except 1 MiB startup (7.184 vs 6.617 ms). A 21-pair repeat of that case passed all seven metrics. Median startup was 4.595 vs 5.494 ms, with a margin of at least 5% in 17 pairs. Reports: `.blood/comparison-explicit.json` and `.blood/comparison-explicit-21.json`. These measurements cover basic editing and saving only.

## Blood architecture changes, Linux, 2026-12-26

Release `78ced4f15885` vs Rust `44b308244468`: seven pairs passed the basic audit. Lua startup (5.071 vs 5.239 ms) and 8 MiB save (31.94 vs 32.87 ms) fell short of the 5% margin. Separate 21-pair reruns of those two cases passed all metrics. Lua startup took 4.556 vs 5.853 ms (16/21 wins), and 8 MiB save took 29.92 vs 38.86 ms (17/21 wins). Local reports: `.blood/{comparison,workflows,files}-worker.json` and `.blood/{workflows,files}-worker-21.json`. These comparisons measure the two editors; they cannot isolate the effect of this refactor.

Release `d0d69c63790f` vs Rust `44b308244468`: seven pairs passed all metrics except startup consistency for Lua and 64 MiB. Both cases passed every metric in separate 21-pair runs. Lua startup was 3.865 ms vs 4.622 ms (11/21 wins, a narrow majority); 64 MiB startup was 51.06 ms vs 55.07 ms (19/21 wins). Reports: `.blood/{comparison,workflows,files}-visits.json` and `.blood/{workflows,files}-visits-21.json`. These measurements do not compare successive Blood builds.

After the private ownership changes, release `204bc7e2c311` passed every basic, workflow and large-file metric against Rust `44b308244468` in seven alternating pairs after warm-up. Local reports: `.blood/{comparison,workflows,files}-ownership.json`. These runs compare with Rust; they do not isolate the cost of the ownership changes relative to the preceding Blood release.

Release `075fee1b4795` vs Rust `44b308244468`: seven alternating pairs passed the basic and large-file audits. The workflow audit missed only Lua startup (6.099 vs 6.096 ms). A separate 21-pair Lua sample selected after that result passed all metrics; startup was 5.141 vs 5.508 ms, with 11/21 pairs clearing the 5% margin. Local reports: `.blood/{comparison,workflows,files}-depth.json` and `.blood/lua-depth-rust-21.json`.

Against the prior Blood release `5f73d7ad11ad`, an unrestricted 21-pair Lua run flagged slower editing throughput (22,220 vs 30,500 edits/s), key p95, CPU and save. To check repeatability on this hybrid CPU, two more runs used CPUs 4, 6, 8 and 10 with 31 pairs each, exchanging binary slots in the second run. Editing throughput differed by less than 1% in both. The first pinned run flagged slower reopen (5.009 vs 4.736 ms); the second measured 4.633 vs 4.773 ms. These measurements do not establish a consistent speed change. In `.blood/lua-depth-previous-blood-21.json` and `.blood/lua-depth-pinned-forward.json` the Rust slot contains the prior Blood release; in `.blood/lua-depth-pinned-reverse.json` it contains the new release.

## Linux migration check, 2026-12-25

### Final reader and parser build

Blood `5f73d7ad11ad` passed the seven-pair basic and workflow audits against Rust `44b308244468`. The combined large-file audit passed all 8 MiB metrics but **missed 64 MiB startup repeatability**. Blood opened in 50.41 ms versus 54.65 ms at the median; only three of seven pairs cleared the 5% margin. The separate 64 MiB growing insertion test measured p95 of 0.199 ms versus 0.622 ms. Local reports: `.blood/{comparison,workflows,files,interior}-cells.json`.

A separate 21-pair run of `plain-64m` on the same binaries passed every audited metric (`.blood/files-64m-cells-21.json`). Startup was a narrow win: 49.78 vs 52.59 ms, with 12 of 21 pairs clearing the margin. Save took 101.7 vs 190.2 ms and reopen took 50.7 vs 81.13 ms. All reopened undo checks passed, including warm-ups. The extended sample was selected after seeing the seven-pair result.

### Earlier builds

Seven alternating pairs after warm-up, Rust `44b308244468` and Blood `991d1b7a27ef` (release executable SHA-256 prefixes). The basic and workflow reports passed `benchmark_compare.py`. Lua reopen took 4.21 ms in Blood and 5.37 ms in Rust after switching initial syntax highlighting to a single pass over text pieces. An earlier Blood build took 4.71 ms against Rust's 4.02 ms; the baseline also varied between runs. Reopened undo restored all tested files, including warm-ups.

The large-file report **did not pass validation**: the first measured Rust 8 MiB trial reported a decreasing Linux `VmHWM`. Keep the raw samples. Median quit times were higher in Blood: 36.14 vs 25.61 ms at 8 MiB and 40.40 vs 31.43 ms at 64 MiB. In the separate 64 MiB interior insertion test, growing-edit p95 was 0.110 ms in Blood and 0.634 ms in Rust. Local reports are `.blood/{comparison,workflows,files,interior}-scan.json`.

### Follow-up measurements

Large-file schema 2 uses the maximum of the three raw Linux `VmHWM` samples, matching the basic benchmark's approach to approximate kernel counters. The [auditor](../scripts/benchmark_compare.py) recomputes that maximum, reports how often readings decreased and treats any missing checkpoint as unavailable. Schema 1 retains the original monotonicity check. The old reports above remain rejected. Quit latency is reported separately from the audited metrics.

On the same Linux machine, overlapping independent durable command, navigation and usage writes brought Blood quit medians down to 26.13 and 29.47 ms for 8 and 64 MiB (`7082bfb706b0`, `.blood/files-flush-v2.json`). Lua startup regressed in that build: 3.91 ms vs 3.63 ms. The next build (`36cb4f60c4f8`) highlighted the visible prefix on first paint and rebuilt the full syntax cache on the next refresh. Basic and workflow audits passed, including Lua startup (3.72 vs 4.40 ms) and reopen (3.59 vs 6.08 ms). The 64 MiB startup and reopen results were near ties, so **the large-file audit did not pass**. All reopened undo checks passed. The auditor flagged one decreasing Rust 8 MiB sample sequence. Local reports: `.blood/{comparison,workflows,files}-first.json`, seven measured pairs each.

Large startup files now build the text index, hash the saved bytes and validate a candidate undo tree concurrently. Only a matching digest and stable file can publish restored history. This reduced median 64 MiB reopen to 49.65 ms versus Rust's 82.52 ms (`0a5bcb6764ff`, `.blood/files-replay.json`). That audit still missed 8 MiB peak RSS and 64 MiB startup.

Streaming the editor's pieces directly to the atomic save file removed the extra contiguous snapshot. On Linux, Blood `863d97f8259c` passed the basic, workflow and large-file audits against Rust `44b308244468` (seven measured pairs each, `.blood/{comparison,workflows,files}-stream.json`). At 64 MiB, Blood vs Rust medians were 49.87 vs 53.24 ms startup, 49.93 vs 83.19 ms reopen and 102.9 vs 191.2 ms save. Peak RSS fell by 24.1% at 8 MiB and 39.5% at 64 MiB relative to Rust. Both startup wins met the margin in only four of seven pairs. All reopened undo checks passed including warmups. The auditor reported one decreasing Rust 8 MiB `VmHWM` sequence and used the maximum observed value.

## Historical reference

Marrow builds and runs without Rust. To reproduce a paired comparison, supply a previously built Rust release or separately build the [archived source](https://github.com/crpier/marrow/blob/0ad1f57cc77a2e1f204c480d051a754589c9a0ff/README.md#run-the-prototype). Only that historical build requires Rust and Zig 0.15.2. With those tools installed and the original revision available locally, run from the root of this repository:

```sh
reference=$(mktemp -d)
git archive 0ad1f57cc77a2e1f204c480d051a754589c9a0ff | tar -x -C "$reference"
(cd "$reference" && cargo build --locked --release --bin den)
export RUST_DEN="$reference/target/release/den"
./scripts/verify.sh --rust-binary "$RUST_DEN"
```

The optional flag adds the differential PTY suite; no Rust toolchain is invoked by the verifier. Keep the executable outside the Blood package and record both hashes with the results.

## Reproduce

From the repository root, use already-built release binaries. The harness never builds either editor. It uses Python 3.10+ and the same pinned `pyte` and `wcwidth` dependencies as the interactive tests. For an offline run, populate the uv cache in advance or use a Python environment with those dependencies installed.

```sh
export UV_OFFLINE=1
uv run --no-project --no-config --no-python-downloads scripts/benchmark_tests.py
uv run --no-project --no-config --no-python-downloads scripts/benchmark.py \
  --rust-binary "$RUST_DEN" --blood-binary .blood/marrow-release \
  --repeats 5 --output /tmp/marrow-blood-baseline.json
```

Omit `--rust-binary` to run Blood alone. `--case plain-48k`, `--case plain-1m`, and `--case unicode-48k` select cases; repeat the flag to combine them. `--batch-size 1` requires a visible checkpoint after every throughput edit instead of every 24 edits; report the batch size when comparing runs. `--timeout` caps each editor process's observation time (default 30 seconds). An invalid frame, failed byte comparison, unclean quit, or timeout fails the run rather than silently dropping a sample.

Each trial gets a fresh disposable working directory, HOME, XDG directories, and an empty tool `PATH`. It opens only local `.txt` fixtures outside a checkout, with no configured tools, language server, or network feature invoked. On Linux, to additionally disable network access at the OS level, prefix the benchmark command with `bwrap --unshare-net --dev-bind / / --`. This is a network namespace, not filesystem sandboxing. The baseline and paced comparison below used it.

## Workload and measurements

All sessions use a 104×24 POSIX PTY. The three deterministic LF fixtures are a 49,193-byte plain file (911 lines), a 1,048,625-byte plain file (19,419 lines), and a 49,168-byte UTF-8 file (806 lines) containing wide CJK characters, emoji, precomposed accents, and combining marks. Line IDs distinguish neighboring rows; no line wraps during the workload.

- **Startup (ms):** from immediately before process launch to receipt of the initial document rows, file and Normal status, and visible document caret, with raw input and the alternate screen active. The next step verifies that the editor accepts input at that point. This is warm-cache startup in a fresh session, not a cold boot or completion readiness.
- **Key latency (ms):** jump to the middle of the file, enter Insert, and type 32 keys individually, including non-ASCII scalars and a wide CJK key in the Unicode case. Each key is sent only after the previous visible checkpoint. Its timestamp runs from the write attempt to receipt of PTY output confirming the newly changed document row and caret column. Neither a status update nor text already on screen can satisfy the checkpoint by itself. Report the pooled median and nearest-rank p95 (160 keys per case/editor at five repeats).
- **Editing throughput (ops/s):** outside the timed interval, leave Insert and yank the first inserted grapheme. Then send 192 `j0P` operations: each moves to the start of the next row and puts the yanked grapheme. Send 24 operations at a time by default and wait until the exact edited row and caret at the end of the batch are visible before sending the next. Time from the first burst write to the last observed edit, including intermediate PTY draining, emulation, and input pacing. This permits coalescing intermediate frames; it is not the number of frames per second or pure buffer-edit throughput. `--batch-size 1` verifies every edited row is presented to the PTY, though motion-only paints inside an operation can still differ.
- **Save and quit (ms):** separate from throughput. Save runs from `:w` to the clean document frame. Quit runs from `:q` to PTY hangup, with alternate-screen teardown and successful exit checked separately. Compare the entire file to independently constructed bytes both before quit and after exit; screen success alone cannot hide a missed edit, dupe, stale save, or Unicode normalization.
- **Resources:** user + system CPU in milliseconds from POSIX `wait4`, for the entire editor lifetime (startup through quit), not for Python. Peak RSS is the maximum of the live editor's Linux `VmHWM` in KiB sampled after startup, latency, throughput, and save. This captures the high-water mark through the sampled save checkpoint, not a possible new peak during shutdown. It excludes Python's pre-exec high-water mark and is `null` where `/proc` does not expose it.

Run one excluded warmup per case and binary, then alternate which editor goes first in each repeat. JSON includes warmup and measured rounds in order, raw key and burst times, PTY bytes read during the edit interval, resource samples, fixture and executable fingerprints, and environment metadata. Apart from the pooled key-latency statistics, summary values are medians across measured sessions. The observer timestamps PTY receipt before decoding the matching chunk; earlier decoding and backpressure can affect results, especially when an editor writes many frames. This does not measure when Ghostty displays pixels. Plain text avoids language-specific features, but terminal repaint/coalescing, runtime threads, history, file checks, save implementations, and other background work are not necessarily equivalent.

## Local baseline — 2026-12-23

Intel Core i7-14700F, Linux x86-64, Python 3.15.0. Supplied Rust release and Blood 0.0.20 release; neither rebuilt. Five measured trials after one warmup per case/editor, 36 verified sessions in total. Full raw results: `/tmp/den-blood-baseline.json`.

| Fixture | Editor | Startup (ms) | Key p50 / p95 (ms) | Edit (ops/s) | Save (ms) | Quit (ms) | CPU (ms) | Peak RSS (KiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plain 48 KiB | Rust | 5.217 | 0.242 / 0.468 | 920.4 | 1.514 | 6.225 | 129.832 | 14,600 |
| Plain 48 KiB | Blood | 3.070 | 0.122 / 0.200 | 11,771.2 | 1.180 | 0.289 | 20.492 | 4,932 |
| Plain 1 MiB | Rust | 6.842 | 0.258 / 0.467 | 966.4 | 4.549 | 6.633 | 136.058 | 17,624 |
| Plain 1 MiB | Blood | 4.722 | 0.405 / 0.768 | 661.2 | 8.877 | 0.639 | 315.421 | 11,476 |
| Unicode 48 KiB | Rust | 5.599 | 0.208 / 0.399 | 895.6 | 1.280 | 5.866 | 131.250 | 14,748 |
| Unicode 48 KiB | Blood | 2.730 | 0.108 / 0.160 | 11,140.1 | 1.142 | 0.315 | 21.077 | 5,068 |

- **Small-file burst rates largely reflect repaint work.** For the plain 48 KiB scenario the harness read 391,554 bytes from Rust and 3,031 from Blood during the edit interval. The [Blood frontend](../src/frontend.blood) can handle multiple input events before presenting a frame. In a separate five-repeat plain 48 KiB comparison with `--batch-size 1`, the median was 788.7 Rust vs. 2,453.2 Blood ops/s and edit output was 391,554 vs. 48,215 bytes. Blood still led, but by 3.1× rather than 12.8×. Raw paced results: `/tmp/den-blood-paced.json`.
- **The 1 MiB case misses the performance target.** Blood used less resident memory and reached its first frame sooner, but its median throughput was 32% lower, its key p95 and save time rose, and it used 2.3× the whole-session CPU. Blood emitted about as few edit-phase PTY bytes as in its plain 48 KiB case (2,994 vs. 3,031), so its loss with file size is not explained by more PTY output. [Blood's splice](../src/editor.blood) constructs a fresh string from the prefix, edit, and suffix for each change. That is a concrete size-dependent cost to profile first, not proof that it dominates over layout, history, or save work.
