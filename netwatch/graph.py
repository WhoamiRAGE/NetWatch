from collections import deque
import math
from rich.text import Text

_BLOCKS = " ▁▂▃▄▅▆▇█"
NL = chr(10)
ping_history: deque[float | None] = deque(maxlen=120)

def update_ping(value: float | int | str | None) -> None:
    if value is None or value == "Timeout":
        ping_history.append(None)
        return
    try:
        num = float(value)
        ping_history.append(num if num > 0 else None)
    except (TypeError, ValueError):
        ping_history.append(None)

def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)

def _calc_mos(avg_ms: float, jitter_ms: float, loss_pct: float) -> tuple[float, str]:
    eff_latency = avg_ms + (jitter_ms * 2.0) + 10.0
    if eff_latency < 160.0:
        r_val = 93.2 - (eff_latency / 40.0)
    else:
        r_val = 93.2 - ((eff_latency - 120.0) / 10.0)
    r_val = max(0.0, min(100.0, r_val - (2.5 * loss_pct)))
    mos = 1.0 + (0.035 * r_val) + (r_val * (r_val - 60.0) * (100.0 - r_val) * 7e-6)
    mos = round(max(1.0, min(4.5, mos)), 2)
    if mos >= 4.2:
        grade = "Optimal"
    elif mos >= 3.8:
        grade = "Good"
    elif mos >= 3.1:
        grade = "Fair"
    else:
        grade = "Degraded"
    return mos, grade

def get_ping_stats(history=None, good_ms: float = 25.0, warning_ms: float = 60.0) -> dict:
    samples = list(ping_history if history is None else history)
    sent = len(samples)
    valid = [x for x in samples if x is not None and x > 0]
    lost = sent - len(valid)
    loss_pct = round((lost / sent) * 100, 1) if sent > 0 else 0.0
    buckets = {
        "fast": sum(1 for x in valid if x < good_ms),
        "normal": sum(1 for x in valid if good_ms <= x <= warning_ms),
        "high": sum(1 for x in valid if x > warning_ms),
        "loss": lost,
    }
    if not valid:
        return {
            "cur": None, "avg": None, "median": None, "p95": None, "p99": None,
            "min": None, "max": None, "jitter": 0.0, "std_dev": 0.0,
            "stability": 0.0, "loss_pct": loss_pct, "sent": sent, "lost": lost,
            "mos": 1.0, "grade": "No Signal", "buckets": buckets,
        }
    sorted_v = sorted(valid)
    avg_val = sum(valid) / len(valid)
    diffs = [abs(valid[i] - valid[i - 1]) for i in range(1, len(valid))]
    jitter = sum(diffs) / len(diffs) if diffs else 0.0
    variance = sum((x - avg_val) ** 2 for x in valid) / len(valid)
    std_dev = math.sqrt(variance)
    stable_cnt = sum(1 for x in valid if abs(x - avg_val) <= 15.0)
    stability = round((stable_cnt / len(valid)) * 100.0, 1)
    mos, grade = _calc_mos(avg_val, jitter, loss_pct)
    return {
        "cur": round(valid[-1], 2), "avg": round(avg_val, 2),
        "median": round(_percentile(sorted_v, 50), 2),
        "p95": round(_percentile(sorted_v, 95), 2),
        "p99": round(_percentile(sorted_v, 99), 2),
        "min": round(sorted_v[0], 2), "max": round(sorted_v[-1], 2),
        "jitter": round(jitter, 2), "std_dev": round(std_dev, 2),
        "stability": stability, "loss_pct": loss_pct, "sent": sent, "lost": lost,
        "mos": mos, "grade": grade, "buckets": buckets,
    }

def _bar_style(val: float | None, good_ms: float = 25.0, warning_ms: float = 60.0) -> str:
    if val is None or val <= 0:
        return "bold red"
    if val < good_ms:
        return "bold green"
    if val <= warning_ms:
        return "yellow"
    return "bold red"

def render_sparkline(history, width: int = 14, good_ms: float = 25.0, warning_ms: float = 60.0) -> Text:
    samples = list(history)[-max(1, width):]
    out = Text()
    if not samples:
        out.append("-" * min(4, width), style="dim")
        return out
    valid = [x for x in samples if x is not None and x > 0]
    low = min(valid) if valid else 0.0
    high = max(valid) if valid else 1.0
    span = high - low
    for val in samples:
        if val is None or val <= 0:
            out.append("×", style="bold red")
        else:
            idx = 4 if span <= 0 else max(1, min(8, int(round(1 + max(0.0, min(1.0, (val - low) / span)) * 7))))
            out.append(_BLOCKS[idx], style=_bar_style(val, good_ms, warning_ms))
    return out

def render_graph(history=None, width: int = 52, height: int = 7, interval: float = 1.0, good_ms: float = 25.0, warning_ms: float = 60.0) -> Text:
    width = max(28, width)
    height = max(4, height)
    samples = list(ping_history if history is None else history)[-width:]
    valid = [x for x in samples if x is not None and x > 0]
    out = Text()
    if not valid:
        out.append("┌" + ("─" * width) + "┐" + NL, style="bright_black")
        for _ in range(height):
            out.append("│" + (" " * width) + "│" + NL, style="bright_black")
        out.append("└" + ("─" * width) + "┘" + NL, style="bright_black")
        out.append("  Collecting initial ICMP samples...", style="dim")
        return out
    stats = get_ping_stats(samples, good_ms=good_ms, warning_ms=warning_ms)
    low, high = min(valid), max(valid)
    floor = max(0.0, low * 0.85)
    ceil = high * 1.12 if high > floor else floor + 10.0
    span = max(1.0, ceil - floor)
    total_levels = height * 8
    avg_val = stats["avg"] or floor
    avg_level = int(round(max(0.0, min(1.0, (avg_val - floor) / span)) * total_levels))
    avg_row = min(height - 1, max(0, avg_level // 8))
    padded: list[float | None] = [None] * (width - len(samples)) + samples
    has_data = [False] * (width - len(samples)) + [True] * len(samples)
    cols: list[tuple[int, float | None, bool]] = []
    for val, active in zip(padded, has_data):
        if not active:
            cols.append((-2, None, False))
        elif val is None or val <= 0:
            cols.append((-1, None, True))
        else:
            norm = max(0.0, min(1.0, (val - floor) / span))
            cols.append((max(1, int(round(norm * total_levels))), val, True))
    out.append("┌" + ("─" * width) + "┐", style="bright_black")
    out.append(f" {ceil:.1f} ms" + NL, style="dim")
    for row in range(height - 1, -1, -1):
        out.append("│", style="bright_black")
        row_base = row * 8
        for lvl, val, active in cols:
            if not active or lvl <= row_base:
                if active and lvl == -1:
                    out.append("×" if row == 0 else "┊", style="bold red" if row == 0 else "dim red")
                else:
                    out.append("┄" if row == avg_row else " ", style="dim cyan" if row == avg_row else "")
            elif lvl >= row_base + 8:
                out.append("█", style=_bar_style(val, good_ms, warning_ms))
            else:
                out.append(_BLOCKS[lvl - row_base], style=_bar_style(val, good_ms, warning_ms))
        out.append("│", style="bright_black")
        if row == avg_row and row not in (0, height - 1):
            out.append(f" avg {avg_val:.1f} ms" + NL, style="cyan")
        elif row == 0:
            out.append(f" {floor:.1f} ms" + NL, style="dim")
        else:
            out.append(NL)
    out.append("└" + ("─" * width) + "┘" + NL, style="bright_black")
    total_sec = int(round(width * interval))
    left_lbl, mid_lbl, right_lbl = f"-{total_sec}s", f"-{total_sec // 2}s", "now"
    pad_left = max(1, (width // 2) - len(left_lbl) - (len(mid_lbl) // 2))
    pad_right = max(1, width - len(left_lbl) - pad_left - len(mid_lbl) - len(right_lbl))
    out.append(" " + left_lbl + (" " * pad_left) + mid_lbl + (" " * pad_right) + right_lbl + NL, style="dim")
    cur_v, min_v, avg_v, p95_v, max_v = stats["cur"], stats["min"], stats["avg"], stats["p95"], stats["max"]
    out.append(" CUR ", style="dim"); out.append(f"{cur_v}ms", style=_bar_style(cur_v, good_ms, warning_ms))
    out.append("  MIN ", style="dim"); out.append(f"{min_v}ms", style="green")
    out.append("  AVG ", style="dim"); out.append(f"{avg_v}ms", style="cyan")
    out.append("  P95 ", style="dim"); out.append(f"{p95_v}ms", style=_bar_style(p95_v, good_ms, warning_ms))
    out.append("  MAX ", style="dim"); out.append(f"{max_v}ms", style=_bar_style(max_v, good_ms, warning_ms))
    return out
