from time import sleep
import psutil

from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from netwatch import __version__
from netwatch.graph import get_ping_stats, ping_history, render_graph, update_ping
from netwatch.network import _read_total_bytes, get_network_speed
from netwatch.ping import get_ping
from netwatch.wifi import get_wifi_info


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
        if iface != "lo" and not iface.startswith(("docker", "veth", "br-", "virbr")) and info.isup:
            speed = f"{info.speed} Mbps" if info.speed > 0 else "Active"
            return {"interface": iface, "ssid": "Wired / Ethernet", "signal": "N/A", "rx_rate": speed, "tx_rate": speed}
    return {}


def build_dashboard(host: str = "1.1.1.1", interval: float = 1.0, base_rx: int = 0, base_tx: int = 0) -> Layout:
    dl, ul = get_network_speed()
    cur_rx, cur_tx = _read_total_bytes()
    ping_val = get_ping(host)
    update_ping(ping_val)
    stats = get_ping_stats(ping_history)
    wifi = get_wifi_info() or _active_link_fallback()

    is_online = ping_val != "Timeout"
    status_badge = "[bold green]● ONLINE[/bold green]" if is_online else "[bold red]● TIMEOUT[/bold red]"
    header_text = Text.from_markup(
        f"[bold white]NetWatch[/bold white] [dim]v{__version__}[/dim]   "
        f"[dim]Target:[/dim] [bold cyan]{host}[/bold cyan]   "
        f"[dim]Interval:[/dim] [white]{interval:.1f}s[/white]   "
        f"{status_badge}"
    )

    net_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    net_table.add_column("Key", style="dim", width=14, no_wrap=True)
    net_table.add_column("Val", style="bold")

    ping_str = f"[bold green]{ping_val} ms[/bold green]" if is_online else "[bold red]Timeout[/bold red]"
    loss = stats["loss_pct"]
    loss_color = "green" if loss == 0 else ("yellow" if loss < 5 else "red")

    net_table.add_row("Ping", ping_str)
    net_table.add_row("Jitter", f"[cyan]{stats['jitter']} ms[/cyan]")
    net_table.add_row("Packet Loss", f"[{loss_color}]{loss}% ({stats['lost']}/{stats['sent']})[/{loss_color}]")
    net_table.add_row("Download", f"[bold green]{format_speed(dl)}[/bold green]")
    net_table.add_row("Upload", f"[bold blue]{format_speed(ul)}[/bold blue]")
    net_table.add_row("Session RX/TX", f"[dim]{format_bytes(max(0, cur_rx - base_rx))} / {format_bytes(max(0, cur_tx - base_tx))}[/dim]")

    link_table = Table(show_header=False, box=None, expand=True, padding=(0, 1))
    link_table.add_column("Key", style="dim", width=12, no_wrap=True)
    link_table.add_column("Val", style="bold")

    if wifi:
        sig = wifi.get("signal", "-")
        link_table.add_row("Interface", f"[bold cyan]{wifi.get('interface', '-')}[/bold cyan]")
        link_table.add_row("Network", f"[bold white]{wifi.get('ssid', '-')}[/bold white]")
        link_table.add_row("Signal", _signal_bar(sig) if "dBm" in sig else sig)
        link_table.add_row("RX Rate", f"[green]{wifi.get('rx_rate', '-')}[/green]")
        link_table.add_row("TX Rate", f"[blue]{wifi.get('tx_rate', '-')}[/blue]")
    else:
        link_table.add_row("Status", "[red]No active interface[/red]")

    layout = Layout(name="root")
    layout.split_column(
        Layout(Panel(header_text, border_style="bright_black"), name="header", size=3),
        Layout(name="middle", size=9),
        Layout(Panel(Text(render_graph(ping_history), style="green"), title="[bold cyan]Latency History[/bold cyan]", border_style="bright_black"), name="graph", size=11),
    )
    layout["middle"].split_row(
        Layout(Panel(net_table, title="[bold cyan]Latency & Throughput[/bold cyan]", border_style="bright_black"), name="net"),
        Layout(Panel(link_table, title="[bold cyan]Interface & Wireless[/bold cyan]", border_style="bright_black"), name="link"),
    )
    return layout


def run(host: str = "1.1.1.1", interval: float = 1.0) -> None:
    step = max(0.2, float(interval))
    base_rx, base_tx = _read_total_bytes()
    try:
        with Live(build_dashboard(host, step, base_rx, base_tx), refresh_per_second=max(1, int(round(1 / step))), screen=True) as live:
            while True:
                sleep(step)
                live.update(build_dashboard(host, step, base_rx, base_tx))
    except KeyboardInterrupt:
        pass
