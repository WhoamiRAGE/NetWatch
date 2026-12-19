import pytest
from netwatch.alerts import AlertManager

def test_healthy_snapshot_triggers_nothing():
    mgr = AlertManager()
    snap = {"last": 18.2, "sent": 5, "stats": {"loss_pct": 0.0, "mos": 4.4, "grade": "Optimal"}}
    assert mgr.evaluate("1.1.1.1", snap, ts=100.0) == []
    assert mgr.should_bell([]) is False

def test_initial_timeout_emits_only_timeout():
    mgr = AlertManager(bell=True)
    snap = {"last": None, "sent": 1, "stats": {"loss_pct": 100.0, "mos": 1.0, "grade": "No Signal"}}
    evs = mgr.evaluate("8.8.8.8", snap, ts=100.0)
    assert [e.kind for e in evs] == ["timeout"]
    assert evs[0].severity == "critical"
    assert mgr.should_bell(evs) is True

def test_rtt_loss_and_mos_alerts():
    mgr = AlertManager(alert_rtt_ms=100.0, max_loss_pct=5.0, min_mos=3.5)
    snap = {"last": 142.4, "sent": 10, "stats": {"loss_pct": 10.0, "mos": 3.1, "grade": "Fair"}}
    evs = mgr.evaluate("1.1.1.1", snap, ts=1000.0)
    assert [e.kind for e in evs] == ["rtt", "loss", "mos"]
    assert "1.1.1.1 spike: 142.4 ms" in evs[0].format_line()
    assert evs[1].to_dict()["value"] == 10.0

def test_cooldown_and_ring_buffer():
    mgr = AlertManager(alert_rtt_ms=50.0, cooldown_s=10.0, max_events=2)
    snap = {"last": 80.0, "sent": 1, "stats": {"loss_pct": 0.0, "mos": 4.2, "grade": "Optimal"}}
    assert len(mgr.evaluate("1.1.1.1", snap, ts=100.0)) == 1
    assert mgr.evaluate("1.1.1.1", snap, ts=105.0) == []
    assert len(mgr.evaluate("1.1.1.1", snap, ts=111.0)) == 1
    assert len(mgr.evaluate("8.8.8.8", snap, ts=111.0)) == 1
    assert [e.host for e in mgr.recent(5)] == ["1.1.1.1", "8.8.8.8"]

@pytest.mark.parametrize("kw", [{"max_events": 0}, {"cooldown_s": -1}, {"min_loss_samples": 0}])
def test_invalid_params_raise(kw):
    with pytest.raises(ValueError):
        AlertManager(**kw)
