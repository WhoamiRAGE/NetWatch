import shutil
import socket
import time
import psutil

from rich.console import Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from netwatch import __version__
from netwatch.graph import get_ping_stats, ping_history, render_graph, update_ping
from netwatch.ping import get_ping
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
    rx = 0
    tx = 0
    for iface, counters in psutil.net_io_counters(pernic=True).items():
        if iface == "lo" or iface.startswith(_VIRTUAL_PREFIXES):
            continue
        rx += counters.bytes_recv
        tx += counters.bytes_sent
    return rx, tx


def _get_ipv4(iface: str) -> str:
    addrs = psutil.net_if_addrs().get(iface, [])
    for addr in addrs:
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
    stats = psutil.net_if_stats()
    for iface, info in stats.items():
        if iface != "lo" and not iface.startswith(_VIRTUAL_PREFIXES) and info.isup:
            speed = f"{info.speed} Mbps" if info.speed > 0 else "Active"
            return {"interface": iface, "ssid": "Wired / Ethernet", "signal": "N/A", "rx_rate": speed, "tx_rate": speed}
    return {}


def _dist_bar(count: int, total: int, color: str, bar_len: int = 12) -> Text:
    pct = (count / total * 100.0) if total > 0 else 0.0
    filled = int(round((pct / 100.0) * bar_len)) if count > 0 else 0
    filled = min(bar_len, max(1 if count > 0 else 0, filled))
    t = Text()
    t.append("█" * filled, style=color)
    t.append("░" * (bar_len - filled), style="bright_black")
    t.append(f" {pct:4.0f}% ({count})", style="dim")
    return t


def _build_analysis_panel(stats: dict) -> Panel:
    mos = stats["mos"]
    grade = stats["grade"]
    mos_color = "bold green" if mos >= 4.2 else ("green" if mos >= 3.8 else ("yellow" if mos >= 3.1 else "bold red"))

    summary = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    summary.add_column("Metric", style="dim", width=15, no_wrap=True)
    summary.add_column("Value", style="bold")

    med_v = stats["median"]
    p95_v = stats["p95"]
    p99_v = stats["p99"]
    p50 = f"{med_v} ms" if med_v is not None else "-"
    p95 = f"{p95_v} ms" if p95_v is not None else "-"
    p99 = f"{p99_v} ms" if p99_v is not None else "-"
    jitter = stats["jitter"]
    std_dev = stats["std_dev"]
    stability = stats["stability"]

    summary.add_row("Quality / MOS", f"[{mos_color}]{mos:.2f} / 4.50  ({grade})[/{mos_color}]")
    summary.add_row("P50 / P95 / P99", f"[white]{p50}[/white] [dim]/[/dim] [yellow]{p95}[/yellow] [dim]/[/dim] [red]{p99}[/red]")
    summary.add_row("Jitter / StdDev", f"[cyan]{jitter} ms[/cyan] [dim]/[/dim] [white]{std_dev} ms[/white]")
    summary.add_row("Stability", f"[green]{stability}%[/green] [dim](within ±15 ms)[/dim]")

    dist = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    dist.add_column("Band", style="dim", width=11, no_wrap=True)
    dist.add_column("Bar")

    total = max(1, stats["sent"])
    b = stats["buckets"]
    dist.add_row("< 25 ms", _dist_bar(b["fast"], total, "bold green"))
    dist.add_row("25-60 ms", _dist_bar(b["normal"], total, "yellow"))
    dist.add_row("> 60 ms", _dist_bar(b["high"], total, "bold red"))
    dist.add_row("Timeout", _dist_bar(b["loss"], total, "red"))

    content = Group(summary, Text(""), dist)
    return Panel(content, title="[bold cyan]Statistical & Quality Analysis[/bold cyan]", border_style="bright_black")


def build_dashboard(host: str = "1.1.1.1", interval: float = 1.0, state: dict | None = None) -> Layout:
    now = time.monotonic()
    if state is None:
        rx0, tx0 = _read_physical_bytes()
        state = {
            "base_rx": rx0,
            "base_tx": tx0,
            "prev_rx": rx0,
            "prev_tx": tx0,
            "prev_ts": now,
            "peak_dl": 0.0,
            "peak_ul": 0.0,
        }

    cur_rx, cur_tx = _read_physical_bytes()
    prev_ts = state.get("prev_ts", now)
    dt = max(0.05, now - prev_ts)
    dl = max(0.0, (cur_rx - state.get("prev_rx", cur_rx)) / dt) if now > prev_ts else 0.0
    ul = max(0.0, (cur_tx - state.get("prev_tx", cur_tx)) / dt) if now > prev_ts else 0.0
    state["prev_rx"] = cur_rx
    state["prev_tx"] = cur_tx
    state["prev_ts"] = now
    state["peak_dl"] = max(state["peak_dl"], dl)
    state["peak_ul"] = max(state["peak_ul"], ul)

    ping_val = get_ping(host)
    update_ping(ping_val)
    stats = get_ping_stats(ping_history)
    wifi = get_wifi_info() or _active_link_fallback()

    is_online = ping_val != "Timeout"
    sent = stats["sent"]
    lost = stats["lost"]
    loss = stats["loss_pct"]
    jitter = stats["jitter"]
    peak_dl = format_speed(state["peak_dl"])
    peak_ul = format_speed(state["peak_ul"])
    sess_rx = format_bytes(max(0, cur_rx - state["base_rx"]))
    sess_tx = format_bytes(max(0, cur_tx - state["base_tx"]))

    status_badge = "[bold green]● ONLINE[/bold green]" if is_online else "[bold red]● TIMEOUT[/bold red]"
    header_text = Text.from_markup(
        f"[bold white]NetWatch[/bold white] [dim]v{__version__}[/dim]   "
        f"[dim]Target:[/dim] [bold cyan]{host}[/bold cyan]   "
        f"[dim]Interval:[/dim] [white]{interval:.1f}s[/white]   "
        f"[dim]Samples:[/dim] [white]{sent}[/white]   "
        f"{status_badge}"
    )

    net_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    net_table.add_column("Key", style="dim", width=14, no_wrap=True)
    net_table.add_column("Val", style="bold")

    ping_str = f"[bold green]{ping_val} ms[/bold green]" if is_online else "[bold red]Timeout[/bold red]"
    loss_color = "green" if loss == 0 else ("yellow" if loss < 5 else "red")

    net_table.add_row("Ping", ping_str)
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
        ssid = wifi.get("ssid", "-")
        sig = wifi.get("signal", "-")
        rx_rate = wifi.get("rx_rate", "-")
        tx_rate = wifi.get("tx_rate", "-")
        link_table.add_row("Interface", f"[bold cyan]{iface}[/bold cyan] [dim]({_get_ipv4(iface)})[/dim]")
        link_table.add_row("Network", f"[bold white]{ssid}[/bold white]")
        link_table.add_row("Signal", _signal_bar(sig) if "dBm" in sig else sig)
        link_table.add_row("RX Rate", f"[green]{rx_rate}[/green]")
        link_table.add_row("TX Rate", f"[blue]{tx_rate}[/blue]")
    else:
        link_table.add_row("Status", "[red]No active interface[/red]")

    term_cols, term_rows = shutil.get_terminal_size((110, 30))
    graph_width = max(30, min(84, int(term_cols * 0.58) - 14))
    graph_height = max(5, min(10, term_rows - 18))
    graph_render = render_graph(ping_history, width=graph_width, height=graph_height, interval=interval)

    layout = Layout(name="root")
    layout.split_column(
        Layout(Panel(header_text, border_style="bright_black"), name="header", size=3),
        Layout(name="middle", size=8),
        Layout(name="bottom", ratio=1),
    )
    layout["middle"].split_row(
        Layout(Panel(net_table, title="[bold cyan]Latency & Throughput[/bold cyan]", border_style="bright_black"), name="net"),
        Layout(Panel(link_table, title="[bold cyan]Interface & Wireless[/bold cyan]", border_style="bright_black"), name="link"),
    )
    layout["bottom"].split_row(
        Layout(Panel(graph_render, title="[bold cyan]Latency Time-Series & Spike Monitor[/bold cyan]", border_style="bright_black"), name="graph", ratio=3),
        Layout(_build_analysis_panel(stats), name="analysis", ratio=2),
    )
    return layout


def run(host: str = "1.1.1.1", interval: float = 1.0) -> None:
    step = max(0.2, float(interval))
    rx0, tx0 = _read_physical_bytes()
    state = {
        "base_rx": rx0,
        "base_tx": tx0,
        "prev_rx": rx0,
        "prev_tx": tx0,
        "prev_ts": time.monotonic(),
        "peak_dl": 0.0,
        "peak_ul": 0.0,
    }
    try:
        with Live(build_dashboard(host, step, state), auto_refresh=False, screen=True) as live:
            live.refresh()
            while True:
                t0 = time.monotonic()
                live.update(build_dashboard(host, step, state), refresh=True)
                elapsed = time.monotonic() - t0
                if elapsed < step:
                    time.sleep(step - elapsed)
    except KeyboardInterrupt:
        pass
