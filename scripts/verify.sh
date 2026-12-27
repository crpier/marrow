#!/usr/bin/env bash
# Verify Marrow; the Rust binary is only used when explicitly supplied.
set -euo pipefail

usage() {
    printf 'Usage: %s [--rust-binary FILE]\n' "${0##*/}"
    printf 'Set MARROW_VERIFY_JOBS to 1–32 external workers (default: 4; 1 streams serially).\n'
    printf 'Set BLOOD to select the Blood compiler (default: ~/.blood/bin/blood or PATH).\n'
    printf 'Git, ripgrep (rg), Node (node), Python 3 and uv are required on PATH.\n'
    printf 'Python suites with dependencies reuse the uv cache; UV_OFFLINE=1 disables downloads.\n'
}

rust_binary=
case $# in
    0) ;;
    1) if [[ $1 == --help || $1 == -h ]]; then usage; exit 0; fi
       usage >&2; exit 2 ;;
    2) if [[ $1 != --rust-binary || ! -f $2 || ! -x $2 ]]; then
           printf 'verify: --rust-binary requires an executable file\n' >&2
           usage >&2; exit 2
       fi
       rust_binary=$2
       if [[ $rust_binary != /* ]]; then rust_binary="$PWD/$rust_binary"; fi ;;
    *) usage >&2; exit 2 ;;
esac

jobs=${MARROW_VERIFY_JOBS-4}
if [[ ! $jobs =~ ^([1-9]|[12][0-9]|3[0-2])$ ]]; then
    printf 'verify: MARROW_VERIFY_JOBS must be an integer from 1 to 32\n' >&2
    exit 2
fi

find_tool() {
    local tool
    if ! tool=$(type -P -- "$1") || [[ ! -f $tool || ! -x $tool ]]; then
        printf 'verify: required executable not found: %s\n' "$1" >&2
        return 1
    fi
    if [[ $tool != /* ]]; then tool="$PWD/$tool"; fi
    printf '%s\n' "$tool"
}

if [[ -n ${BLOOD:-} ]]; then
    blood=$(find_tool "$BLOOD")
elif [[ -x ${HOME:-}/.blood/bin/blood ]]; then
    blood="$HOME/.blood/bin/blood"
else
    blood=$(find_tool blood)
fi
git=$(find_tool git)
rg=$(find_tool rg)
python=$(find_tool python3)
uv=$(find_tool uv)
# Resolve tool caches before changing directory or replacing HOME and XDG.
# Blood 0.0.23 stores the checked workspace and locked packages together.
blood_cache=${BLOOD_CACHE_DIR:-${XDG_CACHE_HOME:-${HOME:-}/.cache}/blood}
if [[ $blood_cache != /* ]]; then blood_cache="$PWD/$blood_cache"; fi
uv_cache=$(UV_NO_CACHE=0 "$uv" --no-config cache dir)
if [[ $uv_cache != /* ]]; then uv_cache="$PWD/$uv_cache"; fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
# The launcher cannot find the user's other toolchains under an isolated HOME.
pin=$(sed -nE 's/^[[:space:]]*toolchain: "([0-9.]+)"$/\1/p' workspace.blood)
if [[ $blood -ef ${HOME:-}/.blood/bin/blood && -x ${HOME:-}/.blood/toolchains/v$pin/blood ]]; then
    blood="$HOME/.blood/toolchains/v$pin/blood"
fi
actual=$(BLOOD_TOOLCHAIN=local "$blood" --version)
if [[ $actual != "blood $pin" && $actual != "blood $pin "* ]]; then
    printf 'verify: set BLOOD to the Blood %s executable\n' "$pin" >&2
    exit 1
fi
run() {
    printf '\n==>'
    printf ' %q' "$@"
    printf '\n'
    "$@"
}

run "$blood" check
printf '\n==> %q lint --frozen --json\n' "$blood"
# Blood lint exits 1 for warnings. Allow only Marrow's known unwired exports;
# do not mask compiler/linter failures.
"$python" - "$blood" <<'PY'
import json
import subprocess
import sys

result = subprocess.run([sys.argv[1], "lint", "--frozen", "--json"], stdout=subprocess.PIPE, text=True)
try:
    report = json.loads(result.stdout)
    findings = report["findings"]
    warnings = [f for f in findings if f["severity"] == "warning"]
    if (report["count"] != len(findings) or report["warnings"] != len(warnings)
            or report["advice"] != len(findings) - len(warnings)
            or any(f["severity"] not in ("warning", "advice") for f in findings)
            or any(d["stage"] != "lint" or d["severity"] not in ("Warning", "Advice")
                   for d in report.get("diagnostics", []))
            or result.returncode != int(bool(warnings))):
        raise ValueError("unexpected lint diagnostics or exit status")
    for f in findings:
        print(f'{f["def_name"]}: {f["severity"]} [{f["rule"]}]: {f["message"]}')
    if any(f["rule"] != "unwired_export" or not f["def_name"].startswith("marrow.") for f in warnings):
        sys.exit(1)
except (ValueError, KeyError, TypeError) as error:
    sys.exit(f"verify: Blood lint failed (exit {result.returncode}): {error}\n{result.stdout[:2000]}")
if warnings:
    print(f"verify: {len(warnings)} Marrow unwired_export warning(s) are advisory")
PY
# Tests and Python suites each inherit disposable user directories and no host
# terminal, editor, Git, or agent settings.
fixture=$(mktemp -d "${TMPDIR:-/tmp}/marrow-blood-verify.XXXXXXXX")
trap 'rm -rf -- "$fixture"' EXIT
system_path=$(getconf PATH)
suites=()
queue_external=false
run_isolated() {
    local root="$fixture/$1" path=$2
    shift 2
    mkdir -m 700 -p -- "$root/home" "$root/runtime" "$root/tmp"
    local -a command=(env -i PATH="$path" LANG=C.UTF-8 HOME="$root/home" \
        XDG_CONFIG_HOME="$root/config" XDG_CONFIG_DIRS="$root/config" \
        XDG_STATE_HOME="$root/state" XDG_DATA_HOME="$root/data" XDG_DATA_DIRS="$root/data" \
        XDG_CACHE_HOME="$root/cache" XDG_RUNTIME_DIR="$root/runtime" TMPDIR="$root/tmp" \
        GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CEILING_DIRECTORIES="$root" MARROW_SPELL=off \
        "$@")
    if [[ $queue_external == false ]]; then
        run "${command[@]}"
    else
        printf '%s\0' "${command[@]}" > "$root/argv"
        suites+=("$root")
    fi
}

# Blood tests use real project tools and other tools on PATH, such as Node.
run_isolated blood-test "$PATH" env BLOOD_CACHE_DIR="$blood_cache" "$blood" test --frozen
mkdir -p .blood
run "$blood" build --frozen -o .blood/marrow

# Pass only the resolved project tools to the picker PTY's clean PATH, not
# their whole directories (e.g. Homebrew or a user-specific install). Create
# links after the builds in case TMPDIR is inside the package being scanned.
mkdir -- "$fixture/project-tools"
ln -s -- "$git" "$fixture/project-tools/git"
ln -s -- "$rg" "$fixture/project-tools/rg"
picker_path="$fixture/project-tools:$system_path"

# Only independent external checks can overlap. Keep serial mode streaming.
if [[ $jobs != 1 ]]; then queue_external=true; fi
run_python_script_on_path() {
    local path=$1 script=$2
    shift 2
    run_isolated "${script%.py}" "$path" env \
        PYTHONDONTWRITEBYTECODE=1 UV_CACHE_DIR="$uv_cache" \
        UV_OFFLINE="${UV_OFFLINE:-0}" UV_NO_CACHE="${UV_NO_CACHE:-0}" \
        "$uv" run --no-project --no-config --no-python-downloads --python "$python" \
        "scripts/$script" "$@"
}
run_python_script() {
    run_python_script_on_path "$system_path" "$@"
}
run_python_script lsp-pty.py .blood/marrow
run_python_script completion-pty.py .blood/marrow
run_python_script refactor-pty.py .blood/marrow

# The dedicated LSP PTY supplies its own private PATH. Other PTYs exercise
# unrelated workflows, some with their own clean environment, so disable LSP
# in the launcher rather than relying on a variable surviving those harnesses.
without_lsp="$fixture/marrow-without-lsp"
ln -s -- "$PWD/.blood/marrow" "$without_lsp.marrow"
printf '%s\n' '#!/bin/sh' 'export MARROW_LSP=off MARROW_SPELL="${MARROW_SPELL:-off}"' 'exec "$0.marrow" "$@"' > "$without_lsp"
chmod +x -- "$without_lsp"
run_python_script interactive-pty.py "$without_lsp"
run_python_script clipboard-pty.py "$without_lsp"
run_isolated structural-pty "$system_path" "$python" -B scripts/structural-pty.py "$without_lsp"
run_python_script refused-change-pty.py "$without_lsp"
run_python_script prompt-pty.py "$without_lsp"
run_python_script search-pty.py "$without_lsp"
run_python_script shell-pty.py "$without_lsp"
run_python_script history-pty.py "$without_lsp"
run_python_script windows-pty.py "$without_lsp"
run_python_script control-pty.py "$without_lsp"
run_python_script_on_path "$picker_path" wrap-pty.py "$without_lsp"
run_python_script markdown-pty.py "$without_lsp"
run_python_script follow-pty.py "$without_lsp"
# The Pi test supplies its own offline node double and absolute bridge override.
UV_OFFLINE=1 run_python_script pi-pty.py "$PWD/.blood/marrow"
UV_OFFLINE=1 run_python_script_on_path "$picker_path" path-pty.py "$PWD/.blood/marrow"
# This suite supplies only its fake curl (and tripwires) on the child's PATH.
run_python_script web-pty.py "$PWD/.blood/marrow"
run_python_script navigation-pty.py "$without_lsp"
run_python_script_on_path "$picker_path" picker-pty.py "$without_lsp"
# Explorer isolates the child PATH further and never runs the system gio.
UV_OFFLINE=1 run_python_script_on_path "$picker_path" explorer-pty.py "$without_lsp"
UV_OFFLINE=1 run_python_script_on_path "$picker_path" quickfix-pty.py "$without_lsp"
UV_OFFLINE=1 run_python_script_on_path "$picker_path" highlights-pty.py "$without_lsp"
run_python_script_on_path "$picker_path" git-pty.py "$without_lsp"
run_python_script_on_path "$picker_path" git-diff-pty.py "$without_lsp"
run_python_script_on_path "$picker_path" git-staged-pty.py "$without_lsp"

# Check benchmark correctness oracles, never gate on live timing or resource usage.
for script in scripts/benchmark_tests.py scripts/benchmark_*_tests.py; do
    [[ -f $script ]] || continue
    case ${script##*/} in
        benchmark_compare_tests.py)
            # Keep the script directory on sys.path for its local stdlib-only import.
            run_isolated benchmark_compare_tests "$system_path" "$python" -B "$script" ;;
        benchmark_tests.py|benchmark_workflows_tests.py)
            run_python_script "${script##*/}" ;;
        *)
            if grep -Fqx '# /// script' "$script"; then
                run_python_script "${script##*/}"
            fi ;;
    esac
done

if [[ -n $rust_binary ]]; then
    run_isolated parity-pty "$system_path" "$python" scripts/parity-pty.py \
        --rust-binary "$rust_binary" --blood-binary "$without_lsp"
fi
if [[ $queue_external == true ]]; then
    "$python" -B scripts/verify_suites.py "$jobs" "${suites[@]}"
fi
printf '\nBlood Marrow verification passed.\n'
