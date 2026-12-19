"""Configuration loading and validation.

The configuration lives in ``data/default_config.json`` inside the installed
package. It is deliberately *not* read from the user's profile or the
current folder, so a standard user cannot change thresholds or temp-folder
paths that a privileged fix relies on (NFR-SEC-004).

Every value is checked when it is loaded (defensive programming): a broken
configuration stops the program with a clear message instead of causing a
confusing failure halfway through a fix.

Requirement references: VR-05, FR-SCN-003, FR-SCN-009, FR-SCN-011/012,
FR-DIA-002, FR-ERR-002, FR-LOG-002, Table 30 (retention periods).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common.errors import ConfigError

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "data" / "default_config.json"

# Development and test override for the data folder only. It never changes
# thresholds or rules, so it cannot be used to widen what a fix may touch.
DATA_DIR_ENV_VAR = "SMART_PC_DIAG_HOME"


@dataclass(frozen=True)
class DiskSettings:
    warning_free_percent: float
    critical_free_percent: float
    event_lookback_days: int


@dataclass(frozen=True)
class ProcessSettings:
    cpu_percent_threshold: float
    memory_percent_threshold: float
    sampling_seconds: int


@dataclass(frozen=True)
class NetworkSettings:
    gateway_timeout_seconds: float
    gateway_ping_count: int
    dns_timeout_seconds: float
    dns_test_host: str


@dataclass(frozen=True)
class RemediationSettings:
    fix_timeout_seconds: int
    failed_fix_lookback_days: int
    snapshot_retention_days: int
    quarantine_retention_days: int
    temp_folders: tuple[str, ...]


@dataclass(frozen=True)
class KnowledgeBaseSettings:
    device_error_codes_url: str
    request_timeout_seconds: float


@dataclass(frozen=True)
class ApiSettings:
    host: str
    port: int


@dataclass(frozen=True)
class AppConfig:
    """All settings, already validated."""

    data_dir: Path
    disk: DiskSettings
    driver_event_lookback_days: int
    processes: ProcessSettings
    network: NetworkSettings
    correlation_window_minutes: int
    remediation: RemediationSettings
    scan_retention_count: int
    knowledge_base: KnowledgeBaseSettings
    api: ApiSettings
    source_path: Path = field(default=DEFAULT_CONFIG_PATH)

    @property
    def database_path(self) -> Path:
        return self.data_dir / "audit.db"

    @property
    def quarantine_dir(self) -> Path:
        return self.data_dir / "quarantine"

    @property
    def knowledge_cache_path(self) -> Path:
        return self.data_dir / "knowledge" / "device_error_codes.json"


# --------------------------------------------------------------------------
# Small validation helpers
# --------------------------------------------------------------------------

def _section(raw: dict[str, Any], name: str) -> dict[str, Any]:
    value = raw.get(name)
    if not isinstance(value, dict):
        raise ConfigError(f"Configuration section '{name}' is missing or is not an object.")
    return value


def _number(section: dict[str, Any], key: str, where: str,
            minimum: float, maximum: float) -> float:
    value = section.get(key)
    # bool is a subclass of int in Python; reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"'{where}.{key}' must be a number, got {value!r}.")
    if not minimum <= value <= maximum:
        raise ConfigError(f"'{where}.{key}' must be between {minimum} and {maximum}, got {value}.")
    return float(value)


def _integer(section: dict[str, Any], key: str, where: str,
             minimum: int, maximum: int) -> int:
    value = _number(section, key, where, minimum, maximum)
    if value != int(value):
        raise ConfigError(f"'{where}.{key}' must be a whole number, got {value}.")
    return int(value)


def _text(section: dict[str, Any], key: str, where: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"'{where}.{key}' must be a non-empty string.")
    return value.strip()


def resolve_data_dir(configured: str) -> Path:
    """Work out the data folder.

    Order: the ``SMART_PC_DIAG_HOME`` environment variable (development and
    tests), then the configured path with ``%VARS%`` expanded. When the
    configured variable does not exist (for example on Linux during unit
    tests) a folder in the user's home directory is used instead.
    """
    override = os.environ.get(DATA_DIR_ENV_VAR)
    if override:
        return Path(override).expanduser()
    expanded = os.path.expandvars(configured)
    if "%" in expanded or "$" in expanded:
        return Path.home() / ".smart_pc_diag"
    return Path(expanded)


# --------------------------------------------------------------------------
# Public functions
# --------------------------------------------------------------------------

def parse_config(raw: dict[str, Any], source_path: Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    """Validate a configuration dictionary and build an ``AppConfig``."""
    if not isinstance(raw, dict):
        raise ConfigError("The configuration file must contain a JSON object.")

    disk_raw = _section(raw, "disk")
    disk = DiskSettings(
        warning_free_percent=_number(disk_raw, "warning_free_percent", "disk", 1, 50),
        critical_free_percent=_number(disk_raw, "critical_free_percent", "disk", 1, 50),
        event_lookback_days=_integer(disk_raw, "event_lookback_days", "disk", 1, 365),
    )
    if disk.critical_free_percent >= disk.warning_free_percent:  # VR-05
        raise ConfigError("'disk.critical_free_percent' must be lower than 'disk.warning_free_percent'.")

    proc_raw = _section(raw, "processes")
    processes = ProcessSettings(
        cpu_percent_threshold=_number(proc_raw, "cpu_percent_threshold", "processes", 1, 100),
        memory_percent_threshold=_number(proc_raw, "memory_percent_threshold", "processes", 1, 100),
        sampling_seconds=_integer(proc_raw, "sampling_seconds", "processes", 1, 60),
    )

    net_raw = _section(raw, "network")
    network = NetworkSettings(
        gateway_timeout_seconds=_number(net_raw, "gateway_timeout_seconds", "network", 0.1, 30),
        gateway_ping_count=_integer(net_raw, "gateway_ping_count", "network", 1, 10),
        dns_timeout_seconds=_number(net_raw, "dns_timeout_seconds", "network", 0.1, 30),
        dns_test_host=_text(net_raw, "dns_test_host", "network"),
    )

    rem_raw = _section(raw, "remediation")
    folders = rem_raw.get("temp_folders")
    if (not isinstance(folders, list) or not folders
            or not all(isinstance(f, str) and f.strip() for f in folders)):
        raise ConfigError("'remediation.temp_folders' must be a non-empty list of folder paths.")
    remediation = RemediationSettings(
        fix_timeout_seconds=_integer(rem_raw, "fix_timeout_seconds", "remediation", 1, 3600),
        failed_fix_lookback_days=_integer(rem_raw, "failed_fix_lookback_days", "remediation", 1, 365),
        snapshot_retention_days=_integer(rem_raw, "snapshot_retention_days", "remediation", 1, 365),
        quarantine_retention_days=_integer(rem_raw, "quarantine_retention_days", "remediation", 1, 90),
        temp_folders=tuple(f.strip() for f in folders),
    )

    kb_raw = _section(raw, "knowledge_base")
    url = _text(kb_raw, "device_error_codes_url", "knowledge_base")
    if not url.startswith("https://"):
        raise ConfigError("'knowledge_base.device_error_codes_url' must be an https:// address.")
    knowledge_base = KnowledgeBaseSettings(
        device_error_codes_url=url,
        request_timeout_seconds=_number(kb_raw, "request_timeout_seconds", "knowledge_base", 1, 120),
    )

    api_raw = _section(raw, "api")
    host = _text(api_raw, "host", "api")
    if host not in ("127.0.0.1", "localhost", "::1"):
        # The local API must never be reachable from other machines.
        raise ConfigError("'api.host' must be a loopback address (127.0.0.1, localhost or ::1).")
    api = ApiSettings(host=host, port=_integer(api_raw, "port", "api", 1024, 65535))

    return AppConfig(
        data_dir=resolve_data_dir(_text(raw, "data_dir", "root")),
        disk=disk,
        driver_event_lookback_days=_integer(
            _section(raw, "drivers"), "event_lookback_days", "drivers", 1, 365),
        processes=processes,
        network=network,
        correlation_window_minutes=_integer(  # VR-06
            _section(raw, "diagnosis"), "default_correlation_window_minutes", "diagnosis", 1, 1440),
        remediation=remediation,
        scan_retention_count=_integer(_section(raw, "audit"), "scan_retention_count", "audit", 1, 10_000),
        knowledge_base=knowledge_base,
        api=api,
        source_path=source_path,
    )


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    """Read and validate the configuration file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Cannot read configuration file {path}: {exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Configuration file {path} is not valid JSON: {exc}") from exc
    return parse_config(raw, source_path=path)
