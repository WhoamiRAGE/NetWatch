from __future__ import annotations

import shutil
import socket
import sys
import time
import psutil
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from netwatch import __version__
from netwatch.alerts import AlertManager
from netwatch.config import NetWatchConfig
from netwatch.debounce import AlertDebouncer
from netwatch.exporter import SessionExporter
from netwatch.gateway import TraceRunner, TraceState, get_default_gateway
from netwatch.graph import get_ping_stats, ping_history, render_graph, render_sparkline, update_ping
from netwatch.keys import KeyReader
from netwatch.ping import get_ping
from netwatch.probes import ProbeResult, parse_target
from netwatch.sampler import HostState, MultiHostSampler
from netwatch.stream import StreamWriter, group_replay_ticks, load_replay
from netwatch.wifi import get_wifi_info

_VIRTUAL_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap")
_KIND_STYLE = {
    "icmp": "cyan",
    "tcp": "magenta",
    "dns": "yellow",
    "http": "blue",
}


def format_speed(speed: float) -> str:
    if speed >= 1024 * 1024:
        return f"{speed / (1024 * 1024):.2f} MB/s"
    if speed >= 1024:
        return f"{speed / 1024:.2f} KB/s"
    return f"{speed:.0f} B/s"


def format_bytes(num: int) -> str:
    val = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0:
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} PB"


def _read_physical_bytes() -> tuple[int, int]:
    rx = tx = 0
    for iface, counters in psutil.net_io_counters(pernic=True).items():
        if iface == "lo" or iface.startswith(_VIRTUAL_PREFIXES):
            continue
        rx += counters.bytes_recv
        tx += counters.bytes_sent
    return rx, tx


def _get_ipv4(iface: str) -> str:
    for addr in psutil.net_if_addrs().get(iface, []):
        if addr.family == socket.AF_INET:
            return addr.address
    return "-"


def _signal_bar(signal_str: str) -> str:
    try:
        dbm = int(signal_str.split()[0])
    except Exception:
        return escape(signal_str)
    if dbm >= -55:
        bars = "[bold green]▂▄▆█[/bold green] Excellent"
    elif dbm >= -67:
        bars = "[green]▂▄▆[/green][dim]█[/dim] Good"
    elif dbm >= -75:
        bars = "[yellow]▂▄[/yellow][dim]▆█[/dim] Fair"
    else:
        bars = "[red]▂[/red][dim]▄▆█[/dim] Weak"
    return f"{dbm} dBm  {bars}"


def _active_link_fallback() -> dict[str, str]:
    for iface, info in psutil.net_if_stats().items():
        if iface != "lo" and not iface.startswith(_VIRTUAL_PREFIXES) and info.isup:
            speed = f"{info.speed} Mbps" if info.speed > 0 else "Active"
            return {"interface": iface, "ssid": "Wired / Ethernet", "signal": "N/A", "rx_rate": speed, "tx_rate": speed}
    return {}


def _ms_color(val: float | None, good_ms: float, warning_ms: float) -> str:
    if val is None or val <= 0:
        return "bold red"
    if val < good_ms:
        return "bold green"
    if val <= warning_ms:
        return "yellow"
    return "bold red"


def _dist_bar(count: int, total: int, color: str, bar_len: int = 12) -> Text:
    pct = (count / total * 100.0) if total > 0 else 0.0
    filled = min(bar_len, max(1 if count > 0 else 0, int(round((pct / 100.0) * bar_len)) if count > 0 else 0))
    t = Text()
    t.append("█" * filled, style=color)
    t.append("░" * (bar_len - filled), style="bright_black")
    t.append(f" {pct:4.0f}% ({count})", style="dim")
    return t


def _infer_kind(host: str, snap: dict) -> str:
    raw_kind = snap.get("kind")
    if isinstance(raw_kind, str) and raw_kind.strip():
        return raw_kind.strip().lower()
    try:
        return parse_target(host).kind
    except ValueError:
        return "icmp"


def _build_analysis_panel(stats: dict, good_ms: float = 25.0, warning_ms: float = 60.0) -> Panel:
    mos, grade = stats["mos"], stats["grade"]
    mos_color = "bold green" if mos >= 4.2 else ("green" if mos >= 3.8 else ("yellow" if mos >= 3.1 else "bold red"))
    summary = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    summary.add_column("Metric", style="dim", width=15, no_wrap=True)
    summary.add_column("Value", style="bold")
    med_v, p95_v, p99_v = stats["median"], stats["p95"], stats["p99"]
    p50 = f"{med_v} ms" if med_v is not None else "-"
    p95 = f"{p95_v} ms" if p95_v is not None else "-"
    p99 = f"{p99_v} ms" if p99_v is not None else "-"
    jitter, std_dev, stability = stats["jitter"], stats["std_dev"], stats["stability"]
    summary.add_row("Quality / MOS", f"[{mos_color}]{mos:.2f} / 4.50  ({grade})[/{mos_color}]")
    summary.add_row("P50 / P95 / P99", f"[white]{p50}[/white] [dim]/[/dim] [yellow]{p95}[/yellow] [dim]/[/dim] [red]{p99}[/red]")
    summary.add_row("Jitter / StdDev", f"[cyan]{jitter} ms[/cyan] [dim]/[/dim] [white]{std_dev} ms[/white]")
    summary.add_row("Stability", f"[green]{stability}%[/green] [dim](within ±15 ms)[/dim]")
    dist = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    dist.add_column("Band", style="dim", width=11, no_wrap=True)
    dist.add_column("Bar")
    total, b = max(1, stats["sent"]), stats["buckets"]
    dist.add_row(f"< {good_ms:g} ms", _dist_bar(b["fast"], total, "bold green"))
    dist.add_row(f"{good_ms:g}-{warning_ms:g} ms", _dist_bar(b["normal"], total, "yellow"))
    dist.add_row(f"> {warning_ms:g} ms", _dist_bar(b["high"], total, "bold red"))
    dist.add_row("Timeout", _dist_bar(b["loss"], total, "red"))
    return Panel(Group(summary, Text(""), dist), title="[bold cyan]Statistical & Quality Analysis[/bold cyan]", border_style="bright_black")


def _build_targets_panel(
    snapshots: dict[str, dict],
    primary_host: str,
    good_ms: float,
    warning_ms: float,
    gateway: str | None = None,
) -> Panel:
    table = Table(show_header=True, header_style="bold cyan", box=None, expand=True, padding=(0, 1))
    table.add_column("Host", justify="left", no_wrap=True, overflow="ellipsis", max_width=32)
    table.add_column("Type", justify="center", no_wrap=True)
    for name, just in (("Cur", "right"), ("Avg", "right"), ("P95", "right"), ("Loss", "right"), ("MOS", "right"), ("Trend", "center"), ("Status", "right")):
        table.add_column(name, justify=just, no_wrap=True)

    for h, snap in snapshots.items():
        hist = snap.get("history", [])
        st = get_ping_stats(hist, good_ms=good_ms, warning_ms=warning_ms)
        last = snap.get("last")
        sent = int(snap.get("sent", len(hist)))
        kind = _infer_kind(h, snap)
        avg_v, p95_v, lp, mos = st["avg"], st["p95"], st["loss_pct"], st["mos"]

        host_txt = Text()
        if h == primary_host:
            host_txt.append("▸ ", style="bold cyan")
            host_txt.append(h, style="bold cyan")
        else:
            host_txt.append("  ")
            host_txt.append(h)
        if gateway and h == gateway:
            host_txt.append(" [GW]", style="dim yellow")

        kind_txt = Text(kind.upper(), style=_KIND_STYLE.get(kind, "white"))

        if sent == 0 and last is None:
            cur_s = Text("-", style="dim")
            status_s = Text("● WAIT", style="dim")
        elif last is not None:
            cc = _ms_color(float(last), good_ms, warning_ms)
            cur_s = Text(f"{float(last):.1f} ms", style=cc)
            code = snap.get("status_code")
            suffix = f" {code}" if code is not None else ""
            status_s = Text(f"● UP{suffix}", style="bold green")
        else:
            err = snap.get("error") or "Timeout"
            err_label = err if len(err) <= 10 else "Timeout"
            cur_s = Text(err_label, style="bold red")
            code = snap.get("status_code")
            suffix = f" {code}" if code is not None else ""
            status_s = Text(f"● DOWN{suffix}", style="bold red")

        avg_s = f"{avg_v:.1f} ms" if avg_v is not None else "-"
        p95_s = f"{p95_v:.1f} ms" if p95_v is not None else "-"
        lc = "green" if lp == 0 else ("yellow" if lp < 5 else "red")
        mc = "bold green" if mos >= 4.2 else ("green" if mos >= 3.8 else ("yellow" if mos >= 3.1 else "bold red"))
        trend = render_sparkline(hist, width=14, good_ms=good_ms, warning_ms=warning_ms)
        table.add_row(host_txt, kind_txt, cur_s, avg_s, p95_s, f"[{lc}]{lp:.1f}%[/{lc}]", f"[{mc}]{mos:.2f}[/{mc}]", trend, status_s)

    return Panel(table, title="[bold cyan]Multi-Target Monitor[/bold cyan]", border_style="bright_black")


def _build_trace_panel(trace_state: TraceState) -> Panel:
    title = Text("Route Trace", style="bold cyan")
    if trace_state.target:
        title.append(f" — {trace_state.target}", style="white")
    if trace_state.status == "running":
        body = Text(f"Tracing route to {trace_state.target}...", style="yellow")
    elif trace_state.status == "error":
        body = Text(trace_state.error or "Traceroute failed", style="bold red")
    elif not trace_state.hops:
        body = Text("No hops returned", style="dim")
    else:
        table = Table(show_header=True, header_style="bold cyan", box=None, expand=True, padding=(0, 1))
        table.add_column("Hop", justify="right", width=4, no_wrap=True)
        table.add_column("IP", no_wrap=True)
        table.add_column("Host", overflow="ellipsis", no_wrap=True)
        table.add_column("RTT", justify="right", no_wrap=True)
        for hop in trace_state.hops[:6]:
            hop_no = str(hop.get("hop", "-"))
            ip = str(hop.get("ip") or "*")
            hostname = str(hop.get("hostname") or hop.get("host") or "-")
            rtt_val = hop.get("rtt")
            if rtt_val is None:
                rtt_val = hop.get("ms") if hop.get("ms") is not None else hop.get("latency")
            if isinstance(rtt_val, (int, float)):
                rtt_str = f"{rtt_val:.1f} ms"
            elif rtt_val:
                rtt_str = str(rtt_val)
            else:
                rtt_str = "*"
            table.add_row(hop_no, Text(ip), Text(hostname, style="dim"), rtt_str)
        body = table
    return Panel(body, title=title, border_style="bright_black")


def _build_alerts_panel(events: list) -> Panel:
    if not events:
        body = Text("No alerts — all targets within thresholds", style="dim green")
    else:
        body = Text()
        for idx, ev in enumerate(events):
            if idx:
                body.append("\n")
            col = "bold green" if ev.severity == "info" else ("bold red" if ev.severity == "critical" else "yellow")
            body.append(ev.format_line(), style=col)
    return Panel(body, title="[bold cyan]Recent Alerts[/bold cyan]", border_style="bright_black")


def _build_footer(state: dict, now: float) -> Text:
    line = Text()
    if state.get("replay_mode"):
        line.append("↑↓/jk Target  ·  p Pause  ·  r Restart  ·  q Quit", style="dim")
    else:
        line.append("↑↓/jk/Tab Target  ·  p Pause  ·  r Reset  ·  t Trace  ·  e Export  ·  q Quit", style="dim")
    notice = state.get("notice")
    if notice and float(state.get("notice_until", 0.0)) > now:
        line.append("   |   ", style="bright_black")
        line.append(str(notice), style="bold yellow")
    return line


def print_session_summary(summary: dict, export_path: str | None = None, console: Console | None = None) -> None:
    out = console or Console()
    dur = summary["duration_s"]
    pk_rx, pk_tx = format_speed(summary["peak_rx_bps"]), format_speed(summary["peak_tx_bps"])
    table = Table(title=f"Session Summary ({dur:.1f}s | Peak DL {pk_rx} | Peak UL {pk_tx})", header_style="bold cyan", border_style="bright_black")
    for col in ("Host", "Sent", "Lost", "Loss %", "Avg", "P95", "MOS"):
        table.add_column(col, no_wrap=True)
    for item in summary["hosts"]:
        avg_v, p95_v, lp, mos, grade = item["avg_ms"], item["p95_ms"], item["loss_pct"], item["mos"], item["grade"]
        table.add_row(str(item["host"]), str(item["sent"]), str(item["lost"]), f"{lp:.1f}%", f"{avg_v} ms" if avg_v is not None else "-", f"{p95_v} ms" if p95_v is not None else "-", f"{mos:.2f} ({grade})")
    out.print()
    out.print(table)
    if export_path:
        out.print(f"[green]Session telemetry exported to: {escape(export_path)}[/green]")


def _advance_replay(state: dict) -> dict[str, dict]:
    ticks = state.get("replay_ticks") or []
    replay_states: dict[str, HostState] = state.setdefault("replay_states", {})
    idx = int(state.get("replay_idx", 0))
    if idx < len(ticks):
        for rec in ticks[idx]:
            hs = replay_states.get(rec.host)
            if hs is None:
                hs = HostState(rec.host, maxlen=120, kind=rec.kind)
                replay_states[rec.host] = hs
            hs.record_result(
                ProbeResult(
                    target=rec.host,
                    kind=rec.kind,
                    ok=rec.ok,
                    latency_ms=rec.latency_ms,
                    status_code=rec.status_code,
                    detail=rec.detail,
                    error=rec.error,
                ),
                ts=rec.ts,
            )
        state["replay_idx"] = idx + 1
    if state.get("replay_idx", 0) >= len(ticks):
        state["replay_done"] = True
        state["paused"] = True
    return {h: st.snapshot() for h, st in replay_states.items()}


def build_dashboard(host: str = "1.1.1.1", interval: float = 1.0, state: dict | None = None) -> Layout:
    now = time.monotonic()
    if state is None:
        rx0, tx0 = _read_physical_bytes()
        state = {"base_rx": rx0, "base_tx": tx0, "prev_rx": rx0, "prev_tx": tx0, "prev_ts": now, "peak_dl": 0.0, "peak_ul": 0.0}

    skip_sample = bool(state.pop("_skip_sample", False))
    paused = bool(state.get("paused", False))
    replay_mode = bool(state.get("replay_mode", False))

    cur_rx, cur_tx = _read_physical_bytes()
    prev_ts = state.get("prev_ts", now)
    dt = max(0.05, now - prev_ts)
    if replay_mode or paused or skip_sample:
        dl = float(state.get("last_dl", 0.0))
        ul = float(state.get("last_ul", 0.0))
    else:
        dl = max(0.0, (cur_rx - state.get("prev_rx", cur_rx)) / dt) if now > prev_ts else 0.0
        ul = max(0.0, (cur_tx - state.get("prev_tx", cur_tx)) / dt) if now > prev_ts else 0.0
        state["prev_rx"], state["prev_tx"], state["prev_ts"] = cur_rx, cur_tx, now
        state["peak_dl"], state["peak_ul"] = max(state["peak_dl"], dl), max(state["peak_ul"], ul)
        state["last_dl"], state["last_ul"] = dl, ul

    cfg = state.get("config")
    good_ms = cfg.good_ms if cfg is not None else float(state.get("good_ms", 25.0))
    warning_ms = cfg.warning_ms if cfg is not None else float(state.get("warning_ms", 60.0))
    sampler, alerts, exporter = state.get("sampler"), state.get("alerts"), state.get("exporter")
    stream_writer = state.get("stream_writer")
    gateway = state.get("gateway")

    snapshots: dict[str, dict] | None = None
    new_events: list = []

    if replay_mode:
        if (not paused and not skip_sample) or not state.get("last_snapshots"):
            snapshots = _advance_replay(state)
            state["last_snapshots"] = snapshots
        else:
            snapshots = state["last_snapshots"]
        primary_host = host if host in snapshots else (next(iter(snapshots)) if snapshots else host)
        primary_snap = snapshots.get(primary_host, {"history": [], "last": None, "kind": "icmp"})
        history = primary_snap["history"]
        ping_val = "Timeout" if primary_snap.get("last") is None else primary_snap["last"]
        if alerts is not None and not paused and not skip_sample:
            for h, snap in snapshots.items():
                new_events.extend(alerts.evaluate(h, snap))
        state["last_alerts"] = new_events
        if exporter is not None and not paused and not skip_sample and snapshots:
            exporter.record(snapshots, rx_speed=0.0, tx_speed=0.0)
    elif sampler is not None:
        if (not paused and not skip_sample) or not state.get("last_snapshots"):
            snapshots = sampler.sample_once()
            state["last_snapshots"] = snapshots
            state["seq"] = int(state.get("seq", 0)) + 1
            if alerts is not None:
                for h, snap in snapshots.items():
                    new_events.extend(alerts.evaluate(h, snap))
            state["last_alerts"] = new_events
            if exporter is not None:
                exporter.record(snapshots, rx_speed=dl, tx_speed=ul)
            if stream_writer is not None:
                stream_writer.write_snapshots(snapshots, seq=state["seq"])
        else:
            snapshots = state["last_snapshots"]
            state["last_alerts"] = []
        primary_host = host if host in snapshots else next(iter(snapshots))
        primary_snap = snapshots[primary_host]
        history = primary_snap["history"]
        ping_val = "Timeout" if primary_snap["last"] is None else primary_snap["last"]
    else:
        primary_host, primary_snap = host, {"kind": "icmp", "detail": "", "status_code": None, "error": None}
        if not paused and not skip_sample:
            ping_val = get_ping(host)
            update_ping(ping_val)
            state["last_ping_val"] = ping_val
        else:
            ping_val = state.get("last_ping_val", "Timeout")
        history = ping_history

    stats = get_ping_stats(history, good_ms=good_ms, warning_ms=warning_ms)
    wifi = get_wifi_info() or _active_link_fallback()
    is_online = ping_val != "Timeout"
    sent, lost, loss, jitter = stats["sent"], stats["lost"], stats["loss_pct"], stats["jitter"]
    peak_dl, peak_ul = format_speed(state["peak_dl"]), format_speed(state["peak_ul"])
    sess_rx, sess_tx = format_bytes(max(0, cur_rx - state["base_rx"])), format_bytes(max(0, cur_tx - state["base_tx"]))

    header_text = Text()
    header_text.append("NetWatch", style="bold white")
    header_text.append(f" v{__version__}   ", style="dim")
    if snapshots and len(snapshots) > 1:
        header_text.append("Targets: ", style="dim")
        header_text.append(f"{primary_host} (+{len(snapshots) - 1})", style="bold cyan")
    else:
        header_text.append("Target: ", style="dim")
        header_text.append(primary_host, style="bold cyan")
    if gateway:
        header_text.append("   GW: ", style="dim")
        header_text.append(str(gateway), style="yellow")
    header_text.append("   Interval: ", style="dim")
    header_text.append(f"{interval:.1f}s", style="white")
    header_text.append("   Samples: ", style="dim")
    header_text.append(str(sent), style="white")
    if replay_mode:
        total_ticks = len(state.get("replay_ticks") or [])
        cur_tick = int(state.get("replay_idx", 0))
        header_text.append(f"   REPLAY {cur_tick}/{total_ticks}", style="bold magenta")
    header_text.append("   ")
    if paused:
        header_text.append("● PAUSED", style="bold yellow")
    elif is_online:
        header_text.append("● ONLINE", style="bold green")
    else:
        header_text.append("● TIMEOUT", style="bold red")

    net_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    net_table.add_column("Key", style="dim", width=14, no_wrap=True)
    net_table.add_column("Val", style="bold")
    probe_kind = _infer_kind(primary_host, primary_snap).upper()
    if is_online:
        ping_c = _ms_color(float(ping_val), good_ms, warning_ms)
        detail = primary_snap.get("detail") or ""
        extra_lbl = f" [dim]({escape(detail)})[/dim]" if detail else ""
        ping_str = f"[{ping_c}]{ping_val} ms[/{ping_c}]{extra_lbl}"
    else:
        err_msg = primary_snap.get("error") or "Timeout"
        ping_str = f"[bold red]{escape(str(err_msg))}[/bold red]"
    loss_color = "green" if loss == 0 else ("yellow" if loss < 5 else "red")
    net_table.add_row(f"Probe ({probe_kind})", ping_str)
    net_table.add_row("Jitter", f"[cyan]{jitter} ms[/cyan]")
    net_table.add_row("Packet Loss", f"[{loss_color}]{loss}% ({lost}/{sent})[/{loss_color}]")
    net_table.add_row("Download", f"[bold green]{format_speed(dl)}[/bold green] [dim](peak {peak_dl})[/dim]")
    net_table.add_row("Upload", f"[bold blue]{format_speed(ul)}[/bold blue] [dim](peak {peak_ul})[/dim]")
    net_table.add_row("Session RX/TX", f"[dim]{sess_rx} / {sess_tx}[/dim]")

    link_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    link_table.add_column("Key", style="dim", width=12, no_wrap=True)
    link_table.add_column("Val", style="bold")
    if wifi:
        iface = wifi.get("interface", "-")
        ssid = escape(wifi.get("ssid", "-"))
        sig = wifi.get("signal", "-")
        rx_rate = escape(wifi.get("rx_rate", "-"))
        tx_rate = escape(wifi.get("tx_rate", "-"))
        link_table.add_row("Interface", f"[bold cyan]{escape(iface)}[/bold cyan] [dim]({_get_ipv4(iface)})[/dim]")
        link_table.add_row("Network", f"[bold white]{ssid}[/bold white]")
        link_table.add_row("Signal", _signal_bar(sig) if "dBm" in sig else escape(sig))
        link_table.add_row("RX Rate", f"[green]{rx_rate}[/green]")
        link_table.add_row("TX Rate", f"[blue]{tx_rate}[/blue]")
    else:
        link_table.add_row("Status", "[red]No active interface[/red]")

    trace_state: TraceState | None = state.get("trace_state")
    trace_runner: TraceRunner | None = state.get("trace_runner")
    if trace_runner is not None:
        trace_state = trace_runner.state()

    show_targets = bool(snapshots and (len(snapshots) > 1 or any(_infer_kind(h, s) != "icmp" for h, s in snapshots.items())))
    targets_size = min(10, len(snapshots) + 4) if show_targets else 0
    show_trace = bool(trace_state is not None and trace_state.status != "idle")
    trace_size = (min(9, max(4, len(trace_state.hops) + 3)) if (trace_state and trace_state.status == "done") else 4) if show_trace else 0
    show_alerts = alerts is not None
    show_footer = bool(state.get("show_footer", False))
    extra = targets_size + trace_size + (6 if show_alerts else 0) + (1 if show_footer else 0)

    term_cols, term_rows = shutil.get_terminal_size((110, 32))
    graph_width = max(30, min(84, int(term_cols * 0.58) - 14))
    graph_height = max(4, min(10, term_rows - 18 - extra))
    graph_render = render_graph(history, width=graph_width, height=graph_height, interval=interval, good_ms=good_ms, warning_ms=warning_ms)

    sections = [Layout(Panel(header_text, border_style="bright_black"), name="header", size=3)]
    if show_targets and snapshots is not None:
        sections.append(Layout(_build_targets_panel(snapshots, primary_host, good_ms, warning_ms, gateway=gateway), name="targets", size=targets_size))
    sections.extend([Layout(name="middle", size=8), Layout(name="bottom", ratio=1)])
    if show_trace and trace_state is not None:
        sections.append(Layout(_build_trace_panel(trace_state), name="trace", size=trace_size))
    if show_alerts:
        sections.append(Layout(_build_alerts_panel(alerts.recent(4)), name="alerts", size=6))
    if show_footer:
        sections.append(Layout(_build_footer(state, now), name="footer", size=1))

    layout = Layout(name="root")
    layout.split_column(*sections)
    layout["middle"].split_row(
        Layout(Panel(net_table, title="[bold cyan]Latency & Throughput[/bold cyan]", border_style="bright_black"), name="net"),
        Layout(Panel(link_table, title="[bold cyan]Interface & Wireless[/bold cyan]", border_style="bright_black"), name="link"),
    )
    layout["bottom"].split_row(
        Layout(Panel(graph_render, title="[bold cyan]Latency Time-Series & Spike Monitor[/bold cyan]", border_style="bright_black"), name="graph", ratio=3),
        Layout(_build_analysis_panel(stats, good_ms=good_ms, warning_ms=warning_ms), name="analysis", ratio=2),
    )
    return layout


def run(
    host: str = "1.1.1.1",
    interval: float = 1.0,
    hosts: list[str] | None = None,
    config: NetWatchConfig | None = None,
    export_path: str | None = None,
    bell: bool | None = None,
    with_gateway: bool = False,
    stream_path: str | None = None,
    replay_path: str | None = None,
) -> None:
    step = max(0.2, float(interval))
    cfg = config or NetWatchConfig()
    eff_timeout = max(0.1, float(getattr(cfg, "timeout", 2.0)))
    use_bell = cfg.bell if bell is None else bool(bell)

    gateway_ip: str | None = None
    if with_gateway and replay_path is None:
        gateway_ip, _ = get_default_gateway()

    raw_hosts = list(dict.fromkeys([str(h).strip() for h in (hosts or [host]) if str(h).strip()])) or [host]
    if gateway_ip and gateway_ip not in raw_hosts:
        raw_hosts.append(gateway_ip)

    alerts = AlertDebouncer(alert_rtt_ms=cfg.alert_rtt_ms, max_loss_pct=cfg.max_loss_pct, min_mos=cfg.min_mos, bell=use_bell, debounce_samples=int(getattr(cfg, "debounce_samples", 2)), recovery_samples=int(getattr(cfg, "recovery_samples", 2)), hysteresis_pct=float(getattr(cfg, "hysteresis_pct", 10.0)))
    exporter = SessionExporter(export_path=export_path)
    rx0, tx0 = _read_physical_bytes()

    if replay_path is not None:
        records = load_replay(replay_path)
        if not records:
            raise ValueError(f"Replay file contains no valid records: {replay_path}")
        ticks = group_replay_ticks(records)
        target_hosts = list(dict.fromkeys(r.host for r in records))
        sampler = None
        stream_writer = None
        trace_runner = None
        state = {
            "base_rx": rx0, "base_tx": tx0, "prev_rx": rx0, "prev_tx": tx0, "prev_ts": time.monotonic(),
            "peak_dl": 0.0, "peak_ul": 0.0, "config": cfg, "sampler": None, "alerts": alerts,
            "exporter": exporter, "last_alerts": [], "replay_mode": True, "replay_ticks": ticks,
            "replay_idx": 0, "replay_states": {}, "replay_done": False, "paused": False,
            "show_footer": True, "gateway": None, "trace_runner": None, "stream_writer": None,
        }
    else:
        sampler = MultiHostSampler(raw_hosts, ping_fn=get_ping, timeout=eff_timeout)
        target_hosts = list(sampler.hosts)
        stream_writer = StreamWriter(path=stream_path) if stream_path else None
        trace_runner = TraceRunner()
        state = {
            "base_rx": rx0, "base_tx": tx0, "prev_rx": rx0, "prev_tx": tx0, "prev_ts": time.monotonic(),
            "peak_dl": 0.0, "peak_ul": 0.0, "config": cfg, "sampler": sampler, "alerts": alerts,
            "exporter": exporter, "last_alerts": [], "replay_mode": False, "paused": False,
            "show_footer": True, "gateway": gateway_ip, "trace_runner": trace_runner,
            "stream_writer": stream_writer, "seq": 0,
        }

    selected_idx = 0
    primary_host = target_hosts[selected_idx]

    def _set_notice(msg: str, duration: float = 3.5) -> None:
        state["notice"] = msg
        state["notice_until"] = time.monotonic() + duration

    try:
        with KeyReader() as keys, Live(build_dashboard(primary_host, step, state), auto_refresh=False, screen=True) as live:
            live.refresh()
            while True:
                t0 = time.monotonic()
                deadline = t0 + step
                should_quit = False
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    key = keys.read_key(timeout=min(0.05, remaining))
                    if key is None:
                        continue
                    if key == "quit":
                        should_quit = True
                        break
                    if key in ("up", "shift_tab"):
                        selected_idx = (selected_idx - 1) % len(target_hosts)
                        primary_host = target_hosts[selected_idx]
                        state["_skip_sample"] = True
                        live.update(build_dashboard(primary_host, step, state), refresh=True)
                    elif key in ("down", "tab"):
                        selected_idx = (selected_idx + 1) % len(target_hosts)
                        primary_host = target_hosts[selected_idx]
                        state["_skip_sample"] = True
                        live.update(build_dashboard(primary_host, step, state), refresh=True)
                    elif key == "pause":
                        state["paused"] = not state.get("paused", False)
                        _set_notice("Paused" if state["paused"] else "Resumed", 2.0)
                        state["_skip_sample"] = True
                        live.update(build_dashboard(primary_host, step, state), refresh=True)
                    elif key == "reset":
                        if state.get("replay_mode"):
                            state["replay_idx"] = 0
                            state["replay_states"] = {}
                            state["replay_done"] = False
                            state["paused"] = False
                            state.pop("last_snapshots", None)
                            _set_notice("Replay restarted", 2.0)
                        elif sampler is not None:
                            sampler.reset()
                            if hasattr(alerts, "reset"):
                                alerts.reset()
                            r_rx, r_tx = _read_physical_bytes()
                            state["base_rx"], state["base_tx"] = r_rx, r_tx
                            state["peak_dl"], state["peak_ul"] = 0.0, 0.0
                            state.pop("last_snapshots", None)
                            _set_notice("Stats reset", 2.0)
                        state["_skip_sample"] = True
                        live.update(build_dashboard(primary_host, step, state), refresh=True)
                    elif key == "trace" and trace_runner is not None:
                        cur_tr = trace_runner.state()
                        if cur_tr.status == "done" and cur_tr.target == parse_target(primary_host).host:
                            trace_runner.clear()
                            _set_notice("Trace closed", 1.5)
                        else:
                            trace_runner.start(primary_host)
                            _set_notice(f"Tracing {primary_host}...", 2.5)
                        state["_skip_sample"] = True
                        live.update(build_dashboard(primary_host, step, state), refresh=True)
                    elif key == "export":
                        if exporter.rows:
                            stamp = time.strftime("%Y%m%d-%H%M%S")
                            out_p = export_path or f"netwatch-{stamp}.json"
                            try:
                                saved = exporter.save(out_p)
                                _set_notice(f"Exported: {saved}", 4.0)
                            except Exception as exc:
                                _set_notice(f"Export failed: {exc}", 4.0)
                        else:
                            _set_notice("Nothing to export yet", 2.0)
                        state["_skip_sample"] = True
                        live.update(build_dashboard(primary_host, step, state), refresh=True)

                if should_quit:
                    break
                live.update(build_dashboard(primary_host, step, state), refresh=True)
                if alerts.should_bell(state.get("last_alerts", [])):
                    sys.stdout.write("\a")
                    sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        if sampler is not None:
            sampler.close()
        if stream_writer is not None:
            stream_writer.close()

    saved_path = None
    if export_path is not None and exporter.rows:
        try:
            saved_path = str(exporter.save(export_path))
        except Exception as exc:
            Console().print(f"[red]Export failed: {exc}[/red]")
    if exporter.rows:
        print_session_summary(exporter.summary(), export_path=saved_path)
