import csv
import json
import pytest

from netwatch import __version__, config as nw_config
from netwatch.debounce import AlertDebouncer
from netwatch.exporter import CSV_FIELDS, SessionExporter


def _snap(last, loss_pct=0.0, mos=4.3, sent=10, error=None):
    return {
        "last": last,
        "sent": sent,
        "error": error,
        "stats": {"loss_pct": loss_pct, "mos": mos, "sent": sent},
    }


def test_debounce_hysteresis_and_recovery():
    db = AlertDebouncer(
        alert_rtt_ms=100.0,
        max_loss_pct=5.0,
        min_mos=3.5,
        bell=True,
        debounce_samples=2,
        recovery_samples=2,
        hysteresis_pct=10.0,
    )

    e1 = db.evaluate("1.1.1.1", _snap(120.0), now=1.0)
    assert e1 == []
    assert db.recent(4) == []

    e2 = db.evaluate("1.1.1.1", _snap(125.0), now=2.0)
    assert len(e2) == 1 and e2[0].metric == "rtt" and not e2[0].resolved
    assert db.should_bell(e2) is True

    e3 = db.evaluate("1.1.1.1", _snap(95.0), now=3.0)
    assert e3 == []
    e4 = db.evaluate("1.1.1.1", _snap(92.0), now=4.0)
    assert e4 == []

    e5 = db.evaluate("1.1.1.1", _snap(85.0), now=5.0)
    assert e5 == []
    e6 = db.evaluate("1.1.1.1", _snap(80.0), now=6.0)
    assert len(e6) == 1 and e6[0].resolved is True and e6[0].severity == "info"
    assert db.should_bell(e6) is False

    assert "RESOLVED" in e6[0].format_line()
    db.reset()
    assert db.recent(4) == []


def test_debounce_down_and_config_validation(tmp_path):
    db = AlertDebouncer(debounce_samples=2, recovery_samples=1)
    assert db.evaluate("tcp://1.1.1.1:443", _snap(None, error="refused"), now=1.0) == []
    evs = db.evaluate("tcp://1.1.1.1:443", _snap(None, error="refused"), now=2.0)
    assert len(evs) == 1 and evs[0].metric == "down" and evs[0].severity == "critical"
    rec = db.evaluate("tcp://1.1.1.1:443", _snap(12.0), now=3.0)
    assert len(rec) == 1 and rec[0].resolved is True

    nl = chr(10)
    bad = tmp_path / "bad.toml"
    bad.write_text(f"[alerts]{nl}debounce_samples = 0{nl}", encoding="utf-8")
    with pytest.raises(ValueError):
        nw_config.load_config(bad)

    bad_h = tmp_path / "bad_h.toml"
    bad_h.write_text(f"[alerts]{nl}hysteresis_pct = 100{nl}", encoding="utf-8")
    with pytest.raises(ValueError):
        nw_config.load_config(bad_h)


def test_exporter_probe_metadata_csv_and_json(tmp_path):
    exp = SessionExporter(started_at=100.0)
    exp.record({
        "https://example.com/health": {
            "kind": "http",
            "last": None,
            "timestamp": 101.0,
            "status_code": 503,
            "detail": "HTTP 503",
            "error": "HTTP 503",
            "sent": 2,
            "received": 1,
            "lost": 1,
            "stats": {
                "avg": 12.0, "min": 12.0, "max": 12.0, "p95": 12.0,
                "jitter": 0.0, "loss_pct": 50.0, "mos": 3.0, "grade": "Poor",
            },
        }
    }, rx_speed=1024.0, tx_speed=512.0)

    csv_path = exp.save(tmp_path / "out.csv", ended_at=102.0)
    with csv_path.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        assert tuple(reader.fieldnames or ()) == CSV_FIELDS
        rows = list(reader)
    assert rows[0]["kind"] == "http"
    assert rows[0]["status_code"] == "503"
    assert rows[0]["error"] == "HTTP 503"

    json_path = exp.save(tmp_path / "out.json", ended_at=102.0)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["summary"]["hosts"][0]["kind"] == "http"
    assert payload["samples"][0]["detail"] == "HTTP 503"


def test_version_bumped():
    assert __version__ == "1.4.0"
