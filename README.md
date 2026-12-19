# NetWatch

<img width="1344" height="756" alt="image" src="https://github.com/user-attachments/assets/72666371-d2f7-4528-93eb-a9abf8ec860b" />


[![CI](https://github.com/WhoamiRAGE/NetWatch/actions/workflows/ci.yml/badge.svg)](https://github.com/WhoamiRAGE/NetWatch/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/WhoamiRAGE/NetWatch)](https://github.com/WhoamiRAGE/NetWatch/releases)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)

**NetWatch** is a terminal-based network diagnostics and real-time telemetry CLI for Linux. It combines a multi-panel Rich TUI dashboard with parallel multi-host monitoring, TOML configuration, threshold alerts, session export, and scriptable subcommands.

## Key Features
- **Multi-Panel Live TUI:** Real-time ICMP latency, jitter, packet loss, non-blocking RX/TX throughput, interface/wireless link metrics, color-coded sub-block latency graph, ITU-T MOS score, P50/P95/P99 percentiles, and distribution bars.
- **Parallel Multi-Host Monitoring (`--hosts`):** Monitor multiple targets concurrently via `ThreadPoolExecutor` with a comparative table, sparklines, and status badges.
- **TOML Configuration (`--config`, `--init-config`):** Zero-dependency `tomllib` config at `~/.config/netwatch/config.toml` for default hosts, interval, dynamic latency thresholds, and alert rules.
- **Alerts & Event Ticker (`--bell`):** Real-time timeout, RTT spike, packet loss, and low-MOS alerts with cooldown, ring buffer, and optional terminal bell.
- **Session Export & Summary (`--export`):** Save session telemetry to `.json` or `.csv` and print a summary table on exit.
- **Diagnostics (`scan`, `wifi`, `trace`, `bw`, `snmp`):** Active LAN host discovery, MAC vendor lookup via `manuf`, device detection, wireless stats, route tracing, live bandwidth, and SNMPv2c queries.
- **Automation Ready (`--json`):** Structured JSON output across subcommands.

## Installation

### Automatic Setup (Bash, Zsh & Fish)
```bash
git clone https://github.com/WhoamiRAGE/NetWatch.git
cd NetWatch
./install.sh
```
Creates `.venv`, installs dependencies, and links `netwatch` to `~/.local/bin/netwatch`.

### Manual Setup
```bash
python3 -m venv .venv
# Bash / Zsh: source .venv/bin/activate && pip install -e .
# Fish shell: source .venv/bin/activate.fish && pip install -e .
```

## Usage
- Live TUI (single host): `netwatch --host 1.1.1.1 --interval 0.5`
- Multi-host parallel monitor: `netwatch --hosts 192.168.1.1,1.1.1.1,8.8.8.8`
- Create default config: `netwatch --init-config` (add `--force` to overwrite)
- Custom config & export: `netwatch --config ~/.config/netwatch/config.toml --export session.json --bell`
- Subnet scan (JSON): `netwatch scan --json`
- Wi-Fi info: `netwatch wifi --json`
- Route trace: `netwatch trace cloudflare.com`
- Live bandwidth: `netwatch bw`
- SNMP query: `netwatch snmp 192.168.1.1 public`

## Testing & CI
Run `.venv/bin/pytest -v` to execute the test suite (59 tests). GitHub Actions verifies Python 3.11-3.13 on push/PR and publishes wheel/sdist releases on `v*` tags.
