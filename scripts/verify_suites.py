"""Run the verifier's isolated commands with bounded concurrency and grouped logs."""

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time


def run(limit, suites):
    if limit < 1 or not suites:
        raise ValueError("expected a positive worker count and at least one suite")
    pending = iter(suites)
    running = {}
    failed = []
    try:
        while True:
            while len(running) < limit and (root := next(pending, None)) is not None:
                # Preserve the exact argv (including empty arguments) without a shell.
                argv = (root / 'argv').read_bytes().split(b'\0')[:-1]
                print(f'==> {root.name}', flush=True)
                with (root / 'output').open('wb') as log:
                    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log,
                                             stderr=subprocess.STDOUT, start_new_session=True)
                running[child] = (root, time.monotonic())
            if not running:
                break
            for child in list(running):
                status = child.poll()
                if status is None:
                    continue
                root, start = running.pop(child)
                elapsed = time.monotonic() - start
                if status:
                    failed.append(root.name)
                print(f'\n==> {root.name} ({elapsed:.2f}s, exit {status})', flush=True)
                with (root / 'output').open('rb') as log:
                    shutil.copyfileobj(log, sys.stdout.buffer)
                sys.stdout.flush()
            if running:
                time.sleep(0.025)
    finally:
        # The shell removes the fixture on exit. Stop outstanding process groups first.
        for child in running:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        for child in running:
            child.wait()
    if failed:
        print('verify: failed suites: ' + ', '.join(failed), file=sys.stderr)
        return 1
    return 0


def terminate(signum, frame):
    raise SystemExit(128 + signum)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, terminate)
    sys.exit(run(int(sys.argv[1]), [Path(arg) for arg in sys.argv[2:]]))
