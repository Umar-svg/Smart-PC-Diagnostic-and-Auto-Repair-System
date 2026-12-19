"""Configuration validation (VR-05, VR-06, quarantine 1-90 days, loopback API)."""
import copy
import json
from pathlib import Path

import pytest

from smart_pc_diag.common.errors import ConfigError
from smart_pc_diag.config import (
    DATA_DIR_ENV_VAR, DEFAULT_CONFIG_PATH, load_config, parse_config, resolve_data_dir,
)

RAW = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))


def changed(section, key, value):
    raw = copy.deepcopy(RAW)
    raw[section][key] = value
    return raw


def test_default_file_matches_srs_values():
    cfg = load_config()
    assert cfg.disk.warning_free_percent == 15 and cfg.disk.critical_free_percent == 5
    assert cfg.processes.cpu_percent_threshold == 80
    assert cfg.processes.memory_percent_threshold == 25
    assert cfg.processes.sampling_seconds == 10
    assert cfg.network.gateway_timeout_seconds == 2 and cfg.network.dns_timeout_seconds == 3
    assert cfg.correlation_window_minutes == 10
    assert cfg.remediation.quarantine_retention_days == 14
    assert cfg.remediation.snapshot_retention_days == 30
    assert cfg.remediation.failed_fix_lookback_days == 30
    assert cfg.remediation.fix_timeout_seconds == 120
    assert cfg.scan_retention_count == 50


def test_critical_must_be_below_warning():
    with pytest.raises(ConfigError, match="lower"):
        parse_config(changed("disk", "critical_free_percent", 20))


@pytest.mark.parametrize("value", [0, 51, "15", True, None])
def test_free_space_range_and_type(value):
    with pytest.raises(ConfigError):
        parse_config(changed("disk", "warning_free_percent", value))


@pytest.mark.parametrize("days,ok", [(1, True), (90, True), (0, False), (91, False), (14.5, False)])
def test_quarantine_days_limits(days, ok):
    raw = changed("remediation", "quarantine_retention_days", days)
    if ok:
        assert parse_config(raw).remediation.quarantine_retention_days == days
    else:
        with pytest.raises(ConfigError):
            parse_config(raw)


@pytest.mark.parametrize("minutes", [0, 1441])
def test_correlation_window_limits(minutes):
    with pytest.raises(ConfigError):
        parse_config(changed("diagnosis", "default_correlation_window_minutes", minutes))


def test_api_must_listen_on_loopback_only():
    with pytest.raises(ConfigError, match="loopback"):
        parse_config(changed("api", "host", "0.0.0.0"))


def test_scraper_url_must_be_https():
    with pytest.raises(ConfigError):
        parse_config(changed("knowledge_base", "device_error_codes_url", "http://example.com"))


def test_empty_temp_folder_list_rejected():
    with pytest.raises(ConfigError):
        parse_config(changed("remediation", "temp_folders", []))


def test_missing_section():
    raw = copy.deepcopy(RAW)
    del raw["network"]
    with pytest.raises(ConfigError, match="network"):
        parse_config(raw)


def test_unreadable_and_invalid_files(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(broken)


def test_data_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv(DATA_DIR_ENV_VAR, str(tmp_path / "x"))
    assert resolve_data_dir("%ProgramData%\\SmartPCDiag") == tmp_path / "x"


def test_data_dir_fallback_when_variable_missing(monkeypatch):
    monkeypatch.delenv(DATA_DIR_ENV_VAR, raising=False)
    monkeypatch.delenv("SPD_SURELY_UNSET", raising=False)
    assert resolve_data_dir("%SPD_SURELY_UNSET%\\X") == Path.home() / ".smart_pc_diag"
