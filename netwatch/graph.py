from collections import deque

_BLOCKS = " ▁▂▃▄▅▆▇█"
ping_history: deque[float | None] = deque(maxlen=48)


def update_ping(value: float | int | str | None) -> None:
    if value is None or value == "Timeout":
        ping_history.append(None)
        return
    try:
        num = float(value)
        ping_history.append(num if num > 0 else None)
    except (TypeError, ValueError):
        ping_history.append(None)


def get_ping_stats(history=None) -> dict:
    samples = list(ping_history if history is None else history)
    sent = len(samples)
    valid = [x for x in samples if x is not None and x > 0]
    lost = sent - len(valid)
    loss_pct = round((lost / sent) * 100, 1) if sent > 0 else 0.0

    if not valid:
        return {"cur": None, "avg": None, "min": None, "max": None, "jitter": 0.0, "loss_pct": loss_pct, "sent": sent, "lost": lost}

    diffs = [abs(valid[i] - valid[i - 1]) for i in range(1, len(valid))]
    jitter = round(sum(diffs) / len(diffs), 2) if diffs else 0.0

    return {
        "cur": round(valid[-1], 2),
        "avg": round(sum(valid) / len(valid), 2),
        "min": round(min(valid), 2),
        "max": round(max(valid), 2),
        "jitter": jitter,
        "loss_pct": loss_pct,
        "sent": sent,
        "lost": lost,
    }


def render_graph(history=None, width: int = 48, height: int = 6) -> str:
    samples = list(ping_history if history is None else history)[-width:]
    valid = [x for x in samples if x is not None and x > 0]

    if not valid:
        empty = ["│" + (" " * width) + "│" for _ in range(height)]
        return "\n".join(["┌" + ("─" * width) + "┐", *empty, "└" + ("─" * width) + "┘\n  waiting for samples..."])

    low = min(valid)
    high = max(valid)
    floor = max(0.0, low * 0.85)
    ceil = high * 1.1 if high > floor else floor + 10.0
    span = max(1.0, ceil - floor)
    total_levels = height * 8

    padded = [None] * (width - len(samples)) + samples
    cols = []
    for val in padded:
        if val is None or val <= 0:
            cols.append(-1)
        else:
            norm = max(0.0, min(1.0, (val - floor) / span))
            cols.append(max(1, int(round(norm * total_levels))))

    lines = ["┌" + ("─" * width) + "┐"]
    for row in range(height - 1, -1, -1):
        row_chars = []
        row_base = row * 8
        for lvl in cols:
            if lvl == -1:
                row_chars.append("×" if row == 0 else " ")
            elif lvl <= row_base:
                row_chars.append(" ")
            elif lvl >= row_base + 8:
                row_chars.append("█")
            else:
                row_chars.append(_BLOCKS[lvl - row_base])

        label = ""
        if row == height - 1:
            label = f" {ceil:.1f} ms"
        elif row == height // 2:
            label = f" {(floor + ceil) / 2:.1f} ms"
        elif row == 0:
            label = f" {floor:.1f} ms"

        lines.append("│" + "".join(row_chars) + "│" + label)

    lines.append("└" + ("─" * width) + "┘")
    stats = get_ping_stats(samples)
    lines.append(f"  cur: {stats['cur']} ms   avg: {stats['avg']} ms   min: {stats['min']} ms   max: {stats['max']} ms")
    return "\n".join(lines)
