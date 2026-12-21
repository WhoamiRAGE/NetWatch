import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from netwatch.probes import (
    _build_dns_query,
    _parse_dns_response,
    parse_target,
    probe_all,
    probe_dns,
    probe_http,
    probe_icmp,
    probe_tcp,
)


def test_parse_target_icmp():
    t1 = parse_target(" 1.1.1.1 ")
    assert (t1.kind, t1.host, t1.label) == ("icmp", "1.1.1.1", "1.1.1.1")
    t2 = parse_target("icmp://8.8.8.8")
    assert (t2.kind, t2.host, t2.label) == ("icmp", "8.8.8.8", "8.8.8.8")
    t3 = parse_target("::1")
    assert (t3.kind, t3.host) == ("icmp", "::1")


def test_parse_target_tcp():
    t = parse_target("tcp://1.1.1.1:443")
    assert (t.kind, t.host, t.port, t.label) == ("tcp", "1.1.1.1", 443, "tcp://1.1.1.1:443")
    t6 = parse_target("tcp://[::1]:8080")
    assert (t6.kind, t6.host, t6.port, t6.label) == ("tcp", "::1", 8080, "tcp://[::1]:8080")

    with pytest.raises(ValueError):
        parse_target("tcp://1.1.1.1")
    with pytest.raises(ValueError):
        parse_target("tcp://1.1.1.1:99999")
    with pytest.raises(ValueError):
        parse_target("tcp://::1:443")


def test_parse_target_dns():
    t1 = parse_target("dns://example.com")
    assert (t1.kind, t1.host, t1.dns_server, t1.port) == ("dns", "example.com", None, 53)
    t2 = parse_target("dns://example.com@1.1.1.1")
    assert (t2.kind, t2.host, t2.dns_server, t2.port) == ("dns", "example.com", "1.1.1.1", 53)
    t3 = parse_target("dns://example.com@1.1.1.1:5353")
    assert t3.label == "dns://example.com@1.1.1.1:5353"
    t4 = parse_target("dns://example.com@[::1]:53")
    assert (t4.dns_server, t4.port) == ("::1", 53)


def test_parse_target_http_and_invalid():
    t = parse_target("https://example.com:8443/health")
    assert (t.kind, t.host, t.port, t.url) == ("http", "example.com", 8443, "https://example.com:8443/health")
    with pytest.raises(ValueError):
        parse_target("ftp://example.com")
    with pytest.raises(ValueError):
        parse_target("   ")


def test_probe_icmp_normalizes_outputs():
    target = parse_target("1.1.1.1")
    assert probe_icmp(target, ping_fn=lambda _: 12.345).latency_ms == 12.35
    assert probe_icmp(target, ping_fn=lambda _: "7.5").latency_ms == 7.5
    bad = probe_icmp(target, ping_fn=lambda _: "Timeout")
    assert not bad.ok and bad.latency_ms is None and bad.to_ping_value() == "Timeout"
    none_res = probe_icmp(target, ping_fn=lambda _: None)
    assert not none_res.ok and none_res.error == "Timeout"


def test_probe_tcp_open_and_closed():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def accept_once():
            try:
                conn, _ = srv.accept()
                conn.close()
            except OSError:
                pass

        th = threading.Thread(target=accept_once, daemon=True)
        th.start()
        res_open = probe_tcp(parse_target(f"tcp://127.0.0.1:{port}"), timeout=1.0)
        th.join(timeout=1.0)

    assert res_open.ok and res_open.latency_ms is not None
    res_closed = probe_tcp(parse_target(f"tcp://127.0.0.1:{port}"), timeout=0.5)
    assert not res_closed.ok and res_closed.latency_ms is None


def test_dns_wire_parser():
    query = _build_dns_query("example.com", 0x1234)
    ok_resp = struct.pack("!HHHHHH", 0x1234, 0x8180, 1, 1, 0, 0) + query[12:]
    assert _parse_dns_response(ok_resp, 0x1234) == (True, "1 answer(s)")

    nxdomain = struct.pack("!HHHHHH", 0x1234, 0x8183, 1, 0, 0, 0) + query[12:]
    assert _parse_dns_response(nxdomain, 0x1234) == (False, "NXDOMAIN")

    assert _parse_dns_response(ok_resp, 0x9999)[0] is False
    assert _parse_dns_response(b"\x00\x01", 0x1234)[0] is False


def test_probe_dns_udp_loopback():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as srv:
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]

        def reply_once():
            data, addr = srv.recvfrom(1024)
            txid = struct.unpack("!H", data[:2])[0]
            resp = struct.pack("!HHHHHH", txid, 0x8180, 1, 1, 0, 0) + data[12:]
            srv.sendto(resp, addr)

        th = threading.Thread(target=reply_once, daemon=True)
        th.start()
        res = probe_dns(parse_target(f"dns://example.com@127.0.0.1:{port}"), timeout=1.0)
        th.join(timeout=1.0)

    assert res.ok and res.latency_ms is not None and "1 answer" in res.detail


def test_probe_http_ok_and_503():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code = 200 if self.path == "/ok" else 503
            self.send_response(code)
            self.end_headers()

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        r_ok = probe_http(parse_target(f"http://127.0.0.1:{port}/ok"), timeout=1.0)
        r_err = probe_http(parse_target(f"http://127.0.0.1:{port}/fail"), timeout=1.0)
    finally:
        server.shutdown()
        server.server_close()

    assert r_ok.ok and r_ok.status_code == 200 and r_ok.latency_ms is not None
    assert not r_err.ok and r_err.status_code == 503 and r_err.error == "HTTP 503"


def test_probe_all_parallel_and_timeout():
    def fake_ping(host: str):
        if host == "slow":
            time.sleep(1.0)
            return 99.0
        time.sleep(0.05)
        return 12.3 if host == "fast1" else 18.7

    start = time.monotonic()
    results = probe_all(["fast1", "slow", "fast2", "fast1"], timeout=0.25, grace=0.2, ping_fn=fake_ping)
    elapsed = time.monotonic() - start

    assert list(results.keys()) == ["fast1", "slow", "fast2"]
    assert elapsed < 0.85
    assert results["fast1"].ok and results["fast1"].latency_ms == 12.3
    assert not results["slow"].ok and results["slow"].error == "Timeout"
    assert results["fast2"].ok and results["fast2"].latency_ms == 18.7


def test_sampler_mixed_targets_and_metadata():
    from netwatch.probes import ProbeResult
    from netwatch.sampler import MultiHostSampler

    def fake_probe(target, _timeout):
        if target.kind == "tcp":
            return ProbeResult(target=target.label, kind="tcp", ok=True, latency_ms=14.2, detail="port 443 open")
        if target.kind == "http":
            return ProbeResult(target=target.label, kind="http", ok=True, latency_ms=21.5, status_code=200, detail="HTTP 200")
        return ProbeResult(target=target.label, kind="icmp", ok=True, latency_ms=9.1)

    with MultiHostSampler(
        ["1.1.1.1", "tcp://127.0.0.1:443", "https://example.com/ok"],
        timeout=1.0,
        probe_fn=fake_probe,
    ) as sampler:
        snaps = sampler.sample_once()

    assert snaps["1.1.1.1"]["kind"] == "icmp"
    assert snaps["1.1.1.1"]["last"] == 9.1
    assert snaps["tcp://127.0.0.1:443"]["kind"] == "tcp"
    assert snaps["tcp://127.0.0.1:443"]["detail"] == "port 443 open"
    assert snaps["https://example.com/ok"]["kind"] == "http"
    assert snaps["https://example.com/ok"]["status_code"] == 200
    assert snaps["https://example.com/ok"]["last"] == 21.5


def test_sampler_in_flight_timeout_does_not_block():
    import threading
    import time
    from netwatch.probes import ProbeResult
    from netwatch.sampler import MultiHostSampler

    release = threading.Event()
    calls = {"fast": 0, "slow": 0}

    def fake_probe(target, _timeout):
        calls[target.host] += 1
        if target.host == "slow":
            release.wait(timeout=2.0)
            return ProbeResult(target=target.label, kind="icmp", ok=True, latency_ms=50.0)
        return ProbeResult(target=target.label, kind="icmp", ok=True, latency_ms=10.0)

    sampler = MultiHostSampler(["fast", "slow"], timeout=0.15, grace=0.05, probe_fn=fake_probe)
    try:
        t0 = time.monotonic()
        s1 = sampler.sample_once()
        s2 = sampler.sample_once()
        elapsed = time.monotonic() - t0
    finally:
        release.set()
        sampler.close()

    assert elapsed < 0.8
    assert s1["fast"]["last"] == 10.0 and s2["fast"]["received"] == 2
    assert s1["slow"]["last"] is None and s1["slow"]["error"] == "Timeout"
    assert s2["slow"]["lost"] == 2
    assert calls["slow"] == 1


def test_config_timeout_and_target_validation(tmp_path):
    from netwatch import config as nw_config

    ok_cfg = tmp_path / "ok.toml"
    ok_cfg.write_text(
        "[monitoring]\ndefault_hosts = [\"1.1.1.1\", \"tcp://1.1.1.1:443\"]\ntimeout = 1.5\n",
        encoding="utf-8",
    )
    loaded = nw_config.load_config(ok_cfg)
    assert loaded.timeout == 1.5
    assert loaded.default_hosts == ["1.1.1.1", "tcp://1.1.1.1:443"]

    bad_timeout = tmp_path / "bad_timeout.toml"
    bad_timeout.write_text("[monitoring]\ntimeout = 0\n", encoding="utf-8")
    with pytest.raises(ValueError):
        nw_config.load_config(bad_timeout)

    bad_target = tmp_path / "bad_target.toml"
    bad_target.write_text("[monitoring]\ndefault_hosts = [\"ftp://invalid.host\"]\n", encoding="utf-8")
    with pytest.raises(ValueError):
        nw_config.load_config(bad_target)


def test_cli_timeout_and_invalid_target_json(capsys):
    import json
    from netwatch import cli

    cli.main(["--timeout", "0", "--json"])
    out1 = json.loads(capsys.readouterr().out)
    assert "error" in out1

    cli.main(["--host", "ftp://bad", "--json"])
    out2 = json.loads(capsys.readouterr().out)
    assert "error" in out2
