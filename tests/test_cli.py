import json
from unittest.mock import patch
from netwatch import cli


def test_argparse_flags_and_subcommands():
    parser = cli.build_parser()

    default_args = parser.parse_args([])
    assert default_args.host == "1.1.1.1"
    assert default_args.interval == 1.0
    assert default_args.command is None

    live_args = parser.parse_args(["--host", "8.8.8.8", "-i", "0.5", "--json"])
    assert live_args.host == "8.8.8.8"
    assert live_args.interval == 0.5
    assert live_args.json_global is True

    scan_args = parser.parse_args(["scan", "--range", "10.0.0.0/24", "--json"])
    assert scan_args.command == "scan"
    assert scan_args.network == "10.0.0.0/24"
    assert scan_args.json_sub is True

    snmp_args = parser.parse_args(["snmp", "192.168.1.1", "private", "-p", "1161"])
    assert snmp_args.command == "snmp"
    assert snmp_args.host == "192.168.1.1"
    assert snmp_args.community == "private"
    assert snmp_args.port == 1161


def test_cli_snapshot_json_output(capsys):
    with (
        patch("netwatch.cli.get_network_speed", return_value=(2048.0, 512.0)),
        patch("netwatch.cli.get_ping", return_value=12.5),
        patch("netwatch.cli.get_wifi_info", return_value={"interface": "wlan0", "ssid": "TestNet"}),
    ):
        cli.main(["--json", "--host", "8.8.8.8"])

    data = json.loads(capsys.readouterr().out)
    assert data["host"] == "8.8.8.8"
    assert data["ping_ms"] == 12.5
    assert data["status"] == "online"
    assert data["download_bps"] == 2048.0
    assert data["wifi"]["ssid"] == "TestNet"


def test_cli_scan_json_output(capsys):
    with (
        patch("netwatch.cli.scan_network", return_value=["192.168.1.10"]),
        patch("netwatch.cli.get_mac", return_value="aa:bb:cc:dd:ee:ff"),
        patch("netwatch.cli.get_vendor", return_value="Apple"),
        patch("netwatch.cli.resolve_host", return_value="macbook.local"),
        patch("netwatch.cli.scan_ports", return_value="22, 443"),
    ):
        cli.main(["scan", "--json"])

    data = json.loads(capsys.readouterr().out)
    assert data["count"] == 1
    assert data["hosts"][0]["device"] == "Apple Device"
    assert data["hosts"][0]["open_ports"] == [22, 443]


def test_cli_trace_and_snmp_json_output(capsys):
    fake_hops = [{"hop": 1, "ip": "192.168.1.1", "hostname": "_gateway", "rtt": "1.2 ms"}]
    with patch("netwatch.trace.traceroute", return_value=(fake_hops, None)):
        cli.main(["trace", "1.1.1.1", "--json"])

    trace_data = json.loads(capsys.readouterr().out)
    assert trace_data["target"] == "1.1.1.1"
    assert trace_data["hops"] == fake_hops

    with (
        patch("netwatch.snmp.snmp_get", return_value={"System Name": "GW"}),
        patch("netwatch.snmp.snmp_get_interfaces", return_value=[]),
    ):
        cli.main(["snmp", "192.168.1.1", "--json"])

    snmp_data = json.loads(capsys.readouterr().out)
    assert snmp_data["system"]["System Name"] == "GW"


def test_cli_launches_dashboard_with_custom_flags():
    with patch("netwatch.cli.run") as mock_run:
        cli.main(["--host", "9.9.9.9", "--interval", "0.5"])
        mock_run.assert_called_once_with(host="9.9.9.9", interval=0.5)
