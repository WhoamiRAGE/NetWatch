import csv
import json
import pytest
from netwatch.exporter import CSV_FIELDS, SessionExporter

def _sample_snaps():
    return {
        "1.1.1.1": {
            "last": 15.4, "timestamp": 100.0, "sent": 10, "received": 9, "lost": 1,
            "stats": {"avg": 16.0, "min": 12.0, "max": 25.0, "p95": 24.0, "jitter": 2.1, "loss_pct": 10.0, "mos": 4.1, "grade": "Good"},
        },
        "8.8.8.8": {
            "last": None, "timestamp": 100.0, "sent": 10, "received": 8, "lost": 2,
            "stats": {"avg": 30.0, "min": 20.0, "max": 45.0, "p95": 43.0, "jitter": 4.0, "loss_pct": 20.0, "mos": 3.6, "grade": "Fair"},
        },
    }

def test_record_summary_and_json_export(tmp_path):
    out = tmp_path / "reports" / "session.json"
    exp = SessionExporter(out, started_at=90.0)
    exp.record(_sample_snaps(), rx_speed=1200.0, tx_speed=300.0, ts=100.0)
    exp.record(_sample_snaps(), rx_speed=2500.0, tx_speed=800.0, ts=101.0)
    saved = exp.save(ended_at=105.0)
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["summary"]["duration_s"] == 15.0
    assert data["summary"]["samples_recorded"] == 4
    assert (data["summary"]["peak_rx_bps"], data["summary"]["peak_tx_bps"]) == (2500.0, 800.0)
    assert data["summary"]["hosts"][0]["loss_pct"] == 10.0
    assert len(data["samples"]) == 4

def test_csv_export(tmp_path):
    out = tmp_path / "session.csv"
    exp = SessionExporter(started_at=90.0)
    exp.record(_sample_snaps(), rx_speed=512.0, tx_speed=128.0, ts=100.0)
    exp.save(out, ended_at=101.0)
    with out.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert tuple(rows[0].keys()) == CSV_FIELDS
    assert len(rows) == 2 and rows[0]["host"] == "1.1.1.1" and rows[1]["rtt_ms"] == ""

def test_invalid_export_path_raises(tmp_path):
    exp = SessionExporter()
    with pytest.raises(ValueError):
        exp.save()
    with pytest.raises(ValueError):
        exp.save(tmp_path / "bad.txt")
