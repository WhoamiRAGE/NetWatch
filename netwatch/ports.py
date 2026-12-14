from concurrent.futures import ThreadPoolExecutor
import socket

COMMON_PORTS = [22, 53, 80, 139, 443, 445, 5353, 8080, 8008, 8009, 62078]


def _check_port(ip: str, port: int, timeout: float = 0.3) -> int | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            if sock.connect_ex((ip, port)) == 0:
                return port
    except Exception:
        pass
    return None


def scan_ports(ip: str) -> str:
    with ThreadPoolExecutor(max_workers=len(COMMON_PORTS)) as executor:
        results = executor.map(lambda p: _check_port(ip, p), COMMON_PORTS)
    open_ports = [str(port) for port in results if port is not None]
    return ", ".join(open_ports) if open_ports else "-"
