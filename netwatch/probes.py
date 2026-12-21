from __future__ import annotations

import os
import socket
import ssl
import struct
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from netwatch.ping import get_ping

PingFn = Callable[[str], float | int | str | None]

_DNS_RCODES = {
    1: "FORMERR",
    2: "SERVFAIL",
    3: "NXDOMAIN",
    4: "NOTIMP",
    5: "REFUSED",
}


@dataclass(frozen=True)
class ProbeTarget:
    raw: str
    kind: str  # "icmp" | "tcp" | "dns" | "http"
    host: str
    port: int | None = None
    url: str | None = None
    dns_server: str | None = None
    label: str = ""


@dataclass(frozen=True)
class ProbeResult:
    target: str
    kind: str
    ok: bool
    latency_ms: float | None
    status_code: int | None = None
    detail: str = ""
    error: str | None = None

    def to_ping_value(self) -> float | str:
        """Mövcud sampler/graph API-ləri üçün uyğunluq adapteri."""
        if self.ok and self.latency_ms is not None:
            return self.latency_ms
        return self.error or "Timeout"


def _parse_port(port_str: str) -> int:
    try:
        port = int(port_str)
    except ValueError as exc:
        raise ValueError(f"Invalid port: {port_str!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"Port out of range (1-65535): {port}")
    return port


def _split_host_port(addr: str, default_port: int | None = None) -> tuple[str, int]:
    addr = addr.strip()
    if not addr:
        raise ValueError("Empty host address")

    if addr.startswith("["):
        end = addr.find("]")
        if end == -1:
            raise ValueError(f"Unclosed IPv6 bracket in {addr!r}")
        host = addr[1:end].strip()
        rest = addr[end + 1 :].strip()
        if rest:
            if not rest.startswith(":"):
                raise ValueError(f"Invalid address suffix in {addr!r}")
            port = _parse_port(rest[1:])
        elif default_port is not None:
            port = default_port
        else:
            raise ValueError(f"Port is required for {addr!r}")
    else:
        colon_count = addr.count(":")
        if colon_count == 0:
            if default_port is None:
                raise ValueError(f"Port is required for {addr!r}")
            host, port = addr, default_port
        elif colon_count == 1:
            host, port_str = addr.rsplit(":", 1)
            host = host.strip()
            port = _parse_port(port_str)
        elif default_port is not None:
            host, port = addr, default_port
        else:
            raise ValueError(f"IPv6 target requires brackets and port: '[{addr}]:443'")

    if not host or any(ch.isspace() for ch in host):
        raise ValueError(f"Invalid host: {host!r}")
    return host, port


def parse_target(raw: str) -> ProbeTarget:
    text = raw.strip()
    if not text:
        raise ValueError("Probe target cannot be empty")

    if "://" not in text:
        if any(ch.isspace() for ch in text):
            raise ValueError(f"Invalid target: {text!r}")
        return ProbeTarget(raw=text, kind="icmp", host=text, label=text)

    scheme, rest = text.split("://", 1)
    scheme = scheme.lower()

    if scheme == "icmp":
        host = rest.rstrip("/").strip()
        if not host or any(ch.isspace() for ch in host):
            raise ValueError(f"Invalid ICMP target: {text!r}")
        return ProbeTarget(raw=text, kind="icmp", host=host, label=host)

    if scheme == "tcp":
        host, port = _split_host_port(rest.rstrip("/"), default_port=None)
        disp = f"[{host}]" if ":" in host else host
        return ProbeTarget(raw=text, kind="tcp", host=host, port=port, label=f"tcp://{disp}:{port}")

    if scheme == "dns":
        body = rest.rstrip("/").strip()
        if not body:
            raise ValueError("DNS target domain cannot be empty")
        if "@" in body:
            domain, server_part = body.rsplit("@", 1)
            domain = domain.strip()
            server, port = _split_host_port(server_part, default_port=53)
            disp_srv = f"[{server}]" if ":" in server else server
            suffix = "" if port == 53 else f":{port}"
            label = f"dns://{domain}@{disp_srv}{suffix}"
        else:
            domain, server, port = body, None, 53
            label = f"dns://{domain}"
        if not domain or "/" in domain or any(ch.isspace() for ch in domain):
            raise ValueError(f"Invalid DNS domain: {domain!r}")
        return ProbeTarget(raw=text, kind="dns", host=domain, port=port, dns_server=server, label=label)

    if scheme in ("http", "https"):
        parsed = urlsplit(text)
        if not parsed.hostname:
            raise ValueError(f"Invalid URL target: {text!r}")
        port = parsed.port or (443 if scheme == "https" else 80)
        return ProbeTarget(raw=text, kind="http", host=parsed.hostname, port=port, url=text, label=text)

    raise ValueError(f"Unsupported probe scheme '{scheme}' in {text!r}")


def _build_dns_query(domain: str, txid: int, qtype: int = 1) -> bytes:
    cleaned = domain.rstrip(".")
    if not cleaned:
        raise ValueError("Invalid DNS domain")
    header = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0)
    qname = bytearray()
    for label in cleaned.split("."):
        encoded = label.encode("idna")
        if not encoded or len(encoded) > 63:
            raise ValueError(f"Invalid DNS label: {label!r}")
        qname.append(len(encoded))
        qname.extend(encoded)
    qname.append(0)
    return header + bytes(qname) + struct.pack("!HH", qtype, 1)


def _parse_dns_response(data: bytes, expected_txid: int) -> tuple[bool, str]:
    if len(data) < 12:
        return False, "Truncated DNS response"
    txid, flags, _qd, ancount, _ns, _ar = struct.unpack("!HHHHHH", data[:12])
    if txid != expected_txid:
        return False, "Mismatched DNS transaction ID"
    rcode = flags & 0x000F
    if rcode != 0:
        return False, _DNS_RCODES.get(rcode, f"RCODE {rcode}")
    if ancount == 0:
        return False, "No DNS answer records"
    return True, f"{ancount} answer(s)"


def _default_nameserver() -> str | None:
    resolv = Path("/etc/resolv.conf")
    try:
        for line in resolv.read_text(encoding="utf-8").splitlines():
            stripped = line.split("#", 1)[0].split(";", 1)[0].strip()
            parts = stripped.split()
            if len(parts) >= 2 and parts[0] == "nameserver":
                return parts[1]
    except OSError:
        return None
    return None


def probe_icmp(target: ProbeTarget, ping_fn: PingFn = get_ping, timeout: float = 2.0) -> ProbeResult:
    try:
        raw = ping_fn(target.host, timeout=timeout) if ping_fn is get_ping else ping_fn(target.host)
    except Exception as exc:
        return ProbeResult(target=target.label, kind="icmp", ok=False, latency_ms=None, error=str(exc) or "Timeout")

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if val >= 0:
            return ProbeResult(target=target.label, kind="icmp", ok=True, latency_ms=round(val, 2))
        return ProbeResult(target=target.label, kind="icmp", ok=False, latency_ms=None, error="Invalid RTT")

    if isinstance(raw, str):
        text = raw.strip()
        try:
            val = float(text)
        except ValueError:
            return ProbeResult(target=target.label, kind="icmp", ok=False, latency_ms=None, error=text or "Timeout")
        if val >= 0:
            return ProbeResult(target=target.label, kind="icmp", ok=True, latency_ms=round(val, 2))
        return ProbeResult(target=target.label, kind="icmp", ok=False, latency_ms=None, error="Invalid RTT")

    return ProbeResult(target=target.label, kind="icmp", ok=False, latency_ms=None, error="Timeout")


def probe_tcp(target: ProbeTarget, timeout: float = 2.0) -> ProbeResult:
    assert target.port is not None
    start = time.perf_counter()
    try:
        with socket.create_connection((target.host, target.port), timeout=timeout):
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
        return ProbeResult(
            target=target.label,
            kind="tcp",
            ok=True,
            latency_ms=elapsed,
            detail=f"port {target.port} open",
        )
    except TimeoutError:
        return ProbeResult(target=target.label, kind="tcp", ok=False, latency_ms=None, error="Timeout")
    except OSError as exc:
        return ProbeResult(target=target.label, kind="tcp", ok=False, latency_ms=None, error=str(exc) or exc.__class__.__name__)


def probe_dns(target: ProbeTarget, timeout: float = 2.0) -> ProbeResult:
    server = target.dns_server or _default_nameserver()
    port = target.port or 53
    if not server:
        start = time.perf_counter()
        try:
            infos = socket.getaddrinfo(target.host, None, type=socket.SOCK_STREAM)
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            return ProbeResult(
                target=target.label,
                kind="dns",
                ok=bool(infos),
                latency_ms=elapsed if infos else None,
                detail=f"{len(infos)} result(s) via system resolver",
                error=None if infos else "No DNS answer records",
            )
        except OSError as exc:
            return ProbeResult(target=target.label, kind="dns", ok=False, latency_ms=None, error=str(exc))

    txid = int.from_bytes(os.urandom(2), "big")
    try:
        query = _build_dns_query(target.host, txid, qtype=1)
    except ValueError as exc:
        return ProbeResult(target=target.label, kind="dns", ok=False, latency_ms=None, error=str(exc))

    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            start = time.perf_counter()
            sock.sendto(query, (server, port))
            data, _ = sock.recvfrom(4096)
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
    except TimeoutError:
        return ProbeResult(target=target.label, kind="dns", ok=False, latency_ms=None, error="Timeout")
    except OSError as exc:
        return ProbeResult(target=target.label, kind="dns", ok=False, latency_ms=None, error=str(exc))

    ok, info = _parse_dns_response(data, txid)
    return ProbeResult(
        target=target.label,
        kind="dns",
        ok=ok,
        latency_ms=elapsed if ok else None,
        detail=info if ok else "",
        error=None if ok else info,
    )


def probe_http(target: ProbeTarget, timeout: float = 2.0) -> ProbeResult:
    url = target.url or target.raw
    req = Request(url, method="GET", headers={"User-Agent": "NetWatch/1.4", "Connection": "close"})
    ctx = ssl.create_default_context() if url.lower().startswith("https://") else None
    start = time.perf_counter()
    try:
        with urlopen(req, timeout=timeout, context=ctx) as resp:
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            code = int(getattr(resp, "status", None) or resp.getcode())
            ok = 200 <= code < 400
            return ProbeResult(
                target=target.label,
                kind="http",
                ok=ok,
                latency_ms=elapsed,
                status_code=code,
                detail=f"HTTP {code}",
                error=None if ok else f"HTTP {code}",
            )
    except HTTPError as exc:
        elapsed = round((time.perf_counter() - start) * 1000.0, 2)
        code = int(exc.code)
        exc.close()
        ok = 200 <= code < 400
        return ProbeResult(
            target=target.label,
            kind="http",
            ok=ok,
            latency_ms=elapsed,
            status_code=code,
            detail=f"HTTP {code}",
            error=None if ok else f"HTTP {code}",
        )
    except URLError as exc:
        reason = "Timeout" if isinstance(exc.reason, TimeoutError) else str(exc.reason)
        return ProbeResult(target=target.label, kind="http", ok=False, latency_ms=None, error=reason)
    except TimeoutError:
        return ProbeResult(target=target.label, kind="http", ok=False, latency_ms=None, error="Timeout")
    except OSError as exc:
        return ProbeResult(target=target.label, kind="http", ok=False, latency_ms=None, error=str(exc))


def run_probe(target: ProbeTarget | str, timeout: float = 2.0, ping_fn: PingFn = get_ping) -> ProbeResult:
    parsed = target if isinstance(target, ProbeTarget) else parse_target(target)
    if parsed.kind == "icmp":
        return probe_icmp(parsed, ping_fn=ping_fn, timeout=timeout)
    if parsed.kind == "tcp":
        return probe_tcp(parsed, timeout=timeout)
    if parsed.kind == "dns":
        return probe_dns(parsed, timeout=timeout)
    if parsed.kind == "http":
        return probe_http(parsed, timeout=timeout)
    raise ValueError(f"Unsupported probe kind: {parsed.kind!r}")


def probe_all(
    targets: Sequence[ProbeTarget | str],
    timeout: float = 2.0,
    max_workers: int | None = None,
    grace: float = 0.25,
    ping_fn: PingFn = get_ping,
) -> dict[str, ProbeResult]:
    seen: set[str] = set()
    parsed: list[ProbeTarget] = []
    for item in targets:
        t = item if isinstance(item, ProbeTarget) else parse_target(item)
        if t.label not in seen:
            seen.add(t.label)
            parsed.append(t)

    if not parsed:
        return {}

    workers = min(max_workers, len(parsed)) if max_workers else min(len(parsed), 32)
    raw_results: dict[str, ProbeResult] = {}
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {pool.submit(run_probe, t, timeout, ping_fn): t for t in parsed}
        deadline = time.monotonic() + timeout + grace
        for future, t in futures.items():
            remaining = max(0.0, deadline - time.monotonic())
            try:
                raw_results[t.label] = future.result(timeout=remaining)
            except FutureTimeoutError:
                raw_results[t.label] = ProbeResult(
                    target=t.label,
                    kind=t.kind,
                    ok=False,
                    latency_ms=None,
                    error="Timeout",
                )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    return {t.label: raw_results[t.label] for t in parsed}
