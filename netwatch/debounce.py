from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import time


@dataclass(frozen=True, slots=True)
class DebouncedAlert:
    timestamp: float
    host: str
    metric: str
    severity: str
    message: str
    resolved: bool = False

    def format_line(self) -> str:
        ts_str = time.strftime("%H:%M:%S", time.localtime(self.timestamp))
        tag = "RESOLVED" if self.resolved else self.severity.upper()
        return f"[{ts_str}] {tag}: {self.message}"


@dataclass(slots=True)
class _CondState:
    breach_streak: int = 0
    recover_streak: int = 0
    active: bool = False
    last_fired_at: float | None = None


class AlertDebouncer:
    def __init__(
        self,
        alert_rtt_ms: float = 100.0,
        max_loss_pct: float = 5.0,
        min_mos: float = 3.5,
        bell: bool = False,
        debounce_samples: int = 2,
        recovery_samples: int = 2,
        hysteresis_pct: float = 10.0,
        cooldown_s: float = 0.0,
        max_recent: int = 50,
    ) -> None:
        if alert_rtt_ms <= 0:
            raise ValueError("alert_rtt_ms must be > 0")
        if not (0.0 <= max_loss_pct <= 100.0):
            raise ValueError("max_loss_pct must be between 0 and 100")
        if not (1.0 <= min_mos <= 4.5):
            raise ValueError("min_mos must be between 1.0 and 4.5")
        if debounce_samples < 1:
            raise ValueError("debounce_samples must be >= 1")
        if recovery_samples < 1:
            raise ValueError("recovery_samples must be >= 1")
        if not (0.0 <= hysteresis_pct < 100.0):
            raise ValueError("hysteresis_pct must be between 0 and 100")
        self.alert_rtt_ms = float(alert_rtt_ms)
        self.max_loss_pct = float(max_loss_pct)
        self.min_mos = float(min_mos)
        self.bell = bool(bell)
        self.debounce_samples = int(debounce_samples)
        self.recovery_samples = int(recovery_samples)
        self.hysteresis_pct = float(hysteresis_pct)
        self.cooldown_s = max(0.0, float(cooldown_s))
        self._states: dict[tuple[str, str], _CondState] = {}
        self._recent: deque[DebouncedAlert] = deque(maxlen=max_recent)

    def _update(
        self,
        host: str,
        metric: str,
        breach: bool,
        clear: bool,
        severity: str,
        breach_msg: str,
        clear_msg: str,
        ts: float,
    ) -> DebouncedAlert | None:
        key = (host, metric)
        st = self._states.setdefault(key, _CondState())
        if breach:
            st.breach_streak += 1
            st.recover_streak = 0
            if not st.active and st.breach_streak >= self.debounce_samples:
                st.active = True
                st.last_fired_at = ts
                ev = DebouncedAlert(ts, host, metric, severity, breach_msg, resolved=False)
                self._recent.append(ev)
                return ev
            if st.active and self.cooldown_s > 0 and (st.last_fired_at is None or ts - st.last_fired_at >= self.cooldown_s):
                st.last_fired_at = ts
                ev = DebouncedAlert(ts, host, metric, severity, breach_msg, resolved=False)
                self._recent.append(ev)
                return ev
            return None
        if clear:
            st.breach_streak = 0
            if st.active:
                st.recover_streak += 1
                if st.recover_streak >= self.recovery_samples:
                    st.active = False
                    st.recover_streak = 0
                    st.last_fired_at = None
                    ev = DebouncedAlert(ts, host, metric, "info", clear_msg, resolved=True)
                    self._recent.append(ev)
                    return ev
            return None
        st.breach_streak = 0
        st.recover_streak = 0
        return None

    def evaluate(self, host: str, snap: dict, now: float | None = None) -> list[DebouncedAlert]:
        ts = time.time() if now is None else float(now)
        stats = snap.get("stats") or {}
        sent = int(snap.get("sent", stats.get("sent", 0)) or 0)
        last_raw = snap.get("last")
        last = None if last_raw is None else float(last_raw)
        loss_pct = float(stats.get("loss_pct", 0.0) or 0.0)
        mos_raw = stats.get("mos")
        mos = None if mos_raw is None else float(mos_raw)
        err_text = str(snap.get("error") or "Timeout")

        h_frac = self.hysteresis_pct / 100.0
        rtt_clear = self.alert_rtt_ms * (1.0 - h_frac)
        loss_clear = self.max_loss_pct * (1.0 - h_frac)
        mos_clear = min(4.5, self.min_mos * (1.0 + h_frac))

        events: list[DebouncedAlert] = []
        checks = [
            (
                "down",
                sent > 0 and last is None,
                last is not None,
                "critical",
                f"{host} unreachable ({err_text})",
                f"{host} reachable ({last:.1f} ms)" if last is not None else f"{host} reachable",
            ),
            (
                "rtt",
                last is not None and last > self.alert_rtt_ms,
                last is not None and last <= rtt_clear,
                "warning",
                f"{host} high RTT ({last:.1f} ms > {self.alert_rtt_ms:g} ms)" if last is not None else "",
                f"{host} RTT recovered ({last:.1f} ms)" if last is not None else "",
            ),
            (
                "loss",
                sent > 0 and loss_pct > self.max_loss_pct,
                sent > 0 and loss_pct <= loss_clear,
                "critical" if loss_pct >= 20.0 else "warning",
                f"{host} packet loss {loss_pct:.1f}% (> {self.max_loss_pct:g}%)",
                f"{host} packet loss recovered ({loss_pct:.1f}%)",
            ),
            (
                "mos",
                sent > 0 and mos is not None and mos < self.min_mos,
                mos is not None and mos >= mos_clear,
                "warning",
                f"{host} MOS {mos:.2f} (< {self.min_mos:.2f})" if mos is not None else "",
                f"{host} MOS recovered ({mos:.2f})" if mos is not None else "",
            ),
        ]
        for metric, breach, clear, sev, b_msg, c_msg in checks:
            ev = self._update(host, metric, breach, clear, sev, b_msg, c_msg, ts)
            if ev is not None:
                events.append(ev)
        return events

    def recent(self, limit: int = 4) -> list[DebouncedAlert]:
        if limit <= 0:
            return []
        return list(self._recent)[-limit:]

    def should_bell(self, events: list[DebouncedAlert]) -> bool:
        return self.bell and any(not ev.resolved for ev in events)

    def reset(self) -> None:
        self._states.clear()
        self._recent.clear()
