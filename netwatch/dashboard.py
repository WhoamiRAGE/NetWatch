import shutil
import socket
import sys
import time
import psutil
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from netwatch import __version__
from netwatch.alerts import AlertManager
from netwatch.config import NetWatchConfig
from netwatch.exporter import SessionExporter
from netwatch.graph import get_ping_stats, ping_history, render_graph, render_sparkline, update_ping
from netwatch.ping import get_ping
from netwatch.sampler import MultiHostSampler
from netwatch.wifi import get_wifi_info

_VIRTUAL_PREFIXES = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap")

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
        return signal_str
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

def _build_targets_panel(snapshots: dict[str, dict], primary_host: str, good_ms: float, warning_ms: float) -> Panel:
    table = Table(show_header=True, header_style="bold cyan", box=None, expand=True, padding=(0, 1))
    for name, just in (("Host", "left"), ("Cur", "right"), ("Avg", "right"), ("P95", "right"), ("Loss", "right"), ("MOS", "right"), ("Trend", "center"), ("Status", "right")):
        table.add_column(name, justify=just, no_wrap=True)
    for h, snap in snapshots.items():
        hist = snap.get("history", [])
        st = get_ping_stats(hist, good_ms=good_ms, warning_ms=warning_ms)
        last = snap.get("last")
        avg_v, p95_v, lp, mos = st["avg"], st["p95"], st["loss_pct"], st["mos"]
        h_lbl = f"[bold cyan]▸ {h}[/bold cyan]" if h == primary_host else f"  {h}"
        cc = _ms_color(last, good_ms, warning_ms)
        cur_s = f"[{cc}]{last:.1f} ms[/{cc}]" if last is not None else "[bold red]Timeout[/bold red]"
        avg_s = f"{avg_v:.1f} ms" if avg_v is not None else "-"
        p95_s = f"{p95_v:.1f} ms" if p95_v is not None else "-"
        lc = "green" if lp == 0 else ("yellow" if lp < 5 else "red")
        mc = "bold green" if mos >= 4.2 else ("green" if mos >= 3.8 else ("yellow" if mos >= 3.1 else "bold red"))
        status_s = "[bold green]● UP[/bold green]" if last is not None else "[bold red]● DOWN[/bold red]"
        trend = render_sparkline(hist, width=14, good_ms=good_ms, warning_ms=warning_ms)
        table.add_row(h_lbl, cur_s, avg_s, p95_s, f"[{lc}]{lp:.1f}%[/{lc}]", f"[{mc}]{mos:.2f}[/{mc}]", trend, status_s)
    return Panel(table, title="[bold cyan]Multi-Target Monitor[/bold cyan]", border_style="bright_black")

def _build_alerts_panel(events: list) -> Panel:
    if not events:
        body = Text("No alerts — all targets within thresholds", style="dim green")
    else:
        body = Text()
        for idx, ev in enumerate(events):
            if idx:
                body.append(chr(10))
            col = "bold red" if ev.severity == "critical" else "yellow"
            body.append(ev.format_line(), style=col)
    return Panel(body, title="[bold cyan]Recent Alerts[/bold cyan]", border_style="bright_black")

def print_session_summary(summary: dict, export_path: str | None = None, console: Console | None = None) -> None:
    out = console or Console()
    dur = summary["duration_s"]
    pk_rx, pk_tx = format_speed(summary["peak_rx_bps"]), format_speed(summary["peak_tx_bps"])
    table = Table(title=f"Session Summary ({dur:.1f}s | Peak DL {pk_rx} | Peak UL {pk_tx})", header_style="bold cyan", border_style="bright_black")
    for col in ("Host", "Sent", "Lost", "Loss %", "Avg", "P95", "MOS"):
        table.add_column(col, no_wrap=True)
    for item in summary["hosts"]:
        avg_v, p95_v, lp, mos, grade = item["avg_ms"], item["p95_ms"], item["loss_pct"], item["mos"], item["grade"]
        table.add_row(item["host"], str(item["sent"]), str(item["lost"]), f"{lp:.1f}%", f"{avg_v} ms" if avg_v is not None else "-", f"{p95_v} ms" if p95_v is not None else "-", f"{mos:.2f} ({grade})")
    out.print()
    out.print(table)
    if export_path:
        out.print(f"[green]Session telemetry exported to: {export_path}[/green]")

def build_dashboard(host: str = "1.1.1.1", interval: float = 1.0, state: dict | None = None) -> Layout:
    now = time.monotonic()
    if state is None:
        rx0, tx0 = _read_physical_bytes()
        state = {"base_rx": rx0, "base_tx": tx0, "prev_rx": rx0, "prev_tx": tx0, "prev_ts": now, "peak_dl": 0.0, "peak_ul": 0.0}
    cur_rx, cur_tx = _read_physical_bytes()
    prev_ts = state.get("prev_ts", now)
    dt = max(0.05, now - prev_ts)
    dl = max(0.0, (cur_rx - state.get("prev_rx", cur_rx)) / dt) if now > prev_ts else 0.0
    ul = max(0.0, (cur_tx - state.get("prev_tx", cur_tx)) / dt) if now > prev_ts else 0.0
    state["prev_rx"], state["prev_tx"], state["prev_ts"] = cur_rx, cur_tx, now
    state["peak_dl"], state["peak_ul"] = max(state["peak_dl"], dl), max(state["peak_ul"], ul)
    cfg = state.get("config")
    good_ms = cfg.good_ms if cfg is not None else float(state.get("good_ms", 25.0))
    warning_ms = cfg.warning_ms if cfg is not None else float(state.get("warning_ms", 60.0))
    sampler, alerts, exporter = state.get("sampler"), state.get("alerts"), state.get("exporter")
    if sampler is not None:
        snapshots = sampler.sample_once()
        primary_host = host if host in snapshots else next(iter(snapshots))
        primary_snap = snapshots[primary_host]
        history = primary_snap["history"]
        ping_val = "Timeout" if primary_snap["last"] is None else primary_snap["last"]
        new_events = []
        if alerts is not None:
            for h, snap in snapshots.items():
                new_events.extend(alerts.evaluate(h, snap))
        state["last_alerts"] = new_events
        if exporter is not None:
            exporter.record(snapshots, rx_speed=dl, tx_speed=ul)
    else:
        primary_host, snapshots = host, None
        ping_val = get_ping(host)
        update_ping(ping_val)
        history = ping_history
    stats = get_ping_stats(history, good_ms=good_ms, warning_ms=warning_ms)
    wifi = get_wifi_info() or _active_link_fallback()
    is_online = ping_val != "Timeout"
    sent, lost, loss, jitter = stats["sent"], stats["lost"], stats["loss_pct"], stats["jitter"]
    peak_dl, peak_ul = format_speed(state["peak_dl"]), format_speed(state["peak_ul"])
    sess_rx, sess_tx = format_bytes(max(0, cur_rx - state["base_rx"])), format_bytes(max(0, cur_tx - state["base_tx"]))
    status_badge = "[bold green]● ONLINE[/bold green]" if is_online else "[bold red]● TIMEOUT[/bold red]"
    t_lbl = f"Targets:[/dim] [bold cyan]{primary_host} (+{len(snapshots) - 1})[/bold cyan]" if snapshots and len(snapshots) > 1 else f"Target:[/dim] [bold cyan]{primary_host}[/bold cyan]"
    header_text = Text.from_markup(f"[bold white]NetWatch[/bold white] [dim]v{__version__}[/dim]   [dim]{t_lbl}   [dim]Interval:[/dim] [white]{interval:.1f}s[/white]   [dim]Samples:[/dim] [white]{sent}[/white]   {status_badge}")
    net_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    net_table.add_column("Key", style="dim", width=14, no_wrap=True); net_table.add_column("Val", style="bold")
    ping_c = _ms_color(None if not is_online else float(ping_val), good_ms, warning_ms); ping_str = f"[{ping_c}]{ping_val} ms[/{ping_c}]" if is_online else "[bold red]Timeout[/bold red]"
    loss_color = "green" if loss == 0 else ("yellow" if loss < 5 else "red")
    net_table.add_row("Ping", ping_str); net_table.add_row("Jitter", f"[cyan]{jitter} ms[/cyan]")
    net_table.add_row("Packet Loss", f"[{loss_color}]{loss}% ({lost}/{sent})[/{loss_color}]")
    net_table.add_row("Download", f"[bold green]{format_speed(dl)}[/bold green] [dim](peak {peak_dl})[/dim]")
    net_table.add_row("Upload", f"[bold blue]{format_speed(ul)}[/bold blue] [dim](peak {peak_ul})[/dim]")
    net_table.add_row("Session RX/TX", f"[dim]{sess_rx} / {sess_tx}[/dim]")
    link_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    link_table.add_column("Key", style="dim", width=12, no_wrap=True); link_table.add_column("Val", style="bold")
    if wifi:
        iface, ssid, sig = wifi.get("interface", "-"), wifi.get("ssid", "-"), wifi.get("signal", "-")
        link_table.add_row("Interface", f"[bold cyan]{iface}[/bold cyan] [dim]({_get_ipv4(iface)})[/dim]")
        link_table.add_row("Network", f"[bold white]{ssid}[/bold white]")
        link_table.add_row("Signal", _signal_bar(sig) if "dBm" in sig else sig)
        link_table.add_row("RX Rate", f"[green]{wifi.get('rx_rate', '-')}[/green]")
        link_table.add_row("TX Rate", f"[blue]{wifi.get('tx_rate', '-')}[/blue]")
    else:
        link_table.add_row("Status", "[red]No active interface[/red]")
    show_targets = bool(snapshots and len(snapshots) > 1)
    targets_size = min(10, len(snapshots) + 4) if show_targets else 0
    show_alerts = alerts is not None
    extra = targets_size + (6 if show_alerts else 0)
    term_cols, term_rows = shutil.get_terminal_size((110, 30))
    graph_width = max(30, min(84, int(term_cols * 0.58) - 14))
    graph_height = max(4, min(10, term_rows - 18 - extra))
    graph_render = render_graph(history, width=graph_width, height=graph_height, interval=interval, good_ms=good_ms, warning_ms=warning_ms)
    sections = [Layout(Panel(header_text, border_style="bright_black"), name="header", size=3)]
    if show_targets:
        sections.append(Layout(_build_targets_panel(snapshots, primary_host, good_ms, warning_ms), name="targets", size=targets_size))
    sections.extend([Layout(name="middle", size=8), Layout(name="bottom", ratio=1)])
    if show_alerts:
        sections.append(Layout(_build_alerts_panel(alerts.recent(4)), name="alerts", size=6))
    layout = Layout(name="root")
    layout.split_column(*sections)
    layout["middle"].split_row(Layout(Panel(net_table, title="[bold cyan]Latency & Throughput[/bold cyan]", border_style="bright_black"), name="net"), Layout(Panel(link_table, title="[bold cyan]Interface & Wireless[/bold cyan]", border_style="bright_black"), name="link"))
    layout["bottom"].split_row(Layout(Panel(graph_render, title="[bold cyan]Latency Time-Series & Spike Monitor[/bold cyan]", border_style="bright_black"), name="graph", ratio=3), Layout(_build_analysis_panel(stats, good_ms=good_ms, warning_ms=warning_ms), name="analysis", ratio=2))
    return layout

def run(host: str = "1.1.1.1", interval: float = 1.0, hosts: list[str] | None = None, config: NetWatchConfig | None = None, export_path: str | None = None, bell: bool | None = None) -> None:
    step = max(0.2, float(interval))
    cfg = config or NetWatchConfig()
    target_hosts = list(dict.fromkeys([str(h).strip() for h in (hosts or [host]) if str(h).strip()])) or [host]
    primary_host = target_hosts[0]
    use_bell = cfg.bell if bell is None else bool(bell)
    sampler = MultiHostSampler(target_hosts, ping_fn=get_ping)
    alerts = AlertManager(alert_rtt_ms=cfg.alert_rtt_ms, max_loss_pct=cfg.max_loss_pct, min_mos=cfg.min_mos, bell=use_bell, cooldown_s=max(5.0, step * 3))
    exporter = SessionExporter(export_path=export_path)
    rx0, tx0 = _read_physical_bytes()
    state = {"base_rx": rx0, "base_tx": tx0, "prev_rx": rx0, "prev_tx": tx0, "prev_ts": time.monotonic(), "peak_dl": 0.0, "peak_ul": 0.0, "config": cfg, "sampler": sampler, "alerts": alerts, "exporter": exporter, "last_alerts": []}
    try:
        with Live(build_dashboard(primary_host, step, state), auto_refresh=False, screen=True) as live:
            live.refresh()
            while True:
                t0 = time.monotonic()
                live.update(build_dashboard(primary_host, step, state), refresh=True)
                if alerts.should_bell(state.get("last_alerts", [])):
                    sys.stdout.write("\a"); sys.stdout.flush()
                elapsed = time.monotonic() - t0
                if elapsed < step:
                    time.sleep(step - elapsed)
    except KeyboardInterrupt:
        pass
    finally:
        sampler.close()
    saved_path = None
    if export_path is not None and exporter.rows:
        try:
            saved_path = str(exporter.save(export_path))
        except Exception as exc:
            Console().print(f"[red]Export failed: {exc}[/red]")
    if exporter.rows:
        print_session_summary(exporter.summary(), export_path=saved_path)
