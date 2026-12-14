from types import SimpleNamespace
from unittest.mock import patch
from netwatch import scan


def test_get_local_network_skips_virtual_and_uses_primary():
    def fake_run(cmd, **kwargs):
        if cmd[:3] == ["ip", "route", "get"]:
            return SimpleNamespace(stdout="1.1.1.1 via 192.168.100.1 dev wlan0 src 192.168.100.50\n")
        return SimpleNamespace(
            stdout=(
                "172.17.0.0/16 dev docker0 proto kernel scope link src 172.17.0.1\n"
                "192.168.100.0/24 dev wlan0 proto kernel scope link src 192.168.100.50\n"
            )
        )

    with patch("netwatch.scan.subprocess.run", side_effect=fake_run):
        assert scan.get_local_network() == "192.168.100.0/24"


def test_get_local_network_clamps_wide_subnet():
    def fake_run(cmd, **kwargs):
        if cmd[:3] == ["ip", "route", "get"]:
            return SimpleNamespace(stdout="1.1.1.1 via 10.20.0.1 dev eth0 src 10.20.30.40\n")
        return SimpleNamespace(stdout="10.20.0.0/16 dev eth0 proto kernel scope link src 10.20.30.40\n")

    with patch("netwatch.scan.subprocess.run", side_effect=fake_run):
        assert scan.get_local_network() == "10.20.30.0/24"


def test_scan_network_returns_only_active_hosts():
    with patch("netwatch.scan.ping_host", side_effect=lambda ip: str(ip) if str(ip).endswith((".1", ".5")) else None):
        hosts = scan.scan_network("192.168.1.0/29")
        assert hosts == ["192.168.1.1", "192.168.1.5"]


def test_get_mac_and_resolve_host():
    fake_neigh = SimpleNamespace(stdout="192.168.1.1 dev wlan0 lladdr AA:BB:CC:DD:EE:FF REACHABLE\n")
    with patch("netwatch.scan.psutil.net_if_addrs", return_value={}), patch("netwatch.scan.subprocess.run", return_value=fake_neigh):
        assert scan.get_mac("192.168.1.1") == "aa:bb:cc:dd:ee:ff"

    with patch("netwatch.scan.socket.gethostbyaddr", side_effect=OSError("no ptr")):
        assert scan.resolve_host("192.168.1.1") == "Unknown"
