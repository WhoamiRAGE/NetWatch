import threading
import pytest
from netwatch.sampler import MultiHostSampler, normalize_ping_value

def test_normalize_ping_value():
    assert normalize_ping_value(12.345) == 12.35
    assert normalize_ping_value("Timeout") is None
    assert normalize_ping_value(None) is None
    assert normalize_ping_value(True) is None
    assert normalize_ping_value(-2.0) is None

def test_validation_and_dedup():
    with pytest.raises(ValueError):
        MultiHostSampler([])
    with pytest.raises(ValueError):
        MultiHostSampler(["1.1.1.1"], maxlen=0)
    with MultiHostSampler(["1.1.1.1", " 1.1.1.1 ", "8.8.8.8"]) as s:
        assert s.hosts == ["1.1.1.1", "8.8.8.8"]

def test_parallel_sampling_and_error_isolation():
    barrier = threading.Barrier(2, timeout=1.0)
    def fake_ping(host: str):
        if host in ("1.1.1.1", "8.8.8.8"):
            barrier.wait()
        if host == "1.1.1.1":
            return 14.567
        if host == "8.8.8.8":
            return "Timeout"
        raise RuntimeError("boom")
    with MultiHostSampler(["1.1.1.1", "8.8.8.8", "9.9.9.9"], ping_fn=fake_ping) as s:
        snaps = s.sample_once()
    assert snaps["1.1.1.1"]["last"] == 14.57
    assert (snaps["1.1.1.1"]["sent"], snaps["1.1.1.1"]["received"], snaps["1.1.1.1"]["lost"]) == (1, 1, 0)
    assert snaps["8.8.8.8"]["last"] is None and snaps["8.8.8.8"]["lost"] == 1
    assert snaps["9.9.9.9"]["last"] is None and snaps["9.9.9.9"]["lost"] == 1
    assert isinstance(snaps["1.1.1.1"]["stats"], dict)

def test_history_maxlen_and_session_counters():
    with MultiHostSampler(["1.1.1.1"], maxlen=3, ping_fn=lambda _: 10.0) as s:
        for _ in range(5):
            snaps = s.sample_once()
    assert len(snaps["1.1.1.1"]["history"]) == 3
    assert snaps["1.1.1.1"]["sent"] == 5 and snaps["1.1.1.1"]["received"] == 5
