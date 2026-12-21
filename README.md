# NetWatch

<img width="1344" height="756" alt="image" src="https://github.com/user-attachments/assets/72666371-d2f7-4528-93eb-a9abf8ec860b" />


[![CI](https://github.com/WhoamiRAGE/NetWatch/actions/workflows/ci.yml/badge.svg)](https://github.com/WhoamiRAGE/NetWatch/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/WhoamiRAGE/NetWatch)](https://github.com/WhoamiRAGE/NetWatch/releases)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)

**NetWatch** is a terminal-based network diagnostics and real-time telemetry CLI/TUI for Linux (`v1.4.0`). It combines a multi-panel Rich dashboard with multi-protocol probes, gateway discovery, interactive route tracing, debounced alerts, JSONL streaming/replay, TOML configuration, session export, and scriptable subcommands.

## Key Features

- **Multi-Panel Interactive TUI:** Real-time latency, jitter, packet loss, non-blocking RX/TX throughput, interface/wireless link metrics, color-coded sub-block latency graph, ITU-T MOS score, P50/P95/P99 percentiles, distribution bars, and keyboard controls.
- **Multi-Protocol Probes:** ICMP, TCP port checks (`tcp://host:port`), DNS resolution (`dns://host`), and HTTP/HTTPS endpoints (`http://`, `https://`) with per-probe timeouts (`--timeout`).
- **Parallel Multi-Host Monitoring (`--hosts`):** Monitor multiple targets concurrently via `ThreadPoolExecutor` with a comparative table, sparklines, and status badges.
- **Gateway Discovery & Route Trace:** Automatic default gateway detection (`--with-gateway`) and non-blocking background hop tracing inside the TUI (`t`).
- **TOML Configuration (`--config`, `--init-config`):** Zero-dependency `tomllib` config at `~/.config/netwatch/config.toml` for default hosts, interval, dynamic latency thresholds, and alert rules.
- **Debounced Alerts & Event Ticker (`--bell`):** Stateful `AlertDebouncer` with breach debounce, hysteresis band, cooldown handling, `RESOLVED` recovery events, ring buffer, and optional terminal bell.
- **JSONL Streaming & Replay (`--stream`, `--stream-file`, `--replay`):** Real-time JSONL output and offline session replay in interactive TUI or JSON summary mode.
- **Session Export & Summary (`--export`):** Save session telemetry to `.json` or `.csv` with probe metadata (`kind`, `status_code`, `detail`, `error`) and interface throughput (`rx_bps`, `tx_bps`), plus a summary table on exit.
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

## Probe Targets

| Protocol | Format | Example |
|---|---|---|
| ICMP | `host` or IP | `1.1.1.1` |
| TCP | `tcp://host:port` | `tcp://example.com:443` |
| DNS | `dns://host` | `dns://example.com` |
| HTTP / HTTPS | `http://...` or `https://...` | `https://example.com` |

## Interactive Controls

| Key | Action |
|---|---|
| `↑` / `↓` / `j` / `k` / `Tab` | Switch selected target |
| `t` | Toggle Route Trace panel for the selected target |
| `p` | Pause / resume sampling |
| `r` | Reset statistics (live) or rewind (replay) |
| `e` | Export the current session immediately |
| `q` | Quit and print the Session Summary table |

## Usage

### Monitoring & Replay
- Live TUI (single host): `netwatch --host 1.1.1.1 --interval 0.5`
- Multi-host parallel monitor: `netwatch --hosts 192.168.1.1,1.1.1.1,8.8.8.8`
- Multi-protocol with gateway discovery: `netwatch --with-gateway --hosts 1.1.1.1,tcp://example.com:443,dns://example.com,https://example.com`
- One-shot JSON snapshot: `netwatch --host tcp://1.1.1.1:53 --timeout 1.5 --json`
- JSONL stream to stdout & file: `netwatch --with-gateway --stream --count 10 --interval 0.5 --timeout 3.0 --stream-file session.jsonl --hosts 1.1.1.1,tcp://example.com:443,dns://example.com,https://example.com`
- Replay recorded session (TUI / JSON): `netwatch --replay session.jsonl` | `netwatch --replay session.jsonl --json`
- Create default config: `netwatch --init-config` (add `--force` to overwrite)
- Custom config & export: `netwatch --config ~/.config/netwatch/config.toml --export session.json --bell`

### Diagnostics Subcommands
- Subnet scan (JSON): `netwatch scan --json`
- Wi-Fi info: `netwatch wifi --json`
- Route trace: `netwatch trace cloudflare.com`
- Live bandwidth: `netwatch bw`
- SNMP query: `netwatch snmp 192.168.1.1 public`

## Configuration

Alert thresholds and debounce settings live under `[alerts]` in `~/.config/netwatch/config.toml`:

```toml
[alerts]
alert_rtt_ms = 100.0
max_loss_pct = 5.0
min_mos = 3.5
bell = false
debounce_samples = 2
recovery_samples = 2
hysteresis_pct = 10.0
```

## Output Formats

- **JSON snapshot (`--json`):** `host`, `kind`, `ping_ms`, `status`, `status_code`, `detail`, `error`, `download_bps`, `upload_bps`, `wifi` (`interface`, `ssid`, `signal`, `rx_rate`, `tx_rate`)
- **JSONL stream (`--stream` / `--stream-file`):** `ts`, `seq`, `host`, `kind`, `ok`, `latency_ms`, `status_code`, `detail`, `error`, `sent`, `lost`, `loss_pct`, `jitter_ms`, `mos`
- **CSV export (`--export *.csv`):** `timestamp`, `iso_time`, `host`, `kind`, `rtt_ms`, `avg_ms`, `p95_ms`, `jitter_ms`, `loss_pct`, `mos`, `grade`, `status_code`, `detail`, `error`, `rx_bps`, `tx_bps`

## Testing & CI

Run `.venv/bin/pytest -v` to execute the test suite (96 tests). GitHub Actions verifies Python 3.11-3.13 on push/PR and publishes wheel/sdist releases on `v*` tags.
