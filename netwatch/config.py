from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import tomllib

from netwatch.probes import parse_target

DEFAULT_HOSTS = ["1.1.1.1", "8.8.8.8"]
DEFAULT_CONFIG_TOML = "\n".join([
    "# NetWatch configuration",
    "[monitoring]",
    "default_hosts = [\"1.1.1.1\", \"8.8.8.8\"]",
    "interval = 1.0",
    "timeout = 2.0",
    "interface = \"auto\"",
    "",
    "[thresholds]",
    "good_ms = 25.0",
    "warning_ms = 60.0",
    "",
    "[alerts]",
    "alert_rtt_ms = 100.0",
    "max_loss_pct = 5.0",
    "min_mos = 3.5",
    "bell = false",
    "debounce_samples = 2",
    "recovery_samples = 2",
    "hysteresis_pct = 10.0",
    "",
])


def get_config_path(custom_path: str | Path | None = None) -> Path:
    if custom_path is not None:
        return Path(custom_path).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "netwatch" / "config.toml"


@dataclass(slots=True)
class NetWatchConfig:
    default_hosts: list[str] = field(default_factory=lambda: list(DEFAULT_HOSTS))
    interval: float = 1.0
    timeout: float = 2.0
    interface: str = "auto"
    good_ms: float = 25.0
    warning_ms: float = 60.0
    alert_rtt_ms: float = 100.0
    max_loss_pct: float = 5.0
    min_mos: float = 3.5
    bell: bool = False
    debounce_samples: int = 2
    recovery_samples: int = 2
    hysteresis_pct: float = 10.0


def _section(raw: dict, name: str) -> dict:
    sec = raw.get(name, {})
    if not isinstance(sec, dict):
        raise ValueError(f"[{name}] must be a TOML table")
    return sec


def _validate(cfg: NetWatchConfig) -> NetWatchConfig:
    if not isinstance(cfg.default_hosts, list):
        raise ValueError("default_hosts must be a list")
    hosts = [str(h).strip() for h in cfg.default_hosts if str(h).strip()]
    if not hosts:
        raise ValueError("default_hosts must contain at least one host")
    for h in hosts:
        parse_target(h)
    cfg.default_hosts = hosts
    if cfg.interval <= 0:
        raise ValueError("interval must be > 0")
    if cfg.timeout <= 0:
        raise ValueError("timeout must be > 0")
    if not (0 < cfg.good_ms < cfg.warning_ms):
        raise ValueError("thresholds must satisfy 0 < good_ms < warning_ms")
    if cfg.alert_rtt_ms <= 0:
        raise ValueError("alert_rtt_ms must be > 0")
    if not (0.0 <= cfg.max_loss_pct <= 100.0):
        raise ValueError("max_loss_pct must be between 0 and 100")
    if not (1.0 <= cfg.min_mos <= 4.5):
        raise ValueError("min_mos must be between 1.0 and 4.5")
    if cfg.debounce_samples < 1:
        raise ValueError("debounce_samples must be >= 1")
    if cfg.recovery_samples < 1:
        raise ValueError("recovery_samples must be >= 1")
    if not (0.0 <= cfg.hysteresis_pct < 100.0):
        raise ValueError("hysteresis_pct must be between 0 and 100")
    return cfg


def load_config(path: str | Path | None = None) -> NetWatchConfig:
    cfg_path = get_config_path(path)
    if not cfg_path.exists():
        return NetWatchConfig()
    try:
        raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid TOML in {cfg_path}: {exc}") from exc
    mon, thr, alr = _section(raw, "monitoring"), _section(raw, "thresholds"), _section(raw, "alerts")
    return _validate(NetWatchConfig(
        default_hosts=mon.get("default_hosts", list(DEFAULT_HOSTS)),
        interval=float(mon.get("interval", 1.0)),
        timeout=float(mon.get("timeout", 2.0)),
        interface=str(mon.get("interface", "auto")),
        good_ms=float(thr.get("good_ms", 25.0)),
        warning_ms=float(thr.get("warning_ms", 60.0)),
        alert_rtt_ms=float(alr.get("alert_rtt_ms", 100.0)),
        max_loss_pct=float(alr.get("max_loss_pct", 5.0)),
        min_mos=float(alr.get("min_mos", 3.5)),
        bell=bool(alr.get("bell", False)),
        debounce_samples=int(alr.get("debounce_samples", 2)),
        recovery_samples=int(alr.get("recovery_samples", 2)),
        hysteresis_pct=float(alr.get("hysteresis_pct", 10.0)),
    ))


def init_config(path: str | Path | None = None, force: bool = False) -> tuple[Path, bool]:
    cfg_path = get_config_path(path)
    if cfg_path.exists() and not force:
        return cfg_path, False
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return cfg_path, True
