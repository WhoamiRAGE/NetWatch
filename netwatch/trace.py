from concurrent.futures import ThreadPoolExecutor
import re
import shutil
import socket
import subprocess


def resolve_hostname(ip: str) -> str | None:
    if not ip or ip == "*":
        return None
    try:
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return None


def _resolve_hops(hops: list[dict]) -> None:
    unique_ips = {h["ip"] for h in hops if h["ip"] != "*"}
    if not unique_ips:
        return
    with ThreadPoolExecutor(max_workers=min(16, len(unique_ips))) as executor:
        futures = {ip: executor.submit(resolve_hostname, ip) for ip in unique_ips}
        resolved = {}
        for ip, fut in futures.items():
            try:
                resolved[ip] = fut.result(timeout=0.8) or ""
            except Exception:
                resolved[ip] = ""
    for hop in hops:
        if hop["ip"] != "*":
            hop["hostname"] = resolved.get(hop["ip"], "")


def _parse_traceroute(stdout: str) -> list[dict]:
    hops = []
    probe_re = re.compile(r"([0-9a-fA-F:.]+)\s+([\d.]+)\s*ms")
    for line in stdout.splitlines()[1:]:
        m = re.match(r"^\s*(\d+)\s+(.+)$", line)
        if not m:
            continue
        hop_num, rest = int(m.group(1)), m.group(2).strip()
        p = probe_re.search(rest)
        if p:
            hops.append({"hop": hop_num, "ip": p.group(1), "hostname": "", "rtt": f"{p.group(2)} ms"})
        elif "*" in rest:
            hops.append({"hop": hop_num, "ip": "*", "hostname": "", "rtt": "* * *"})
    return hops


def _parse_tracepath(stdout: str) -> list[dict]:
    hops = []
    line_re = re.compile(r"^\s*(\d+):?\s+(\S+)\s+(?:([\d.]+)\s*ms|no reply)")
    for line in stdout.splitlines():
        m = line_re.match(line)
        if not m:
            continue
        hop_num, addr, rtt = int(m.group(1)), m.group(2), m.group(3)
        if addr == "no" or not rtt:
            hops.append({"hop": hop_num, "ip": "*", "hostname": "", "rtt": "* * *"})
        else:
            hops.append({"hop": hop_num, "ip": addr, "hostname": "", "rtt": f"{rtt} ms"})
    return hops


def traceroute(target: str, max_hops: int = 30) -> tuple[list[dict] | None, str | None]:
    has_tr = shutil.which("traceroute") is not None
    has_tp = shutil.which("tracepath") is not None
    if not has_tr and not has_tp:
        return None, "traceroute/tracepath not found. Install traceroute or iputils."

    cmd = ["traceroute", "-n", "-q", "1", "-m", str(max_hops), "-w", "1", target] if has_tr else ["tracepath", "-n", "-m", str(max_hops), target]
    parser = _parse_traceroute if has_tr else _parse_tracepath

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        hops = parser(res.stdout)
        _resolve_hops(hops)
        return hops, None
    except subprocess.TimeoutExpired:
        return [], "Timeout"
    except Exception as e:
        return None, str(e)
