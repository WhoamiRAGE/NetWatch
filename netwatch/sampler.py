from __future__ import annotations
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import time
from typing import Callable
from netwatch.graph import get_ping_stats
from netwatch.ping import get_ping

def normalize_ping_value(value: float | int | str | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return round(num, 2) if num >= 0 else None
    return None

@dataclass(slots=True)
class HostState:
    host: str
    maxlen: int = 120
    history: deque[float | None] = field(init=False)
    last_value: float | None = None
    last_timestamp: float | None = None
    sent: int = 0
    received: int = 0
    lost: int = 0

    def __post_init__(self) -> None:
        self.history = deque(maxlen=self.maxlen)

    def record(self, raw_value: float | int | str | None, ts: float | None = None) -> float | None:
        val = normalize_ping_value(raw_value)
        self.history.append(val)
        self.last_value = val
        self.last_timestamp = time.time() if ts is None else ts
        self.sent += 1
        if val is None:
            self.lost += 1
        else:
            self.received += 1
        return val

    def snapshot(self) -> dict:
        hist = list(self.history)
        return {
            "host": self.host,
            "last": self.last_value,
            "timestamp": self.last_timestamp,
            "sent": self.sent,
            "received": self.received,
            "lost": self.lost,
            "stats": get_ping_stats(hist),
            "history": hist,
        }

class MultiHostSampler:
    def __init__(
        self,
        hosts: list[str],
        maxlen: int = 120,
        ping_fn: Callable[[str], float | str] = get_ping,
        max_workers: int | None = None,
    ) -> None:
        cleaned = list(dict.fromkeys(str(h).strip() for h in hosts if str(h).strip()))
        if not cleaned:
            raise ValueError("hosts must contain at least one host")
        if maxlen <= 0:
            raise ValueError("maxlen must be > 0")
        self.hosts = cleaned
        self.maxlen = maxlen
        self._ping_fn = ping_fn
        self.states = {h: HostState(h, maxlen=maxlen) for h in cleaned}
        workers = max_workers or min(len(cleaned), 16)
        self._executor = ThreadPoolExecutor(max_workers=workers)

    def _probe_one(self, host: str) -> tuple[str, float | int | str | None]:
        try:
            return host, self._ping_fn(host)
        except Exception:
            return host, None

    def sample_once(self) -> dict[str, dict]:
        ts = time.time()
        for host, raw in self._executor.map(self._probe_one, self.hosts):
            self.states[host].record(raw, ts=ts)
        return self.snapshots()

    def snapshots(self) -> dict[str, dict]:
        return {h: self.states[h].snapshot() for h in self.hosts}

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> MultiHostSampler:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
