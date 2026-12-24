# Interactive Marrow benchmarks

The performance target is for Marrow to respond faster, sustain more edits per second, and use less CPU and memory than Rust Den on matched work. These are end-to-end comparisons of the supplied executables, not a language benchmark or evidence of full feature parity.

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
