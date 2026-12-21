import json
import socket
import struct
import subprocess
import threading

import pytest

from netwatch.gateway import (
    TraceRunner,
    get_default_gateway,
    parse_proc_route,
    parse_proc_route_entry,
)
from netwatch.stream import (
    StreamRecord,
    StreamWriter,
    group_replay_ticks,
    iter_replay_ticks,
    load_replay,
)


def _ip_hex(ip: str) -> str:
    return f"{struct.unpack('=I', socket.inet_aton(ip))[0]:08X}"


def test_parse_proc_route_picks_lowest_metric():
    gw_high = _ip_hex("192.168.10.1")
    gw_low = _ip_hex("192.168.1.1")
    subnet = _ip_hex("192.168.1.0")
    sample = "\n".join([
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT",
        f"eth0\t00000000\t{gw_high}\t0003\t0\t0\t200\t00000000\t0\t0\t0",
        f"wlan0\t{subnet}\t00000000\t0001\t0\t0\t50\tFFFFFF00\t0\t0\t0",
        f"wlan0\t00000000\t{gw_low}\t0003\t0\t0\t100\t00000000\t0\t0\t0",
    ])
    assert parse_proc_route_entry(sample) == ("192.168.1.1", "wlan0")
    assert parse_proc_route(sample) == "192.168.1.1"


def test_parse_proc_route_empty_or_invalid():
    assert parse_proc_route_entry("") == (None, None)
    assert parse_proc_route("Iface\tDestination\tGateway\nlo\t00000000\tBAD\t0003\t0\t0\t0\t00000000") is None


def test_get_default_gateway_custom_file_no_fallback(tmp_path):
    missing = tmp_path / "missing_route"
    assert get_default_gateway(route_file=missing) == (None, None)


def test_get_default_gateway_ip_json_fallback(monkeypatch, tmp_path):
    payload = json.dumps([
        {"dst": "default", "gateway": "10.0.0.1", "dev": "eth0", "metric": 300},
        {"dst": "default", "gateway": "192.168.0.1", "dev": "wlan0", "metric": 50},
    ])

    def fake_run(*_args, **_kwargs):
        return subprocess.CompletedProcess(args=["ip"], returncode=0, stdout=payload, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    empty = tmp_path / "empty"
    empty.write_text("Iface\tDestination\tGateway\n", encoding="utf-8")
    assert get_default_gateway(route_file=empty, fallback=True) == ("192.168.0.1", "wlan0")


def test_trace_runner_success_and_error():
    def ok_trace(target, max_hops):
        assert target == "1.1.1.1"
        assert max_hops == 12
        return ([{"hop": 1, "ip": "192.168.1.1", "rtt": 1.2}], None)

    runner = TraceRunner(trace_fn=ok_trace, max_hops=12)
    assert runner.start("tcp://1.1.1.1:443") is True
    state = runner.wait(timeout=1.0)
    assert state.status == "done"
    assert state.hops == [{"hop": 1, "ip": "192.168.1.1", "rtt": 1.2}]

    def fail_trace(_target, _max_hops):
        raise RuntimeError("boom")

    err_runner = TraceRunner(trace_fn=fail_trace)
    err_runner.start("8.8.8.8")
    err_state = err_runner.wait(timeout=1.0)
    assert err_state.status == "error"
    assert err_state.error == "boom"


def test_trace_runner_discards_stale_result():
    started = threading.Event()
    release = threading.Event()

    def slow_then_fast(target, _max_hops):
        if target == "1.1.1.1":
            started.set()
            release.wait(timeout=2.0)
            return ([{"hop": 1, "ip": "stale"}], None)
        return ([{"hop": 1, "ip": "fresh"}], None)

    runner = TraceRunner(trace_fn=slow_then_fast)
    assert runner.start("1.1.1.1") is True
    assert runner.start("1.1.1.1") is False
    assert started.wait(timeout=1.0)
    assert runner.start("8.8.8.8") is True
    runner.wait(timeout=1.0)
    release.set()
    state = runner.state()
    assert state.target == "8.8.8.8"
    assert state.status == "done"
    assert state.hops == [{"hop": 1, "ip": "fresh"}]


def test_stream_writer_and_replay_roundtrip(tmp_path):
    out_file = tmp_path / "session.jsonl"
    snap1 = {
        "1.1.1.1": {
            "host": "1.1.1.1",
            "kind": "icmp",
            "last": 11.4,
            "timestamp": 100.0,
            "sent": 1,
            "lost": 0,
            "stats": {"loss_pct": 0.0, "jitter_ms": 0.5, "mos": 4.4},
        },
        "https://example.com/health": {
            "host": "https://example.com/health",
            "kind": "http",
            "last": None,
            "timestamp": 100.0,
            "status_code": 503,
            "detail": "HTTP 503",
            "error": "HTTP 503",
            "sent": 1,
            "lost": 1,
            "stats": {},
        },
    }
    snap2 = {
        "1.1.1.1": {
            "host": "1.1.1.1",
            "kind": "icmp",
            "last": 13.0,
            "timestamp": 101.0,
            "sent": 2,
            "lost": 0,
            "stats": {"loss_pct": 0.0, "jitter": 1.1, "mos": 4.3},
        },
    }

    with StreamWriter(path=out_file) as writer:
        writer.write_snapshots(snap1, seq=1)
        writer.write_snapshots(snap2, seq=2)

    records = load_replay(out_file)
    assert len(records) == 3
    assert isinstance(records[0], StreamRecord)
    assert records[1].ok is False and records[1].status_code == 503
    assert records[1].loss_pct == 100.0 and records[1].error == "HTTP 503"
    assert records[2].jitter_ms == 1.1

    ticks = group_replay_ticks(records)
    assert len(ticks) == 2 and len(ticks[0]) == 2 and len(ticks[1]) == 1
    assert [seq for seq, _ in iter_replay_ticks(out_file)] == [1, 2]


def test_load_replay_skips_corrupt_unless_strict(tmp_path):
    src = tmp_path / "bad.jsonl"
    valid = json.dumps({"ts": 1.0, "seq": 1, "host": "1.1.1.1", "latency_ms": 9.5})
    src.write_text("\n".join([valid, "not-json", "[]", ""]), encoding="utf-8")

    assert len(load_replay(src)) == 1
    with pytest.raises(ValueError):
        load_replay(src, strict=True)
