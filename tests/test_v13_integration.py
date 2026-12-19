import json
from rich.console import Console
from netwatch import cli, dashboard
from netwatch.alerts import AlertManager
from netwatch.config import NetWatchConfig
from netwatch.exporter import SessionExporter
from netwatch.graph import get_ping_stats, render_graph, render_sparkline
from netwatch.sampler import MultiHostSampler

def test_dynamic_thresholds_and_sparkline():
    st = get_ping_stats([10.0, 22.0, 45.0, None], good_ms=15.0, warning_ms=40.0)
    assert st["buckets"] == {"fast": 1, "normal": 1, "high": 1, "loss": 1}
    g = render_graph([10.0, 22.0, 45.0, None], width=28, height=4, good_ms=15.0, warning_ms=40.0)
    assert "CUR" in g.plain
    sp = render_sparkline([10.0, 22.0, 45.0, None], width=10, good_ms=15.0, warning_ms=40.0)
    assert "×" in sp.plain and len(sp.plain) == 4

def test_multihost_dashboard_alerts_and_exporter(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "get_wifi_info", lambda: {"interface": "wlan0", "ssid": "TestNet", "signal": "-50 dBm", "rx_rate": "300 Mbps", "tx_rate": "300 Mbps"})
    cfg = NetWatchConfig(good_ms=20.0, warning_ms=50.0, alert_rtt_ms=60.0)
    fake_map = {"1.1.1.1": 12.0, "8.8.8.8": 95.0}
    sampler = MultiHostSampler(["1.1.1.1", "8.8.8.8"], ping_fn=lambda h: fake_map[h])
    alerts = AlertManager(alert_rtt_ms=cfg.alert_rtt_ms, max_loss_pct=cfg.max_loss_pct, min_mos=cfg.min_mos)
    exp = SessionExporter(tmp_path / "out.json")
    state = {"base_rx": 0, "base_tx": 0, "prev_rx": 0, "prev_tx": 0, "prev_ts": 0.0, "peak_dl": 0.0, "peak_ul": 0.0, "config": cfg, "sampler": sampler, "alerts": alerts, "exporter": exp}
    try:
        layout = dashboard.build_dashboard("1.1.1.1", 1.0, state)
    finally:
        sampler.close()
    assert layout["targets"] is not None and layout["alerts"] is not None
    assert len(state["last_alerts"]) == 1 and state["last_alerts"][0].host == "8.8.8.8"
    assert len(exp.rows) == 2
    console = Console(record=True, width=120)
    dashboard.print_session_summary(exp.summary(), export_path=str(exp.save()), console=console)
    assert "Session Summary" in console.export_text()

def test_cli_init_config_and_v13_flags(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    cli.main(["--init-config", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["created"] is True
    captured = {}
    monkeypatch.setattr(cli, "run", lambda **kw: captured.update(kw))
    cfg_file = tmp_path / "custom.toml"
    cfg_file.write_text("[monitoring]\ndefault_hosts = [\"192.168.1.1\", \"9.9.9.9\"]\ninterval = 2.5\n", encoding="utf-8")
    cli.main(["--config", str(cfg_file)])
    assert captured["hosts"] == ["192.168.1.1", "9.9.9.9"] and captured["interval"] == 2.5
    captured.clear()
    cli.main(["--config", str(cfg_file), "--hosts", "1.1.1.1,8.8.8.8", "-i", "0.5", "--bell", "--export", str(tmp_path / "s.csv")])
    assert captured["hosts"] == ["1.1.1.1", "8.8.8.8"] and captured["interval"] == 0.5 and captured["bell"] is True
