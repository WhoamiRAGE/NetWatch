import re
import subprocess


def get_wireless_interface() -> str | None:
    try:
        result = subprocess.run(
            ["iw", "dev"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        match = re.search(r"Interface\s+(\S+)", result.stdout)
        if match:
            return match.group(1)
    except Exception:
        pass
    return None


def get_wifi_info() -> dict[str, str]:
    iface = get_wireless_interface()
    if not iface:
        return {}

    try:
        output = subprocess.check_output(
            ["iw", "dev", iface, "link"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
    except Exception:
        return {"interface": iface}

    if "Not connected." in output:
        return {
            "interface": iface,
            "ssid": "Disconnected",
            "signal": "-",
            "rx_rate": "-",
            "tx_rate": "-",
        }

    info = {"interface": iface}

    ssid_match = re.search(r"SSID:\s*(.+)", output)
    if ssid_match:
        info["ssid"] = ssid_match.group(1).strip()

    signal_match = re.search(r"signal:\s*(-\d+)", output)
    if signal_match:
        info["signal"] = f"{signal_match.group(1)} dBm"

    rx_match = re.search(r"rx bitrate:\s*([\d.]+\s*\S+)", output)
    if rx_match:
        info["rx_rate"] = rx_match.group(1).strip()

    tx_match = re.search(r"tx bitrate:\s*([\d.]+\s*\S+)", output)
    if tx_match:
        info["tx_rate"] = tx_match.group(1).strip()

    return info


def get_signal() -> str:
    info = get_wifi_info()
    if not info:
        return "No wireless interface"
    return info.get("signal", "Unknown")
