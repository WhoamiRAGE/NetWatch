import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from importlib.metadata import PackageNotFoundError, version
import json
import os
import sys
import time

from rich.console import Console
from rich.live import Live
from rich.table import Table

from netwatch import __version__
from netwatch.bandwidth import format_bytes, format_speed, get_interfaces, measure_bandwidth
from netwatch.config import NetWatchConfig, get_config_path, init_config, load_config
from netwatch.dashboard import run
from netwatch.device import detect_device
from netwatch.network import get_network_speed
from netwatch.ping import get_ping
from netwatch.probes import parse_target, run_probe
from netwatch.gateway import get_default_gateway
from netwatch.sampler import MultiHostSampler
from netwatch.stream import StreamWriter, group_replay_ticks, load_replay
from netwatch.ports import scan_ports
from netwatch.scan import get_mac, resolve_host, scan_network
from netwatch.vendor import get_vendor
from netwatch.wifi import get_wifi_info


def _get_version() -> str:
    try:
        return version("netwatch-cli")
    except PackageNotFoundError:
        return __version__


def _emit_json(payload) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def enrich_host(host: str) -> dict:
    mac = get_mac(host)
    vendor = get_vendor(mac)
    hostname = resolve_host(host)
    ports_str = scan_ports(host)
    open_ports = [int(p) for p in ports_str.split(", ") if p.strip().isdigit()]
    device = detect_device(vendor, hostname, open_ports, mac=mac)
    return {
        "ip": host,
        "vendor": vendor,
        "mac": mac,
        "device": device,
        "hostname": hostname,
        "ports": ports_str,
        "open_ports": open_ports,
    }


def cmd_scan(console: Console, network: str | None = None, as_json: bool = False) -> None:
    if not as_json and os.geteuid() != 0:
        console.print("[yellow]Warning: Running without root. MAC addresses may not be visible.[/yellow]\n")
    if not as_json:
        console.print("[dim]Scanning network...[/dim]")

    try:
        hosts = scan_network(network)
    except Exception as e:
        if as_json:
            _emit_json({"error": str(e), "hosts": []})
        else:
            console.print(f"[red]Scan failed: {e}[/red]")
        return

    if not hosts:
        if as_json:
            _emit_json({"hosts": []})
        else:
            console.print("[red]No active hosts found.[/red]")
        return

    with ThreadPoolExecutor(max_workers=32) as executor:
        futures = {executor.submit(enrich_host, h): h for h in hosts}
        results = [f.result() for f in as_completed(futures)]

    results.sort(key=lambda x: [int(p) for p in x["ip"].split(".")])

    if as_json:
        _emit_json({"count": len(results), "hosts": results})
        return

    console.print(f"[green]Found {len(results)} active hosts[/green]\n")
    table = Table(title="Network Scan", header_style="bold cyan", border_style="bright_black", title_style="bold white")
    table.add_column("IP Address", style="bold", no_wrap=True)
    table.add_column("Vendor", style="green", no_wrap=True)
    table.add_column("MAC Address", style="dim", no_wrap=True)
    table.add_column("Device Type", no_wrap=True)
    table.add_column("Hostname", style="dim", overflow="ellipsis", max_width=24)
    table.add_column("Open Ports", style="yellow", no_wrap=True)

    for item in results:
        table.add_row(item["ip"], item["vendor"], item["mac"], item["device"], item["hostname"], item["ports"])

    console.print(table)


def cmd_wifi(console: Console, as_json: bool = False) -> None:
    try:
        wifi = get_wifi_info()
    except Exception as e:
        if as_json:
            _emit_json({"error": str(e)})
        else:
            console.print(f"[red]Failed to get wifi info: {e}[/red]")
        return

    if as_json:
        _emit_json(wifi or {"error": "No wireless interface found"})
        return

    if not wifi:
        console.print("[red]No wireless interface found.[/red]")
        return

    table = Table(title="Wifi Info", header_style="bold cyan", border_style="bright_black", title_style="bold white")
    table.add_column("Property", style="dim", width=14, no_wrap=True)
    table.add_column("Value", style="bold green")
    for label, key in [("Interface", "interface"), ("SSID", "ssid"), ("Signal", "signal"), ("RX Rate", "rx_rate"), ("TX Rate", "tx_rate")]:
        table.add_row(label, wifi.get(key, "Unknown"))
    console.print(table)


def cmd_trace(console: Console, target: str, max_hops: int = 30, as_json: bool = False) -> None:
    from netwatch.trace import traceroute

    if not as_json:
        console.print(f"[dim]Tracing route to {target}...[/dim]\n")

    hops, error = traceroute(target, max_hops=max_hops)

    if as_json:
        _emit_json({"target": target, "hops": hops or [], "error": error})
        return

    if hops is None:
        console.print(f"[red]{error}[/red]")
        return

    table = Table(title=f"Traceroute — {target}", header_style="bold cyan", border_style="bright_black", title_style="bold white")
    table.add_column("Hop", style="dim", width=5, no_wrap=True)
    table.add_column("IP Address", style="bold", no_wrap=True)
    table.add_column("Hostname", style="dim")
    table.add_column("RTT", style="yellow", no_wrap=True)

    for hop in hops:
        style = "red" if hop["ip"] == "*" else "yellow"
        table.add_row(str(hop["hop"]), hop["ip"], hop["hostname"], f"[{style}]{hop['rtt']}[/{style}]")

    console.print(table)
    if error:
        console.print(f"[yellow]{error}[/yellow]")


def cmd_bw(console: Console, iface: str | None = None, interval: float = 1.0, as_json: bool = False) -> None:
    interfaces = get_interfaces()
    if not interfaces:
        if as_json:
            _emit_json({"error": "No active interfaces found"})
        else:
            console.print("[red]No active interfaces found.[/red]")
        return

    if iface and iface not in interfaces:
        msg = f"Interface '{iface}' not found. Available: {', '.join(interfaces)}"
        if as_json:
            _emit_json({"error": msg, "available": interfaces})
        else:
            console.print(f"[red]{msg}[/red]")
        return

    target_iface = iface or interfaces[0]
    step = max(0.2, float(interval))

    if as_json:
        stats = measure_bandwidth(target_iface, interval=step)
        _emit_json({"interface": target_iface, "stats": stats})
        return

    def make_bw_table() -> Table:
        stats = measure_bandwidth(target_iface, interval=step)
        if not stats:
            return Table(title="No data")
        table = Table(title=f"Bandwidth Monitor — {target_iface}", header_style="bold cyan", border_style="bright_black", title_style="bold white")
        table.add_column("Metric", style="dim", width=16, no_wrap=True)
        table.add_column("Value", style="bold green")
        table.add_row("RX Speed", format_speed(stats["rx"]))
        table.add_row("TX Speed", format_speed(stats["tx"]))
        table.add_row("RX Packets/s", str(stats["rx_pkts"]))
        table.add_row("TX Packets/s", str(stats["tx_pkts"]))
        table.add_row("Errors", str(stats["errors"]))
        table.add_row("Drops", str(stats["drops"]))
        table.add_row("", "")
        table.add_row("Total RX", format_bytes(stats["rx_total"]))
        table.add_row("Total TX", format_bytes(stats["tx_total"]))
        if len(interfaces) > 1:
            table.add_row("", "")
            table.add_row("Interfaces", ", ".join(interfaces))
        return table

    try:
        with Live(make_bw_table(), refresh_per_second=max(1, int(round(1 / step)))) as live:
            while True:
                live.update(make_bw_table())
    except KeyboardInterrupt:
        pass


def cmd_snmp(console: Console, host: str, community: str = "public", port: int = 161, as_json: bool = False) -> None:
    from netwatch.snmp import COMMON_OIDS, snmp_get, snmp_get_interfaces

    if not as_json:
        console.print(f"[dim]Querying {host} via SNMP...[/dim]\n")

    info = snmp_get(host, COMMON_OIDS, community=community, port=port)
    interfaces = snmp_get_interfaces(host, community=community, port=port)

    if as_json:
        _emit_json({"host": host, "community": community, "system": info, "interfaces": interfaces})
        return

    table = Table(title=f"SNMP Info — {host}", header_style="bold cyan", border_style="bright_black", title_style="bold white")
    table.add_column("Property", style="dim", width=20, no_wrap=True)
    table.add_column("Value", style="bold green")
    for k, v in info.items():
        table.add_row(k, v)
    console.print(table)

    if interfaces:
        console.print()
        iface_table = Table(title="Interfaces", header_style="bold cyan", border_style="bright_black", title_style="bold white")
        iface_table.add_column("Index", style="dim", width=6, no_wrap=True)
        iface_table.add_column("Name", style="bold", no_wrap=True)
        iface_table.add_column("Status", no_wrap=True)
        iface_table.add_column("Speed", no_wrap=True)
        for item in interfaces:
            st_style = "green" if item["status"] == "up" else "red"
            iface_table.add_row(item["index"], item["name"], f"[{st_style}]{item['status']}[/{st_style}]", item["speed"])
        console.print(iface_table)
    else:
        console.print("\n[yellow]No interface data available.[/yellow]")


def _parse_hosts(raw: str | None) -> list[str]:
    if not raw:
        return []
    items = [part.strip() for chunk in raw.split(",") for part in chunk.split()]
    return list(dict.fromkeys([i for i in items if i]))

def cmd_init_config(console: Console, path: str | None = None, force: bool = False, as_json: bool = False) -> None:
    cfg_path, created = init_config(path, force=force)
    if as_json:
        _emit_json({"path": str(cfg_path), "created": created})
        return
    if created:
        console.print(f"[green]Created default config: {cfg_path}[/green]")
    else:
        console.print(f"[yellow]Config already exists: {cfg_path} (use --force to overwrite)[/yellow]")

def cmd_snapshot_json(host: str, timeout: float = 2.0) -> None:
    dl, ul = get_network_speed()
    result = run_probe(host, timeout=timeout, ping_fn=get_ping)
    status = "online" if result.ok else ("timeout" if result.error == "Timeout" or result.kind == "icmp" else "error")
    _emit_json({
        "host": result.target,
        "kind": result.kind,
        "ping_ms": result.latency_ms if result.ok else None,
        "status": status,
        "status_code": result.status_code,
        "detail": result.detail,
        "error": result.error,
        "download_bps": round(dl, 2),
        "upload_bps": round(ul, 2),
        "wifi": get_wifi_info(),
    })


def cmd_stream(
    hosts: list[str],
    interval: float = 1.0,
    timeout: float = 2.0,
    count: int | None = None,
    stream_path: str | None = None,
) -> None:
    step = max(0.05, float(interval))
    sampler = MultiHostSampler(hosts, ping_fn=get_ping, timeout=timeout)
    stdout_writer = StreamWriter(stream=sys.stdout)
    file_writer = StreamWriter(path=stream_path) if stream_path else None
    seq = 0
    try:
        while True:
            t0 = time.monotonic()
            seq += 1
            snaps = sampler.sample_once()
            stdout_writer.write_snapshots(snaps, seq=seq)
            if file_writer is not None:
                file_writer.write_snapshots(snaps, seq=seq)
            if count is not None and seq >= count:
                break
            elapsed = time.monotonic() - t0
            if elapsed < step:
                time.sleep(step - elapsed)
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        sampler.close()
        if file_writer is not None:
            file_writer.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="netwatch", description="NetWatch — Linux Network Monitoring Tool")
    parser.add_argument("-v", "--version", action="version", version=f"NetWatch {_get_version()}")
    parser.add_argument("--host", default="1.1.1.1", help="Target host for live ping monitor (default: 1.1.1.1)")
    parser.add_argument("-i", "--interval", type=float, default=1.0, help="Refresh interval in seconds (default: 1.0)")
    parser.add_argument("--timeout", type=float, default=None, help="Per-probe timeout in seconds (default: 2.0)")
    parser.add_argument("--json", dest="json_global", action="store_true", help="Output result as JSON")
    parser.add_argument("--hosts", default=None, help="Comma-separated target hosts for parallel monitoring")
    parser.add_argument("--config", default=None, help="Path to TOML configuration file")
    parser.add_argument("--init-config", action="store_true", help="Create default config.toml and exit")
    parser.add_argument("--force", action="store_true", help="Overwrite existing config.toml with --init-config")
    parser.add_argument("--export", default=None, help="Export session telemetry to .json or .csv on exit")
    parser.add_argument("--bell", action="store_true", help="Ring terminal bell when an alert fires")
    parser.add_argument("--with-gateway", action="store_true", help="Auto-detect and monitor default gateway alongside targets")
    parser.add_argument("--stream", action="store_true", help="Stream live probe telemetry as JSONL to stdout")
    parser.add_argument("--stream-file", default=None, help="Append live probe telemetry as JSONL to a file")
    parser.add_argument("--replay", default=None, help="Replay a recorded JSONL stream file in the dashboard")
    parser.add_argument("--count", type=int, default=None, help="Stop --stream after N sampling ticks")

    sub = parser.add_subparsers(dest="command")

    p_scan = sub.add_parser("scan", help="Scan local or specified CIDR network")
    p_scan.add_argument("--range", "-r", dest="network", default=None, help="Target CIDR range (e.g. 192.168.1.0/24)")
    p_scan.add_argument("--json", dest="json_sub", action="store_true", help="Output scan results as JSON")

    p_wifi = sub.add_parser("wifi", help="Show wireless interface details")
    p_wifi.add_argument("--json", dest="json_sub", action="store_true", help="Output Wi-Fi info as JSON")

    p_trace = sub.add_parser("trace", help="Trace packet route to a target host")
    p_trace.add_argument("target", help="Target hostname or IP address")
    p_trace.add_argument("-m", "--max-hops", type=int, default=30, help="Maximum hop count (default: 30)")
    p_trace.add_argument("--json", dest="json_sub", action="store_true", help="Output traceroute hops as JSON")

    p_bw = sub.add_parser("bw", help="Monitor live bandwidth on an interface")
    p_bw.add_argument("interface", nargs="?", default=None, help="Network interface name")
    p_bw.add_argument("-i", "--interval", type=float, default=1.0, help="Measurement interval in seconds")
    p_bw.add_argument("--json", dest="json_sub", action="store_true", help="Output single sample as JSON")

    p_snmp = sub.add_parser("snmp", help="Query device info and interfaces via SNMPv2c")
    p_snmp.add_argument("host", help="Target SNMP host or IP")
    p_snmp.add_argument("community", nargs="?", default="public", help="SNMP community string (default: public)")
    p_snmp.add_argument("-p", "--port", type=int, default=161, help="SNMP UDP port (default: 161)")
    p_snmp.add_argument("--json", dest="json_sub", action="store_true", help="Output SNMP results as JSON")

    return parser


def main(argv: list[str] | None = None) -> None:
    console = Console()
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_argv)
    as_json = bool(getattr(args, "json_global", False) or getattr(args, "json_sub", False))
    if args.init_config:
        cmd_init_config(console, path=args.config, force=args.force, as_json=as_json)
        return
    if args.command == "scan":
        cmd_scan(console, network=args.network, as_json=as_json)
    elif args.command == "wifi":
        cmd_wifi(console, as_json=as_json)
    elif args.command == "trace":
        cmd_trace(console, target=args.target, max_hops=args.max_hops, as_json=as_json)
    elif args.command == "bw":
        cmd_bw(console, iface=args.interface, interval=args.interval, as_json=as_json)
    elif args.command == "snmp":
        cmd_snmp(console, host=args.host, community=args.community, port=args.port, as_json=as_json)
    else:
        host_explicit = any(a == "--host" or a.startswith("--host=") for a in raw_argv)
        interval_explicit = any(a in ("-i", "--interval") or a.startswith("--interval=") for a in raw_argv)
        cfg_path = get_config_path(args.config)
        cfg_loaded = args.config is not None or cfg_path.exists()
        try:
            cfg = load_config(args.config) if cfg_loaded else NetWatchConfig()
        except ValueError as e:
            if as_json:
                _emit_json({"error": str(e)})
            else:
                console.print(f"[red]Config error: {e}[/red]")
            return
        interval = args.interval if interval_explicit else (cfg.interval if cfg_loaded else args.interval)
        timeout = args.timeout if args.timeout is not None else (cfg.timeout if cfg_loaded else 2.0)
        if timeout <= 0:
            if as_json:
                _emit_json({"error": "timeout must be > 0"})
            else:
                console.print("[red]--timeout must be > 0[/red]")
            return
        cfg.timeout = timeout
        if args.hosts:
            hosts = _parse_hosts(args.hosts)
            if not hosts:
                console.print("[red]--hosts must contain at least one valid host[/red]")
                return
        elif host_explicit:
            hosts = [args.host]
        elif cfg_loaded:
            hosts = list(cfg.default_hosts)
        else:
            hosts = [args.host]
        try:
            parsed_targets = [parse_target(h) for h in hosts]
        except ValueError as e:
            if as_json:
                _emit_json({"error": str(e)})
            else:
                console.print(f"[red]Invalid target: {e}[/red]")
            return
        hosts = list(dict.fromkeys(t.label for t in parsed_targets))
        primary_host = hosts[0]
        if args.count is not None and args.count <= 0:
            if as_json:
                _emit_json({"error": "count must be > 0"})
            else:
                console.print("[red]--count must be > 0[/red]")
            return
        if args.with_gateway and not args.replay:
            gw_ip, _gw_iface = get_default_gateway()
            if gw_ip:
                if gw_ip not in hosts:
                    hosts.append(gw_ip)
            elif not as_json and not args.stream:
                console.print("[yellow]Warning: default gateway could not be detected[/yellow]")
        if args.replay:
            try:
                records = load_replay(args.replay)
            except (OSError, ValueError) as e:
                if as_json:
                    _emit_json({"error": str(e)})
                else:
                    console.print(f"[red]Replay error: {e}[/red]")
                return
            if as_json:
                ticks = group_replay_ticks(records)
                _emit_json({
                    "path": args.replay,
                    "records": len(records),
                    "ticks": len(ticks),
                    "hosts": list(dict.fromkeys(r.host for r in records)),
                })
                return
            try:
                run(
                    host=primary_host,
                    interval=interval,
                    hosts=hosts,
                    config=cfg,
                    export_path=args.export,
                    bell=(True if args.bell else None),
                    replay_path=args.replay,
                )
            except Exception as e:
                console.print(f"[red]Replay error: {e}[/red]")
            return
        if args.stream:
            cmd_stream(
                hosts=hosts,
                interval=interval,
                timeout=timeout,
                count=args.count,
                stream_path=args.stream_file,
            )
            return
        if as_json:
            cmd_snapshot_json(host=parsed_targets[0].raw, timeout=timeout)
            return
        has_probe_scheme = any(t.kind != "icmp" for t in parsed_targets)
        use_v13 = bool(
            cfg_loaded
            or args.hosts
            or args.export
            or args.bell
            or args.config
            or args.timeout is not None
            or args.with_gateway
            or args.stream_file
            or has_probe_scheme
        )
        try:
            if not use_v13:
                run(host=primary_host, interval=interval)
            else:
                run(
                    host=primary_host,
                    interval=interval,
                    hosts=hosts,
                    config=cfg,
                    export_path=args.export,
                    bell=(True if args.bell else None),
                    with_gateway=args.with_gateway,
                    stream_path=args.stream_file,
                )
        except Exception as e:
            console.print(f"[red]Dashboard error: {e}[/red]")

if __name__ == "__main__":
    main()
