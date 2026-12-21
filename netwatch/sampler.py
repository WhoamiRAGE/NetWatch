from __future__ import annotations

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
import time
from typing import Callable

from netwatch.graph import get_ping_stats
from netwatch.ping import get_ping
from netwatch.probes import ProbeResult, ProbeTarget, parse_target, run_probe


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
    kind: str = "icmp"
    history: deque[float | None] = field(init=False)
    last_value: float | None = None
    last_timestamp: float | None = None
    last_status_code: int | None = None
    last_detail: str = ""
    last_error: str | None = None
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
        self.last_status_code = None
        self.last_detail = ""
        self.last_error = (
            None
            if val is not None
            else (str(raw_value) if isinstance(raw_value, str) and raw_value.strip() else "Timeout")
        )
        self.sent += 1
        if val is None:
            self.lost += 1
        else:
            self.received += 1
        return val

    def record_result(self, result: ProbeResult, ts: float | None = None) -> float | None:
        val = self.record(result.to_ping_value(), ts=ts)
        self.last_status_code = result.status_code
        self.last_detail = result.detail
        self.last_error = None if val is not None else (result.error or "Timeout")
        return val

    def reset(self) -> None:
        self.history.clear()
        self.last_value = None
        self.last_timestamp = None
        self.last_status_code = None
        self.last_detail = ""
        self.last_error = None
        self.sent = 0
        self.received = 0
        self.lost = 0

    def snapshot(self) -> dict:
        hist = list(self.history)
        return {
            "host": self.host,
            "kind": self.kind,
            "last": self.last_value,
            "timestamp": self.last_timestamp,
            "status_code": self.last_status_code,
            "detail": self.last_detail,
            "error": self.last_error,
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
        ping_fn: Callable[[str], float | int | str | None] = get_ping,
        max_workers: int | None = None,
        timeout: float = 2.0,
        grace: float = 0.25,
        probe_fn: Callable[[ProbeTarget, float], ProbeResult] | None = None,
    ) -> None:
        if maxlen <= 0:
            raise ValueError("maxlen must be > 0")
        if timeout <= 0:
            raise ValueError("timeout must be > 0")
        if grace < 0:
            raise ValueError("grace must be >= 0")

        targets: dict[str, ProbeTarget] = {}
        for h in hosts:
            raw = str(h).strip()
            if not raw:
                continue
            target = parse_target(raw)
            targets.setdefault(target.label, target)
        if not targets:
            raise ValueError("hosts must contain at least one host")

        self.targets = targets
        self.hosts = list(targets.keys())
        self.maxlen = maxlen
        self.timeout = float(timeout)
        self.grace = float(grace)
        self._ping_fn = ping_fn
        self._probe_fn = probe_fn
        self.states = {label: HostState(label, maxlen=maxlen, kind=t.kind) for label, t in targets.items()}
        workers = max_workers or min(len(self.hosts), 32)
        self._executor = ThreadPoolExecutor(max_workers=workers)
        self._in_flight: dict[str, Future[ProbeResult]] = {}

    def _probe_one(self, target: ProbeTarget, timeout: float) -> ProbeResult:
        try:
            if self._probe_fn is not None:
                return self._probe_fn(target, timeout)
            return run_probe(target, timeout=timeout, ping_fn=self._ping_fn)
        except Exception as exc:
            return ProbeResult(
                target=target.label,
                kind=target.kind,
                ok=False,
                latency_ms=None,
                error=str(exc) or "Timeout",
            )

    def sample_once(self, timeout: float | None = None) -> dict[str, dict]:
        eff_timeout = self.timeout if timeout is None else float(timeout)
        if eff_timeout <= 0:
            raise ValueError("timeout must be > 0")
        ts = time.time()
        deadline = time.monotonic() + eff_timeout + self.grace
        pending: dict[str, Future[ProbeResult]] = {}

        for label, target in self.targets.items():
            prev = self._in_flight.get(label)
            if prev is not None and not prev.done():
                self.states[label].record_result(
                    ProbeResult(target=label, kind=target.kind, ok=False, latency_ms=None, error="Timeout"),
                    ts=ts,
                )
                continue
            fut = self._executor.submit(self._probe_one, target, eff_timeout)
            self._in_flight[label] = fut
            pending[label] = fut

        for label, fut in pending.items():
            remaining = max(0.0, deadline - time.monotonic())
            try:
                res = fut.result(timeout=remaining)
            except FutureTimeoutError:
                target = self.targets[label]
                res = ProbeResult(target=label, kind=target.kind, ok=False, latency_ms=None, error="Timeout")
            else:
                self._in_flight.pop(label, None)
            self.states[label].record_result(res, ts=ts)

        return self.snapshots()

    def reset(self) -> None:
        for st_obj in self.states.values():
            st_obj.reset()

    def snapshots(self) -> dict[str, dict]:
        return {h: self.states[h].snapshot() for h in self.hosts}

    def close(self) -> None:
        self._in_flight.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> MultiHostSampler:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
