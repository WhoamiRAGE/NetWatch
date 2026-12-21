from __future__ import annotations
import csv
import json
from pathlib import Path
import time

CSV_FIELDS = (
    "timestamp", "iso_time", "host", "kind", "rtt_ms", "avg_ms", "p95_ms",
    "jitter_ms", "loss_pct", "mos", "grade", "status_code", "detail", "error",
    "rx_bps", "tx_bps",
)


class SessionExporter:
    def __init__(self, export_path: str | Path | None = None, started_at: float | None = None) -> None:
        self.export_path = Path(export_path).expanduser() if export_path is not None else None
        self.started_at = time.time() if started_at is None else float(started_at)
        self.rows: list[dict] = []
        self.peak_rx_bps: float = 0.0
        self.peak_tx_bps: float = 0.0
        self._latest_by_host: dict[str, dict] = {}

    def record(self, snapshots: dict[str, dict], rx_speed: float = 0.0, tx_speed: float = 0.0, ts: float | None = None) -> None:
        rx = max(0.0, float(rx_speed))
        tx = max(0.0, float(tx_speed))
        self.peak_rx_bps = max(self.peak_rx_bps, rx)
        self.peak_tx_bps = max(self.peak_tx_bps, tx)
        for host, snap in snapshots.items():
            stats = snap.get("stats") or {}
            row_ts = snap.get("timestamp") if ts is None else ts
            row_ts = time.time() if row_ts is None else float(row_ts)
            iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(row_ts))
            self.rows.append({
                "timestamp": round(row_ts, 3),
                "iso_time": iso,
                "host": host,
                "kind": snap.get("kind", "icmp"),
                "rtt_ms": snap.get("last"),
                "avg_ms": stats.get("avg"),
                "p95_ms": stats.get("p95"),
                "jitter_ms": stats.get("jitter"),
                "loss_pct": stats.get("loss_pct"),
                "mos": stats.get("mos"),
                "grade": stats.get("grade"),
                "status_code": snap.get("status_code"),
                "detail": snap.get("detail", ""),
                "error": snap.get("error"),
                "rx_bps": round(rx, 2),
                "tx_bps": round(tx, 2),
            })
            self._latest_by_host[host] = snap

    def summary(self, ended_at: float | None = None) -> dict:
        end = time.time() if ended_at is None else float(ended_at)
        duration_s = round(max(0.0, end - self.started_at), 2)
        hosts_out = []
        for host, snap in self._latest_by_host.items():
            stats = snap.get("stats") or {}
            sent = int(snap.get("sent", stats.get("sent", 0)))
            lost = int(snap.get("lost", stats.get("lost", 0)))
            received = int(snap.get("received", max(0, sent - lost)))
            loss_pct = round((lost / sent) * 100.0, 1) if sent > 0 else 0.0
            hosts_out.append({
                "host": host,
                "kind": snap.get("kind", "icmp"),
                "sent": sent,
                "received": received,
                "lost": lost,
                "loss_pct": loss_pct,
                "avg_ms": stats.get("avg"),
                "min_ms": stats.get("min"),
                "max_ms": stats.get("max"),
                "p95_ms": stats.get("p95"),
                "jitter_ms": stats.get("jitter"),
                "mos": stats.get("mos"),
                "grade": stats.get("grade"),
            })
        return {
            "duration_s": duration_s,
            "samples_recorded": len(self.rows),
            "peak_rx_bps": round(self.peak_rx_bps, 2),
            "peak_tx_bps": round(self.peak_tx_bps, 2),
            "hosts": hosts_out,
        }

    def save(self, path: str | Path | None = None, ended_at: float | None = None) -> Path:
        target = self.export_path if path is None else Path(path).expanduser()
        if target is None:
            raise ValueError("export path is required")
        suffix = target.suffix.lower()
        if suffix not in (".json", ".csv"):
            raise ValueError("export path must end with .json or .csv")
        target.parent.mkdir(parents=True, exist_ok=True)
        if suffix == ".json":
            payload = {"summary": self.summary(ended_at=ended_at), "samples": self.rows}
            target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        else:
            with target.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
                writer.writeheader()
                writer.writerows(self.rows)
        return target
