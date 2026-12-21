# NetWatch

Minimalist multi-protocol network monitoring and NOC troubleshooting CLI/TUI (`v1.4.0`).

## Features

- **Multi-protocol probes:** ICMP, TCP port checks (`tcp://host:port`), DNS resolution (`dns://host`), and HTTP/HTTPS endpoints (`http://`, `https://`) with per-probe timeouts.
- **Interactive TUI:** Live latency graph, per-target statistics (`avg`, `min`, `max`, `p95`, `jitter`, `loss_pct`, `mos`, `grade`), host selector, and pause/reset controls.
- **Gateway discovery & Route Trace:** Automatic default gateway detection (`--with-gateway`) and non-blocking background hop tracing inside the TUI (`t`).
- **Debounced alerts:** Stateful `AlertDebouncer` with breach debounce, hysteresis band, cooldown handling, and `RESOLVED` recovery events.
- **JSONL streaming & replay:** Real-time JSONL output (`--stream`, `--stream-file`) and offline replay (`--replay`) in interactive TUI or JSON summary mode.
- **Session export:** Save telemetry to `.json` or `.csv` including probe metadata (`kind`, `status_code`, `detail`, `error`) and interface throughput (`rx_bps`, `tx_bps`).

## Installation

```bash
git clone https://github.com/WhoamiRAGE/NetWatch.git
cd NetWatch
python3 -m venv .venv
.venv/bin/pip install -e .
```

Optional global shortcut:

```bash
ln -sf "$PWD/.venv/bin/netwatch" ~/.local/bin/netwatch
```

## Probe Targets

| Protocol | Format | Example |
|---|---|---|
| ICMP | `host` or IP | `1.1.1.1` |
| TCP | `tcp://host:port` | `tcp://example.com:443` |
| DNS | `dns://host` | `dns://example.com` |
| HTTP / HTTPS | `http://...` or `https://...` | `https://example.com` |

## Usage

```bash
# Default live TUI
netwatch

# Multi-target monitoring with auto-discovered gateway and JSON export
netwatch --with-gateway --hosts 1.1.1.1,tcp://example.com:443,dns://example.com,https://example.com --export session.json

# One-shot JSON snapshot
netwatch --host tcp://1.1.1.1:53 --timeout 1.5 --json

# Stream JSONL telemetry to stdout and file
netwatch --with-gateway --stream --count 10 --interval 0.5 --timeout 3.0 --stream-file session.jsonl --hosts 1.1.1.1,tcp://example.com:443,dns://example.com,https://example.com

# Replay a recorded JSONL session (TUI or JSON summary)
netwatch --replay session.jsonl
netwatch --replay session.jsonl --json
```

Run `netwatch --help` to see all available CLI flags.

## Interactive Controls

| Key | Action |
|---|---|
| `↑` / `↓` / `j` / `k` / `Tab` | Switch selected target |
| `t` | Toggle Route Trace panel for the selected target |
| `p` | Pause / resume sampling |
| `r` | Reset statistics (live) or rewind (replay) |
| `e` | Export the current session immediately |
| `q` | Quit and print the Session Summary table |

## Configuration

Alert thresholds and debounce behavior live under the `[alerts]` section in TOML:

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

## Testing & Layout

```bash
.venv/bin/pytest -q
```

96 unit tests cover probes, keyboard handling, gateway/stream/replay, debounce/hysteresis state transitions, exporter fields, and CLI/dashboard behavior across `netwatch/`:

`cli.py`, `config.py`, `dashboard.py`, `debounce.py`, `exporter.py`, `gateway.py`, `keys.py`, `ping.py`, `probes.py`, `sampler.py`, `stream.py`
