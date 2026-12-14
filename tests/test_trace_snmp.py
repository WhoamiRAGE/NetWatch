from types import SimpleNamespace
from unittest.mock import patch
from netwatch import snmp, trace


def test_traceroute_parses_hops_and_timeouts():
    sample = (
        "traceroute to 1.1.1.1 (1.1.1.1), 30 hops max, 60 byte packets\n"
        " 1  192.168.1.1  1.25 ms\n"
        " 2  *\n"
        " 3  1.1.1.1  4.50 ms\n"
    )
    with (
        patch("netwatch.trace.shutil.which", side_effect=lambda b: "/usr/bin/traceroute" if b == "traceroute" else None),
        patch("netwatch.trace.subprocess.run", return_value=SimpleNamespace(stdout=sample)),
        patch("netwatch.trace.socket.gethostbyaddr", side_effect=lambda ip: ("_gateway" if ip == "192.168.1.1" else "one.one.one.one", [], [])),
    ):
        hops, err = trace.traceroute("1.1.1.1")
        assert err is None
        assert len(hops) == 3
        assert hops[0] == {"hop": 1, "ip": "192.168.1.1", "hostname": "_gateway", "rtt": "1.25 ms"}
        assert hops[1] == {"hop": 2, "ip": "*", "hostname": "", "rtt": "* * *"}
        assert hops[2]["hostname"] == "one.one.one.one"


def test_traceroute_falls_back_to_tracepath():
    sample = " 1:  192.168.1.1  1.10ms\n 2:  no reply\n"
    with (
        patch("netwatch.trace.shutil.which", side_effect=lambda b: "/usr/bin/tracepath" if b == "tracepath" else None),
        patch("netwatch.trace.subprocess.run", return_value=SimpleNamespace(stdout=sample)),
        patch("netwatch.trace.socket.gethostbyaddr", side_effect=OSError),
    ):
        hops, err = trace.traceroute("1.1.1.1")
        assert err is None
        assert hops[0]["ip"] == "192.168.1.1"
        assert hops[0]["rtt"] == "1.10 ms"
        assert hops[1]["ip"] == "*"


def test_traceroute_missing_binaries():
    with patch("netwatch.trace.shutil.which", return_value=None):
        hops, err = trace.traceroute("1.1.1.1")
        assert hops is None
        assert "not found" in err


def test_snmp_get_and_interfaces():
    get_out = (
        ".1.3.6.1.2.1.1.5.0 = STRING: \"CoreRouter\"\n"
        ".1.3.6.1.2.1.1.1.0 = STRING: \"RouterOS 7.16\"\n"
    )

    def fake_run(cmd, **kwargs):
        if cmd[0] == "snmpget":
            return SimpleNamespace(stdout=get_out)
        oid = cmd[-1]
        if oid == snmp.INTERFACE_OIDS["ifDescr"]:
            return SimpleNamespace(stdout="IF-MIB::ifDescr.2 = STRING: eth1\nIF-MIB::ifDescr.1 = STRING: eth0\n")
        if oid == snmp.INTERFACE_OIDS["ifOperStatus"]:
            return SimpleNamespace(stdout="IF-MIB::ifOperStatus.1 = INTEGER: up(1)\nIF-MIB::ifOperStatus.2 = INTEGER: down(2)\n")
        return SimpleNamespace(stdout="IF-MIB::ifHighSpeed.1 = Gauge32: 1000\nIF-MIB::ifHighSpeed.2 = Gauge32: 0\n")

    with patch("netwatch.snmp.shutil.which", return_value="/usr/bin/snmp"), patch("netwatch.snmp.subprocess.run", side_effect=fake_run):
        info = snmp.snmp_get("192.168.1.1", {"System Name": "1.3.6.1.2.1.1.5.0", "System Description": "1.3.6.1.2.1.1.1.0", "Missing": "1.3.6.1.2.1.1.9.0"})
        assert info == {"System Name": "CoreRouter", "System Description": "RouterOS 7.16", "Missing": "N/A"}

        ifaces = snmp.snmp_get_interfaces("192.168.1.1")
        assert ifaces == [
            {"index": "1", "name": "eth0", "status": "up", "speed": "1000 Mbps"},
            {"index": "2", "name": "eth1", "status": "down", "speed": "?"},
        ]
