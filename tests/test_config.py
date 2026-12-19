import pytest
from netwatch.config import NetWatchConfig, get_config_path, init_config, load_config

def test_load_missing_returns_defaults(tmp_path):
    assert load_config(tmp_path / "missing.toml") == NetWatchConfig()

def test_init_and_roundtrip(tmp_path):
    cfg_path = tmp_path / "netwatch" / "config.toml"
    path, created = init_config(cfg_path)
    assert path == cfg_path and created is True
    assert init_config(cfg_path) == (cfg_path, False)
    assert load_config(cfg_path) == NetWatchConfig()
    cfg_path.write_text("[monitoring]\ninterval = 2.0\n", encoding="utf-8")
    assert init_config(cfg_path, force=True) == (cfg_path, True)
    assert load_config(cfg_path).interval == 1.0

def test_xdg_and_custom_values(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    target = get_config_path()
    assert target == tmp_path / "netwatch" / "config.toml"
    target.parent.mkdir(parents=True)
    target.write_text("\n".join([
        "[monitoring]",
        "default_hosts = [\"192.168.1.1\", \"9.9.9.9\"]",
        "interval = 0.5",
        "interface = \"wlan0\"",
        "[thresholds]",
        "good_ms = 20.0",
        "warning_ms = 50.0",
        "[alerts]",
        "alert_rtt_ms = 80.0",
        "max_loss_pct = 2.5",
        "min_mos = 3.8",
        "bell = true",
    ]), encoding="utf-8")
    cfg = load_config()
    assert cfg.default_hosts == ["192.168.1.1", "9.9.9.9"]
    assert (cfg.interval, cfg.interface, cfg.good_ms, cfg.warning_ms) == (0.5, "wlan0", 20.0, 50.0)
    assert (cfg.alert_rtt_ms, cfg.max_loss_pct, cfg.min_mos, cfg.bell) == (80.0, 2.5, 3.8, True)

@pytest.mark.parametrize("body", [
    "[monitoring\nbroken",
    "[monitoring]\ndefault_hosts = \"1.1.1.1\"\n",
    "[monitoring]\ndefault_hosts = []\n",
    "[monitoring]\ninterval = 0\n",
    "[thresholds]\ngood_ms = 60.0\nwarning_ms = 60.0\n",
    "[alerts]\nmax_loss_pct = 120.0\n",
    "[alerts]\nmin_mos = 4.9\n",
])
def test_invalid_configs_raise(tmp_path, body):
    p = tmp_path / "bad.toml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(p)
