from unittest.mock import patch
from rich.layout import Layout
from rich.panel import Panel
from rich.text import Text

from netwatch import dashboard, graph


def test_update_ping_and_empty_stats():
    graph.ping_history.clear()
    graph.update_ping("Timeout")
    graph.update_ping(None)
    graph.update_ping(-5)
    graph.update_ping("invalid")

    stats = graph.get_ping_stats()
    assert stats["cur"] is None
    assert stats["sent"] == 4
    assert stats["lost"] == 4
    assert stats["loss_pct"] == 100.0
    assert stats["mos"] == 1.0
    assert stats["grade"] == "No Signal"
    assert stats["buckets"] == {"fast": 0, "normal": 0, "high": 0, "loss": 4}


def test_ping_stats_percentiles_jitter_and_buckets():
    samples = [10.0, 12.0, 14.0, 20.0, 35.0, 50.0, 80.0, None, 15.0, 18.0]
    stats = graph.get_ping_stats(samples)

    assert stats["cur"] == 18.0
    assert stats["min"] == 10.0
    assert stats["max"] == 80.0
    assert stats["sent"] == 10
    assert stats["lost"] == 1
    assert stats["loss_pct"] == 10.0
    assert stats["median"] == 18.0
    assert stats["p95"] == 68.0
    assert stats["p99"] == 77.6
    assert stats["jitter"] == 17.25
    assert stats["std_dev"] > 0
    assert 0.0 <= stats["stability"] <= 100.0
    assert stats["buckets"] == {"fast": 6, "normal": 2, "high": 1, "loss": 1}


def test_mos_quality_grades():
    optimal = graph.get_ping_stats([10.0, 11.0, 10.5, 11.2, 10.8])
    assert optimal["mos"] >= 4.2
    assert optimal["grade"] == "Optimal"

    degraded = graph.get_ping_stats([180.0, 250.0, None, 310.0, None])
    assert degraded["mos"] < 3.1
    assert degraded["grade"] == "Degraded"


def test_render_graph_empty_and_populated():
    empty_text = graph.render_graph([], width=32, height=5)
    assert isinstance(empty_text, Text)
    assert "Collecting initial ICMP samples..." in empty_text.plain

    populated = graph.render_graph([12.0, 28.5, None, 75.0, 14.2], width=36, height=6, interval=0.5)
    plain = populated.plain
    assert isinstance(populated, Text)
    assert "CUR 14.2ms" in plain
    assert "MIN 12.0ms" in plain
    assert "MAX 75.0ms" in plain
    assert "P95 " in plain
    assert "now" in plain
    assert "×" in plain


def test_dashboard_helpers():
    assert dashboard.format_speed(500) == "500 B/s"
    assert dashboard.format_speed(2048) == "2.00 KB/s"
    assert dashboard.format_speed(5 * 1024 * 1024) == "5.00 MB/s"

    assert dashboard.format_bytes(512) == "512.0 B"
    assert dashboard.format_bytes(1024 * 1024) == "1.0 MB"

    assert "Excellent" in dashboard._signal_bar("-48 dBm")
    assert "Good" in dashboard._signal_bar("-62 dBm")
    assert "Fair" in dashboard._signal_bar("-72 dBm")
    assert "Weak" in dashboard._signal_bar("-85 dBm")
    assert dashboard._signal_bar("N/A") == "N/A"


def test_build_dashboard_layout_and_analysis_panel():
    graph.ping_history.clear()
    state = {"base_rx": 1000, "base_tx": 500, "peak_dl": 0.0, "peak_ul": 0.0}
    fake_wifi = {
        "interface": "wlan0",
        "ssid": "TestWiFi",
        "signal": "-52 dBm",
        "rx_rate": "866.7 MBit/s",
        "tx_rate": "866.7 MBit/s",
    }

    with (
        patch("netwatch.dashboard.get_network_speed", return_value=(4096.0, 1024.0)),
        patch("netwatch.dashboard._read_physical_bytes", return_value=(5096, 2500)),
        patch("netwatch.dashboard.get_ping", return_value=14.6),
        patch("netwatch.dashboard.get_wifi_info", return_value=fake_wifi),
        patch("netwatch.dashboard._get_ipv4", return_value="192.168.1.50"),
    ):
        layout = dashboard.build_dashboard(host="1.1.1.1", interval=0.5, state=state)

    assert isinstance(layout, Layout)
    assert layout["header"] is not None
    assert layout["net"] is not None
    assert layout["link"] is not None
    assert layout["graph"] is not None
    assert layout["analysis"] is not None
    assert state["peak_dl"] == 4096.0
    assert state["peak_ul"] == 1024.0

    panel = dashboard._build_analysis_panel(graph.get_ping_stats())
    assert isinstance(panel, Panel)
