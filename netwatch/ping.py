import re
import subprocess
from ping3 import ping


def _system_ping(host: str, timeout: int = 2) -> float | str:
    try:
        result = subprocess.run(
            ["ping", "-n", "-c", "1", "-W", str(timeout), host],
            capture_output=True,
            text=True,
            timeout=timeout + 1,
        )
        if result.returncode != 0:
            return "Timeout"

        match = re.search(r"time[=<]\s*([\d.]+)\s*ms", result.stdout)
        if match:
            return round(float(match.group(1)), 2)
    except Exception:
        pass

    return "Timeout"


def get_ping(host: str = "1.1.1.1") -> float | str:
    try:
        result = ping(host, timeout=2, privileged=False)
    except (PermissionError, OSError):
        return _system_ping(host, timeout=2)

    if result is None or isinstance(result, bool):
        return "Timeout"

    return round(result * 1000, 2)
