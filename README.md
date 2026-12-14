# NetWatch

[![CI](https://github.com/WhoamiRAGE/NetWatch/actions/workflows/ci.yml/badge.svg)](https://github.com/WhoamiRAGE/NetWatch/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/WhoamiRAGE/NetWatch)](https://github.com/WhoamiRAGE/NetWatch/releases)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)

**NetWatch** is a terminal-based network diagnostics and real-time telemetry CLI for Linux. It combines a multi-panel Rich TUI dashboard with scriptable subcommands for subnet discovery, device fingerprinting, port scanning, route tracing, and SNMP inspection.

## Key Features
- **Multi-Panel Live TUI:** Real-time ICMP latency, jitter, packet loss, non-blocking RX/TX throughput, interface/wireless link metrics, color-coded sub-block latency graph, ITU-T MOS score, P50/P95/P99 percentiles, and distribution bars.
- **Subnet & Device Discovery (`scan`):** Active host discovery, MAC vendor lookup via `manuf`, OS/device detection, and open port checks.
- **Diagnostics (`trace`, `ports`, `snmp`, `ping`, `wifi`):** Hop-by-hop route tracing, TCP port scanning, SNMP OID queries, and wireless link inspection.
- **Automation Ready (`--json`):** Structured JSON output across subcommands.

## Installation

### Automatic Setup (Bash, Zsh & Fish)
```bash
git clone [https://github.com/WhoamiRAGE/NetWatch.git](https://github.com/WhoamiRAGE/NetWatch.git)
cd NetWatch
./install.sh
```
This script creates `.venv`, installs all dependencies, and links `netwatch` to `~/.local/bin/netwatch` so you can run it globally without manually activating the virtual environment.

### Manual Setup
```bash
python3 -m venv .venv
# Bash / Zsh:
source .venv/bin/activate && pip install -e .
# Fish shell:
source .venv/bin/activate.fish && pip install -e .
```

## Usage
- Live TUI dashboard: `netwatch --host 1.1.1.1 --interval 0.5`
- Subnet scan (JSON): `netwatch scan --json`
- Route trace: `netwatch trace --host cloudflare.com`
- Port scan: `netwatch ports --host 192.168.1.1`
- SNMP query: `netwatch snmp --host 192.168.1.1`

## Testing & CI
Run `.venv/bin/pytest -v` to execute the full test suite. GitHub Actions automatically verifies Python 3.11-3.13 on push/PR and publishes wheel/sdist releases on `v*` tags.
