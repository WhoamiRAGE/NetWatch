from concurrent.futures import ThreadPoolExecutor
import re
import shutil
import subprocess

COMMON_OIDS = {
    "System Description": "1.3.6.1.2.1.1.1.0",
    "System Name":        "1.3.6.1.2.1.1.5.0",
    "System Uptime":      "1.3.6.1.2.1.1.3.0",
    "System Contact":     "1.3.6.1.2.1.1.4.0",
    "System Location":    "1.3.6.1.2.1.1.6.0",
}

INTERFACE_OIDS = {
    "ifDescr":      "1.3.6.1.2.1.2.2.1.2",
    "ifOperStatus": "1.3.6.1.2.1.2.2.1.8",
    "ifHighSpeed":  "1.3.6.1.2.1.31.1.1.1.15",
}


def _run(cmd: list[str], timeout: float = 4.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def _clean_val(raw: str) -> str:
    val = raw.split("=", 1)[-1].strip()
    if ":" in val:
        prefix, _, rest = val.partition(":")
        if any(t in prefix for t in ("STRING", "INTEGER", "Timeticks", "Gauge", "Counter", "OID")):
            val = rest.strip()
    return val.strip("\"") or "N/A"


def snmp_get(host: str, oids: dict[str, str], community: str = "public", port: int = 161) -> dict[str, str]:
    results = {label: "N/A" for label in oids}
    if not oids or shutil.which("snmpget") is None:
        return results
    out = _run(["snmpget", "-v2c", "-c", community, "-t", "1", "-r", "1", "-On", f"{host}:{port}", *oids.values()], timeout=5.0)
    lines = [line for line in out.splitlines() if "=" in line]
    for label, oid in oids.items():
        norm = oid.lstrip(".")
        for line in lines:
            lhs = line.split("=", 1)[0].strip().lstrip(".")
            if lhs == norm or lhs.endswith(f".{norm}"):
                results[label] = _clean_val(line)
                break
    return results


def _walk(host: str, port: int, community: str, oid: str) -> dict[str, str]:
    store = {}
    out = _run(["snmpwalk", "-v2c", "-c", community, "-t", "1", "-r", "1", f"{host}:{port}", oid], timeout=6.0)
    for line in out.splitlines():
        if "=" in line:
            key, _, val = line.partition("=")
            store[key.strip().split(".")[-1]] = _clean_val(f"={val}")
    return store


def snmp_get_interfaces(host: str, community: str = "public", port: int = 161) -> list[dict[str, str]]:
    if shutil.which("snmpwalk") is None:
        return []
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_n = ex.submit(_walk, host, port, community, INTERFACE_OIDS["ifDescr"])
        f_s = ex.submit(_walk, host, port, community, INTERFACE_OIDS["ifOperStatus"])
        f_sp = ex.submit(_walk, host, port, community, INTERFACE_OIDS["ifHighSpeed"])
        names, statuses, speeds = f_n.result(), f_s.result(), f_sp.result()
    interfaces = []
    for idx in sorted(names.keys(), key=lambda x: int(x) if x.isdigit() else 999999):
        st = statuses.get(idx, "?").lower()
        status_str = "up" if st.startswith("1") or "up" in st else "down"
        mbps = int(re.sub(r"\D", "", speeds.get(idx, "0")) or 0)
        interfaces.append({"index": idx, "name": names[idx], "status": status_str, "speed": f"{mbps} Mbps" if mbps > 0 else "?"})
    return interfaces
