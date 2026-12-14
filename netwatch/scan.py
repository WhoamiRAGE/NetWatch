from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import ipaddress
import re
import socket
import subprocess
import psutil

_VIRTUAL_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "zt", "tailscale")


def _primary_interface() -> str | None:
    try:
        res = subprocess.run(["ip", "route", "get", "1.1.1.1"], capture_output=True, text=True, timeout=2)
        m = re.search(r"\bdev\s+(\S+)", res.stdout)
        return m.group(1) if m else None
    except Exception:
        return None


def get_local_network() -> str:
    primary = _primary_interface()
    try:
        res = subprocess.run(["ip", "-4", "route", "show", "scope", "link"], capture_output=True, text=True, timeout=2)
        fallback = None
        for line in res.stdout.splitlines():
            cidr_m = re.search(r"(\d+\.\d+\.\d+\.\d+/\d+)", line)
            dev_m = re.search(r"\bdev\s+(\S+)", line)
            if not cidr_m:
                continue
            cidr, iface = cidr_m.group(1), (dev_m.group(1) if dev_m else "")
            if iface.startswith(_VIRTUAL_PREFIXES):
                continue
            net = ipaddress.ip_network(cidr, strict=False)
            if net.prefixlen < 22:
                src_m = re.search(r"\bsrc\s+(\d+\.\d+\.\d+\.\d+)", line)
                base_ip = src_m.group(1) if src_m else str(net.network_address)
                cidr = str(ipaddress.ip_network(f"{base_ip}/24", strict=False))
            if primary and iface == primary:
                return cidr
            if fallback is None:
                fallback = cidr
        if fallback:
            return fallback
    except Exception:
        pass
    return "192.168.1.0/24"


def ping_host(ip) -> str | None:
    target = str(ip)
    try:
        res = subprocess.run(["ping", "-n", "-c", "1", "-W", "1", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        return target if res.returncode == 0 else None
    except Exception:
        return None


def scan_network(network: str | None = None) -> list[str]:
    net = ipaddress.ip_network(network or get_local_network(), strict=False)
    targets = list(net.hosts()) if net.num_addresses > 1 else [net.network_address]
    if not targets:
        return []
    with ThreadPoolExecutor(max_workers=min(64, len(targets))) as executor:
        return [h for h in executor.map(ping_host, targets) if h]


def resolve_host(ip: str, timeout: float = 0.8) -> str:
    ex = ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(socket.gethostbyaddr, ip)
    try:
        return fut.result(timeout=timeout)[0] or "Unknown"
    except (FuturesTimeoutError, Exception):
        return "Unknown"
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


def get_mac(ip: str) -> str:
    try:
        for addrs in psutil.net_if_addrs().values():
            if any(a.family == socket.AF_INET and a.address == ip for a in addrs):
                for a in addrs:
                    if a.family == psutil.AF_LINK and a.address and a.address != "00:00:00:00:00:00":
                        return a.address.lower()
        res = subprocess.run(["ip", "neigh", "show", ip], capture_output=True, text=True, timeout=2)
        m = re.search(r"lladdr\s+([0-9a-f:]{17})", res.stdout.lower())
        if m:
            return m.group(1)
    except Exception:
        pass
    return "Unknown"
