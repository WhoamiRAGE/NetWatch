from io import StringIO
import json

from rich.console import Console

from netwatch import cli, dashboard
from netwatch.gateway import TraceState
from netwatch.probes import ProbeResult
from netwatch.sampler import MultiHostSampler
from netwatch.stream import StreamRecord, StreamWriter


def _render(layout) -> str:
    buf = StringIO()
    con = Console(file=buf, width=120, height=40, force_terminal=False)
    con.print(layout)
    return buf.getvalue()


def test_sampler_reset():
    with MultiHostSampler(["1.1.1.1"], ping_fn=lambda _: 12.5) as sampler:
        s1 = sampler.sample_once()
        assert s1["1.1.1.1"]["sent"] == 1
        sampler.reset()
        s2 = sampler.snapshots()
        assert s2["1.1.1.1"]["sent"] == 0
        assert s2["1.1.1.1"]["last"] is None
        assert s2["1.1.1.1"]["history"] == []


def test_dashboard_mixed_probes_ipv6_and_trace(monkeypatch):
    monkeypatch.setattr(dashboard, "get_wifi_info", lambda: {"interface": "wlan0", "ssid": "LabNet", "signal": "-58 dBm", "rx_rate": "300 Mbps", "tx_rate": "300 Mbps"})

    def fake_probe(target, _timeout):
        if target.kind == "http":
            return ProbeResult(target=target.label, kind="http", ok=False, latency_ms=None, status_code=503, detail="HTTP 503", error="HTTP 503")
        if target.kind == "tcp":
            return ProbeResult(target=target.label, kind="tcp", ok=True, latency_ms=14.0, detail="port 443 open")
        if target.kind == "dns":
            return ProbeResult(target=target.label, kind="dns", ok=True, latency_ms=8.5, detail="1 answer(s)")
        return ProbeResult(target=target.label, kind="icmp", ok=True, latency_ms=10.2)

    with MultiHostSampler(
        ["1.1.1.1", "tcp://[::1]:443", "dns://example.com", "https://example.com/health"],
        timeout=1.0,
        probe_fn=fake_probe,
    ) as sampler:
        state = {
            "base_rx": 0, "base_tx": 0, "prev_rx": 0, "prev_tx": 0,
            "prev_ts": 0.0, "peak_dl": 0.0, "peak_ul": 0.0,
            "sampler": sampler,
            "gateway": "192.168.1.1",
            "show_footer": True,
            "trace_state": TraceState(
                target="1.1.1.1",
                status="done",
                hops=[{"hop": 1, "ip": "192.168.1.1", "hostname": "router.local", "rtt": 1.4}],
            ),
        }
        out = _render(dashboard.build_dashboard("tcp://[::1]:443", 1.0, state))

    assert "TCP" in out and "DNS" in out and "HTTP" in out
    assert "503" in out
    assert "router.local" in out
    assert "Route Trace" in out
    assert "Target" in out


def test_dashboard_paused_skips_sampling(monkeypatch):
    monkeypatch.setattr(dashboard, "get_wifi_info", lambda: {})
    calls = {"n": 0}

    def fake_ping(_host):
        calls["n"] += 1
        return 11.0

    with MultiHostSampler(["1.1.1.1"], ping_fn=fake_ping) as sampler:
        state = {
            "base_rx": 0, "base_tx": 0, "prev_rx": 0, "prev_tx": 0,
            "prev_ts": 0.0, "peak_dl": 0.0, "peak_ul": 0.0,
            "sampler": sampler,
            "paused": False,
        }
        dashboard.build_dashboard("1.1.1.1", 1.0, state)
        assert calls["n"] == 1
        state["paused"] = True
        out = _render(dashboard.build_dashboard("1.1.1.1", 1.0, state))
        assert calls["n"] == 1
        assert "PAUSED" in out


def test_dashboard_replay_advances_and_finishes(monkeypatch):
    monkeypatch.setattr(dashboard, "get_wifi_info", lambda: {})
    ticks = [
        [StreamRecord(ts=100.0, seq=1, host="1.1.1.1", kind="icmp", ok=True, latency_ms=10.5)],
        [StreamRecord(ts=101.0, seq=2, host="1.1.1.1", kind="icmp", ok=True, latency_ms=12.0)],
    ]
    state = {
        "base_rx": 0, "base_tx": 0, "prev_rx": 0, "prev_tx": 0,
        "prev_ts": 0.0, "peak_dl": 0.0, "peak_ul": 0.0,
        "replay_mode": True,
        "replay_ticks": ticks,
        "replay_idx": 0,
        "replay_states": {},
        "paused": False,
        "show_footer": True,
    }
    out1 = _render(dashboard.build_dashboard("1.1.1.1", 1.0, state))
    assert "REPLAY 1/2" in out1
    assert state["paused"] is False
    out2 = _render(dashboard.build_dashboard("1.1.1.1", 1.0, state))
    assert "REPLAY 2/2" in out2
    assert state["replay_done"] is True
    assert state["paused"] is True


def test_cli_stream_with_gateway_and_replay_json(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "get_ping", lambda h: 2.0 if h == "192.168.1.1" else 15.0)
    monkeypatch.setattr(cli, "get_default_gateway", lambda: ("192.168.1.1", "wlan0"))
    stream_file = tmp_path / "out.jsonl"

    cli.main([
        "--host", "1.1.1.1",
        "--with-gateway",
        "--stream",
        "--count", "2",
        "--interval", "0.05",
        "--stream-file", str(stream_file),
    ])
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 4
    assert {r["host"] for r in lines} == {"1.1.1.1", "192.168.1.1"}
    assert len(stream_file.read_text(encoding="utf-8").splitlines()) == 4

    cli.main(["--replay", str(stream_file), "--json"])
    info = json.loads(capsys.readouterr().out)
    assert info["records"] == 4
    assert info["ticks"] == 2
    assert set(info["hosts"]) == {"1.1.1.1", "192.168.1.1"}


def test_cli_replay_invalid_file_json(capsys, tmp_path):
    missing = tmp_path / "nope.jsonl"
    cli.main(["--replay", str(missing), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert "error" in payload
