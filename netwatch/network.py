import time
import psutil

_IGNORED_PREFIXES = ("lo", "docker", "veth", "br-", "virbr")


def _read_total_bytes() -> tuple[int, int]:
    per_nic = psutil.net_io_counters(pernic=True)
    rx_total = 0
    tx_total = 0
    matched = False

    for iface, counters in per_nic.items():
        if iface == "lo" or iface.startswith(_IGNORED_PREFIXES):
            continue
        rx_total += counters.bytes_recv
        tx_total += counters.bytes_sent
        matched = True

    if not matched:
        total = psutil.net_io_counters()
        return total.bytes_recv, total.bytes_sent

    return rx_total, tx_total


_last_rx, _last_tx = _read_total_bytes()
_last_time = time.monotonic()


def get_network_speed() -> tuple[float, float]:
    global _last_rx, _last_tx, _last_time

    now = time.monotonic()
    elapsed = now - _last_time

    if elapsed < 0.05:
        time.sleep(0.05 - elapsed)
        now = time.monotonic()
        elapsed = now - _last_time

    rx, tx = _read_total_bytes()

    download = max(0.0, (rx - _last_rx) / elapsed)
    upload = max(0.0, (tx - _last_tx) / elapsed)

    _last_rx, _last_tx = rx, tx
    _last_time = now

    return download, upload
