import math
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


def get_ping(host: str = "1.1.1.1", timeout: float = 2.0) -> float | str:
    eff_timeout = max(0.1, float(timeout))
    try:
        result = ping(host, timeout=eff_timeout)
    except (PermissionError, OSError, TypeError):
        return _system_ping(host, timeout=max(1, math.ceil(eff_timeout)))

    if result is None or isinstance(result, bool):
        return "Timeout"

    return round(result * 1000, 2)
