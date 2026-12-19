from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import time

@dataclass(slots=True)
class AlertEvent:
    timestamp: float
    host: str
    kind: str
    severity: str
    value: float | None
    threshold: float | None
    message: str

    def format_line(self) -> str:
        hms = time.strftime("%H:%M:%S", time.localtime(self.timestamp))
        return f"[{hms}] {self.host} {self.message}"

    def to_dict(self) -> dict:
        return {
            "timestamp": round(self.timestamp, 3),
            "host": self.host,
            "kind": self.kind,
            "severity": self.severity,
            "value": self.value,
            "threshold": self.threshold,
            "message": self.message,
        }

class AlertManager:
    def __init__(
        self,
        alert_rtt_ms: float = 100.0,
        max_loss_pct: float = 5.0,
        min_mos: float = 3.5,
        max_events: int = 50,
        bell: bool = False,
        cooldown_s: float = 0.0,
        min_loss_samples: int = 3,
    ) -> None:
        if max_events <= 0:
            raise ValueError("max_events must be > 0")
        if cooldown_s < 0:
            raise ValueError("cooldown_s must be >= 0")
        if min_loss_samples <= 0:
            raise ValueError("min_loss_samples must be > 0")
        self.alert_rtt_ms = alert_rtt_ms
        self.max_loss_pct = max_loss_pct
        self.min_mos = min_mos
        self.bell = bell
        self.cooldown_s = cooldown_s
        self.min_loss_samples = min_loss_samples
        self.events: deque[AlertEvent] = deque(maxlen=max_events)
        self._last_fired: dict[tuple[str, str], float] = {}

    def _emit(self, host, kind, severity, value, threshold, message, ts) -> AlertEvent | None:
        key = (host, kind)
        prev = self._last_fired.get(key)
        if self.cooldown_s > 0 and prev is not None and (ts - prev) < self.cooldown_s:
            return None
        self._last_fired[key] = ts
        ev = AlertEvent(ts, host, kind, severity, value, threshold, message)
        self.events.append(ev)
        return ev

    def evaluate(self, host: str, snapshot: dict, ts: float | None = None) -> list[AlertEvent]:
        now = snapshot.get("timestamp") if ts is None else ts
        now = time.time() if now is None else float(now)
        last = snapshot.get("last")
        stats = snapshot.get("stats") or {}
        sent = int(snapshot.get("sent", stats.get("sent", 0)))
        fired: list[AlertEvent] = []
        if last is None:
            ev = self._emit(host, "timeout", "critical", None, None, "timeout (packet lost)", now)
            if ev:
                fired.append(ev)
        elif float(last) > self.alert_rtt_ms:
            val = round(float(last), 2)
            msg = f"spike: {val:.1f} ms (> {self.alert_rtt_ms:.0f} ms)"
            ev = self._emit(host, "rtt", "warning", val, self.alert_rtt_ms, msg, now)
            if ev:
                fired.append(ev)
        loss_pct = stats.get("loss_pct")
        if sent >= self.min_loss_samples and loss_pct is not None and float(loss_pct) > self.max_loss_pct:
            lp = float(loss_pct)
            sev = "critical" if lp >= 25.0 else "warning"
            msg = f"packet loss: {lp:.1f}% (> {self.max_loss_pct:.1f}%)"
            ev = self._emit(host, "loss", sev, lp, self.max_loss_pct, msg, now)
            if ev:
                fired.append(ev)
        mos = stats.get("mos")
        grade = stats.get("grade")
        if mos is not None and grade != "No Signal" and float(mos) < self.min_mos:
            mv = float(mos)
            msg = f"low MOS: {mv:.2f} (< {self.min_mos:.2f})"
            ev = self._emit(host, "mos", "warning", mv, self.min_mos, msg, now)
            if ev:
                fired.append(ev)
        return fired

    def recent(self, limit: int = 8) -> list[AlertEvent]:
        return list(self.events)[-limit:] if limit > 0 else []

    def should_bell(self, events: list[AlertEvent]) -> bool:
        return self.bell and bool(events)
