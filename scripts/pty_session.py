"""Drive Marrow from a controlling PTY without third-party Python packages."""

import errno
import fcntl
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import sys
import termios
import time


class Session:
    def __init__(self, binary, cwd, path, env):
        self.master, self.slave = os.openpty()
        self.output = bytearray()

        def controlling_terminal():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        argv = [str(Path(binary).resolve()), str(path)]
        if sys.platform == "darwin":
            # Darwin revokes the slave when the controlling session leader
            # exits. A supervisor checks the attributes before that happens.
            argv = [sys.executable, str(Path(__file__).resolve()), *argv]
        try:
            self.original = termios.tcgetattr(self.slave)
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 150, 0, 0))
            self.child = subprocess.Popen(
                argv, cwd=cwd, env={**env, "TERM": "xterm-256color", "COLORTERM": "truecolor"},
                stdin=self.slave, stdout=self.slave, stderr=self.slave,
                preexec_fn=controlling_terminal,
            )
        except BaseException:
            os.close(self.master)
            os.close(self.slave)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            if self.child.poll() is None:
                try:
                    os.killpg(self.child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self.child.wait(timeout=5)
        finally:
            os.close(self.master)
            os.close(self.slave)

    def drain(self, seconds=0.1):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.master], [], [], max(0, deadline - time.monotonic()))
            if not ready:
                break
            try:
                chunk = os.read(self.master, 65536)
            except OSError as error:
                if error.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            self.output.extend(chunk)

    def wait_for(self, marker, since=0):
        deadline = time.monotonic() + 8
        while self.output.find(marker, since) == -1:
            if self.child.poll() is not None or time.monotonic() >= deadline:
                raise AssertionError(f"Missing {marker!r}; output: {self.output[-3000:]!r}")
            self.drain(0.05)

    def send(self, data):
        assert os.write(self.master, data) == len(data), "short PTY input write"
        self.drain()

    def finish(self, quit_keys):
        mark = len(self.output)
        self.send(quit_keys)
        deadline = time.monotonic() + 8
        while self.child.poll() is None and time.monotonic() < deadline:
            self.drain(0.05)
        self.drain()
        assert self.child.poll() == 0, f"Editor failed to exit cleanly; output: {self.output[-3000:]!r}"
        if sys.platform != "darwin":
            assert termios.tcgetattr(self.slave) == self.original, "Terminal attributes not restored"
        for sequence in (b"\x1b[?1049l", b"\x1b[?2004l", b"\x1b[0 q", b"\x1b[?25h"):
            assert self.output.find(sequence, mark) != -1, (sequence, self.output[-1024:])


def supervise(argv):
    original = termios.tcgetattr(0)
    editor = subprocess.Popen(argv)

    def forward(signum, _):
        editor.send_signal(signum)

    for signum in (signal.SIGTERM, signal.SIGWINCH):
        signal.signal(signum, forward)
    status = editor.wait()
    restored = termios.tcgetattr(0)
    if restored[3] & termios.PENDIN:
        # XNU sets PENDIN when TCSANOW switches back to canonical mode.
        # FIONREAD reprocesses pending input without changing attributes.
        fcntl.ioctl(0, termios.FIONREAD, struct.pack("i", 0))
        restored = termios.tcgetattr(0)
    if restored != original:
        print(f"Terminal attributes not restored: expected {original!r}, got {restored!r}",
              file=sys.stderr)
        return 125
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    sys.exit(supervise(sys.argv[1:]))
