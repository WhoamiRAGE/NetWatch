from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys
import time
from typing import Iterator, TextIO


@dataclass(frozen=True, slots=True)
class StreamRecord:
    ts: float
    seq: int
    host: str
    kind: str = "icmp"
    ok: bool = False
    latency_ms: float | None = None
    status_code: int | None = None
    detail: str = ""
    error: str | None = None
    sent: int = 0
    lost: int = 0
    loss_pct: float = 0.0
    jitter_ms: float | None = None
    mos: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> StreamRecord:
        if not isinstance(data, dict):
            raise ValueError("Stream record must be a JSON object")
        if "host" not in data or "seq" not in data:
            raise ValueError("Stream record requires host and seq fields")

        lat_raw = data.get("latency_ms")
        lat = None if lat_raw is None else float(lat_raw)
        code_raw = data.get("status_code")
        code = None if code_raw is None else int(code_raw)
        jit_raw = data.get("jitter_ms")
        jit = None if jit_raw is None else float(jit_raw)
        mos_raw = data.get("mos")
        mos = None if mos_raw is None else float(mos_raw)
        err_raw = data.get("error")
        err = None if err_raw is None else str(err_raw)

        return cls(
            ts=float(data.get("ts", 0.0)),
            seq=int(data["seq"]),
            host=str(data["host"]),
            kind=str(data.get("kind", "icmp")),
            ok=bool(data.get("ok", lat is not None)),
            latency_ms=lat,
            status_code=code,
            detail=str(data.get("detail", "") or ""),
            error=err,
            sent=int(data.get("sent", 0) or 0),
            lost=int(data.get("lost", 0) or 0),
            loss_pct=float(data.get("loss_pct", 0.0) or 0.0),
            jitter_ms=jit,
            mos=mos,
        )


def snapshot_to_records(
    snapshots: dict[str, dict],
    seq: int,
    ts: float | None = None,
) -> list[StreamRecord]:
    stamp = time.time() if ts is None else float(ts)
    records: list[StreamRecord] = []
    for host, snap in snapshots.items():
        stats = snap.get("stats") or {}
        sent = int(snap.get("sent", 0) or 0)
        lost = int(snap.get("lost", 0) or 0)
        last_raw = snap.get("last")
        lat = None if last_raw is None else float(last_raw)

        loss_raw = stats.get("loss_pct")
        if loss_raw is None:
            loss_pct = round((lost / sent) * 100.0, 2) if sent > 0 else 0.0
        else:
            loss_pct = float(loss_raw)

        jit_raw = stats.get("jitter_ms")
        if jit_raw is None:
            jit_raw = stats.get("jitter")
        jit = None if jit_raw is None else float(jit_raw)

        mos_raw = stats.get("mos")
        mos = None if mos_raw is None else float(mos_raw)

        code_raw = snap.get("status_code")
        code = None if code_raw is None else int(code_raw)

        err_raw = snap.get("error")
        err = None if lat is not None else (str(err_raw) if err_raw else "Timeout")

        records.append(
            StreamRecord(
                ts=float(snap.get("timestamp") or stamp),
                seq=int(seq),
                host=str(snap.get("host") or host),
                kind=str(snap.get("kind") or "icmp"),
                ok=lat is not None,
                latency_ms=lat,
                status_code=code,
                detail=str(snap.get("detail") or ""),
                error=err,
                sent=sent,
                lost=lost,
                loss_pct=loss_pct,
                jitter_ms=jit,
                mos=mos,
            )
        )
    return records


class StreamWriter:
    def __init__(self, stream: TextIO | None = None, path: str | Path | None = None) -> None:
        if stream is not None and path is not None:
            raise ValueError("Provide either stream or path, not both")
        self._owns_stream = False
        if path is not None:
            target = Path(path).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            self._stream = target.open("a", encoding="utf-8")
            self._owns_stream = True
        else:
            self._stream = sys.stdout if stream is None else stream

    def write_record(self, rec: StreamRecord) -> str:
        line = json.dumps(rec.to_dict(), separators=(",", ":"))
        self._stream.write(line + "\n")
        self._stream.flush()
        return line

    def write_snapshots(
        self,
        snapshots: dict[str, dict],
        seq: int,
        ts: float | None = None,
    ) -> list[StreamRecord]:
        records = snapshot_to_records(snapshots, seq=seq, ts=ts)
        for rec in records:
            self.write_record(rec)
        return records

    def close(self) -> None:
        if self._owns_stream:
            self._stream.close()
            self._owns_stream = False

    def __enter__(self) -> StreamWriter:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def load_replay(path: str | Path, strict: bool = False) -> list[StreamRecord]:
    src = Path(path).expanduser()
    records: list[StreamRecord] = []
    with src.open("r", encoding="utf-8") as handle:
        for lineno, raw in enumerate(handle, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                records.append(StreamRecord.from_dict(data))
            except (json.JSONDecodeError, ValueError, TypeError) as exc:
                if strict:
                    raise ValueError(f"Invalid stream record at line {lineno}: {exc}") from exc
                continue
    return records


def group_replay_ticks(records: list[StreamRecord]) -> list[list[StreamRecord]]:
    buckets: dict[int, list[StreamRecord]] = {}
    for rec in records:
        buckets.setdefault(rec.seq, []).append(rec)
    return list(buckets.values())


def iter_replay_ticks(
    path: str | Path,
    strict: bool = False,
) -> Iterator[tuple[int, list[StreamRecord]]]:
    for tick in group_replay_ticks(load_replay(path, strict=strict)):
        yield tick[0].seq, tick
