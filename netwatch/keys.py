from __future__ import annotations

from collections import deque
import os
import select
import sys
import termios
import tty
from typing import TextIO

_SINGLE_KEYS = {
    b"\t": "tab",
    b"j": "down",
    b"k": "up",
    b"p": "pause",
    b"r": "reset",
    b"t": "trace",
    b"e": "export",
    b"q": "quit",
}


def _needs_more_bytes(buf: bytes) -> bool:
    if buf.endswith(b"\x1b") or buf.endswith(b"\x1bO"):
        return True
    esc_pos = buf.rfind(b"\x1b[")
    if esc_pos != -1:
        tail = buf[esc_pos + 2 :]
        if not any(0x40 <= x <= 0x7E for x in tail):
            return True
    return False


def parse_keys(data: bytes) -> list[str]:
    keys: list[str] = []
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b == 0x1B:
            if i + 1 < n and data[i + 1] == ord("["):
                j = i + 2
                while j < n and not (0x40 <= data[j] <= 0x7E):
                    j += 1
                if j < n:
                    seq = data[i : j + 1]
                    if seq == b"\x1b[A":
                        keys.append("up")
                    elif seq == b"\x1b[B":
                        keys.append("down")
                    elif seq == b"\x1b[Z":
                        keys.append("shift_tab")
                    i = j + 1
                    continue
                break
            if i + 1 < n and data[i + 1] == ord("O"):
                if i + 2 < n:
                    seq = data[i : i + 3]
                    if seq == b"\x1bOA":
                        keys.append("up")
                    elif seq == b"\x1bOB":
                        keys.append("down")
                    i += 3
                    continue
                break
            i += 1
            continue
        mapped = _SINGLE_KEYS.get(bytes([b]).lower())
        if mapped is not None:
            keys.append(mapped)
        i += 1
    return keys


class KeyReader:
    def __init__(self, stream: TextIO | None = None, esc_timeout: float = 0.02) -> None:
        self._stream = sys.stdin if stream is None else stream
        self._esc_timeout = esc_timeout
        self._fd: int | None = None
        self._old_attrs: list | None = None
        self._queue: deque[str] = deque()
        self.active = False

    def __enter__(self) -> KeyReader:
        try:
            if not self._stream.isatty():
                return self
            fd = self._stream.fileno()
            old_attrs = termios.tcgetattr(fd)
            tty.setcbreak(fd)
        except (AttributeError, OSError, ValueError, termios.error):
            return self
        self._fd = fd
        self._old_attrs = old_attrs
        self.active = True
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._fd is not None and self._old_attrs is not None:
            try:
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_attrs)
            except (OSError, termios.error):
                pass
        self._fd = None
        self._old_attrs = None
        self._queue.clear()
        self.active = False

    def read_key(self, timeout: float = 0.0) -> str | None:
        if self._queue:
            return self._queue.popleft()
        if not self.active or self._fd is None:
            return None
        try:
            ready, _, _ = select.select([self._fd], [], [], max(0.0, timeout))
            if not ready:
                return None
            chunk = os.read(self._fd, 32)
            while chunk and _needs_more_bytes(chunk) and len(chunk) < 64:
                more, _, _ = select.select([self._fd], [], [], self._esc_timeout)
                if not more:
                    break
                extra = os.read(self._fd, 32)
                if not extra:
                    break
                chunk += extra
        except OSError:
            return None
        if not chunk:
            return None
        self._queue.extend(parse_keys(chunk))
        return self._queue.popleft() if self._queue else None
