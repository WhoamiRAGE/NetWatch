from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import socket
import struct
import subprocess
import threading
import time
from typing import Callable

from netwatch.probes import parse_target
from netwatch.trace import traceroute

DEFAULT_ROUTE_FILE = Path("/proc/net/route")
_RTF_GATEWAY = 0x2

TraceFn = Callable[[str, int], tuple[list[dict] | None, str | None]]


def parse_proc_route_entry(text: str) -> tuple[str | None, str | None]:
    candidates: list[tuple[int, str, str]] = []
    lines = text.splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 8:
            continue
        iface, dest, gw_hex, flags_hex, _ref, _use, metric_s, mask = parts[:8]
        if dest != "00000000" or mask != "00000000":
            continue
        if gw_hex == "00000000" or len(gw_hex) != 8:
            continue
        try:
            flags = int(flags_hex, 16)
            if not (flags & _RTF_GATEWAY):
                continue
            metric = int(metric_s)
            gw_ip = socket.inet_ntoa(struct.pack("=I", int(gw_hex, 16)))
        except (ValueError, struct.error, OSError):
            continue
        candidates.append((metric, gw_ip, iface))

    if not candidates:
        return None, None
    candidates.sort(key=lambda item: item[0])
    _, gw_ip, iface = candidates[0]
    return gw_ip, iface


def parse_proc_route(text: str) -> str | None:
    gw_ip, _ = parse_proc_route_entry(text)
    return gw_ip


def _gateway_from_ip_cmd() -> tuple[str | None, str | None]:
    try:
        result = subprocess.run(
            ["ip", "-j", "-4", "route", "show", "default"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None, None
        routes = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
        return None, None

    if not isinstance(routes, list):
        return None, None

    candidates: list[tuple[int, str, str | None]] = []
    for item in routes:
        if not isinstance(item, dict):
            continue
        gw = item.get("gateway")
        if not isinstance(gw, str) or not gw.strip():
            continue
        try:
            metric = int(item.get("metric", 0) or 0)
        except (TypeError, ValueError):
            metric = 0
        dev = item.get("dev")
        iface = str(dev) if isinstance(dev, str) and dev else None
        candidates.append((metric, gw.strip(), iface))

    if not candidates:
        return None, None
    candidates.sort(key=lambda item: item[0])
    _, gw_ip, iface = candidates[0]
    return gw_ip, iface


def get_default_gateway(
    route_file: Path | None = None,
    fallback: bool | None = None,
) -> tuple[str | None, str | None]:
    target_file = DEFAULT_ROUTE_FILE if route_file is None else Path(route_file)
    do_fallback = (route_file is None) if fallback is None else fallback

    try:
        text = target_file.read_text(encoding="utf-8")
    except OSError:
        text = ""

    if text:
        gw_ip, iface = parse_proc_route_entry(text)
        if gw_ip is not None:
            return gw_ip, iface

    if do_fallback:
        return _gateway_from_ip_cmd()
    return None, None


def _extract_trace_host(target: str) -> str:
    raw = target.strip()
    try:
        return parse_target(raw).host
    except ValueError:
        return raw


@dataclass(slots=True)
class TraceState:
    target: str = ""
    status: str = "idle"
    hops: list[dict] = field(default_factory=list)
    error: str | None = None
    updated_at: float | None = None


class TraceRunner:
    def __init__(self, trace_fn: TraceFn = traceroute, max_hops: int = 20) -> None:
        if max_hops <= 0:
            raise ValueError("max_hops must be > 0")
        self._trace_fn = trace_fn
        self.max_hops = max_hops
        self._lock = threading.Lock()
        self._gen = 0
        self._thread: threading.Thread | None = None
        self._state = TraceState()

    def start(self, target: str) -> bool:
        host = _extract_trace_host(target)
        if not host:
            return False

        with self._lock:
            if self._state.status == "running" and self._state.target == host:
                return False
            self._gen += 1
            gen = self._gen
            self._state = TraceState(
                target=host,
                status="running",
                hops=[],
                error=None,
                updated_at=time.time(),
            )
            thread = threading.Thread(
                target=self._run,
                args=(host, gen),
                name="netwatch-trace",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return True

    def _run(self, host: str, gen: int) -> None:
        try:
            hops, err = self._trace_fn(host, self.max_hops)
        except Exception as exc:
            hops, err = None, str(exc) or exc.__class__.__name__

        now = time.time()
        with self._lock:
            if gen != self._gen:
                return
            if hops is not None:
                self._state = TraceState(
                    target=host,
                    status="done",
                    hops=[dict(h) for h in hops],
                    error=None,
                    updated_at=now,
                )
            else:
                self._state = TraceState(
                    target=host,
                    status="error",
                    hops=[],
                    error=err or "Traceroute failed",
                    updated_at=now,
                )

    def state(self) -> TraceState:
        with self._lock:
            return TraceState(
                target=self._state.target,
                status=self._state.status,
                hops=[dict(h) for h in self._state.hops],
                error=self._state.error,
                updated_at=self._state.updated_at,
            )

    def wait(self, timeout: float = 2.0) -> TraceState:
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        return self.state()

    def clear(self) -> None:
        with self._lock:
            self._gen += 1
            self._state = TraceState()
