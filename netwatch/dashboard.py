from time import sleep

from rich.live import Live
from rich.table import Table
from rich.text import Text

from netwatch.ping import get_ping
from netwatch.network import get_network_speed
from netwatch.wifi import get_wifi_info
from netwatch.graph import ping_history, update_ping, render_graph


def format_speed(speed: float) -> str:
    if speed > 1024 * 1024:
        return f"{speed / (1024 * 1024):.2f} MB/s"
    if speed > 1024:
        return f"{speed / 1024:.2f} KB/s"
    return f"{speed:.0f} B/s"


def make_table(host: str = "1.1.1.1") -> Table:
    download, upload = get_network_speed()
    wifi = get_wifi_info()
    ping = get_ping(host)
    update_ping(ping if ping != "Timeout" else 0)

    table = Table(
        title=f"NetWatch ({host})",
        show_header=True,
        header_style="bold cyan",
        border_style="bright_black",
        title_style="bold white",
    )

    table.add_column("Metric", style="dim", width=14, no_wrap=True)
    table.add_column("Value", style="bold green")

    ping_display = f"{ping} ms" if ping != "Timeout" else "[red]Timeout[/red]"
    table.add_row("Ping", ping_display)
    table.add_row("Download", format_speed(download))
    table.add_row("Upload", format_speed(upload))

    if wifi:
        table.add_row("", "")
        table.add_row("Interface", wifi.get("interface", "Unknown"))
        table.add_row("SSID", wifi.get("ssid", "Unknown"))
        table.add_row("Signal", wifi.get("signal", "Unknown"))
        table.add_row("RX Rate", wifi.get("rx_rate", "Unknown"))
        table.add_row("TX Rate", wifi.get("tx_rate", "Unknown"))

    table.add_row("", "")
    table.add_row("Ping Graph", Text(render_graph(ping_history), style="green"))

    return table


def run(host: str = "1.1.1.1", interval: float = 1.0) -> None:
    step = max(0.2, float(interval))
    try:
        with Live(make_table(host), refresh_per_second=max(1, int(round(1 / step)))) as live:
            while True:
                sleep(step)
                live.update(make_table(host))
    except KeyboardInterrupt:
        pass
