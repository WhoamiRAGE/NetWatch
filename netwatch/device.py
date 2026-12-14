def is_randomized_mac(mac: str | None) -> bool:
    if not mac or mac == "Unknown":
        return False
    try:
        first_byte = int(mac.replace("-", ":").strip().split(":")[0], 16)
        return bool(first_byte & 0x02)
    except Exception:
        return False


def detect_device(vendor: str | None, hostname: str | None, ports: list[int] | None, mac: str | None = None) -> str:
    host = (hostname or "").lower().strip()
    vend = (vendor or "").lower().strip()
    open_ports = set(ports or [])

    if host in ("_gateway", "router", "gateway", "openwrt", "fritz.box") or any(
        k in host for k in ("router", "gateway", "mikrotik")
    ):
        return "Router"
    if "apple" in vend or 62078 in open_ports:
        return "iOS Device" if 62078 in open_ports and "apple" not in vend else "Apple Device"
    if "xiaomi" in vend:
        return "Xiaomi Device"
    if "samsung" in vend:
        return "Samsung Device"
    if "huawei" in vend:
        return "Huawei Device"
    if "intel" in vend:
        return "PC / Laptop"
    if "raspberry" in vend:
        return "Raspberry Pi"
    if any(k in vend for k in ("tp-link", "asus", "netgear", "cisco", "ubiquiti", "d-link", "zyxel")):
        return "Network Device"
    if "randomized" in vend or is_randomized_mac(mac):
        return "Mobile Device" if 5353 in open_ports else "Mobile Device (Random MAC)"
    if 445 in open_ports:
        return "Windows PC"
    if 22 in open_ports:
        return "Linux Device"
    if open_ports & {9100, 631, 515}:
        return "Printer"
    if open_ports & {8008, 8009}:
        return "Cast / Smart TV"
    if open_ports & {80, 443, 8080}:
        return "Network Device"
    return "Unknown"
