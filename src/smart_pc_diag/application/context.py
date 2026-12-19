"""Builds the objects every command needs and hands them out.

``AppContext`` is a small container created once at start-up. The CLI (and
later the local API server and GUI) ask it for repositories instead of
creating their own, so tests can swap in an in-memory database and a fake
``SystemInfo``.
"""
from __future__ import annotations

from collections.abc import Callable
import logging
from dataclasses import dataclass, field
from pathlib import Path

from ..audit import ActionRepository, AuditJournal, Database, ScanRepository
from ..collection.base import Collector
from ..common.models import Category
from ..config import AppConfig, load_config
from ..remediation import FixContext
from ..windows.restore_point import PowerShellRestorePointCreator, RestorePointCreator
from .collector_factory import build_default_collectors, build_fix_context
from ..windows import SystemInfo, WindowsSystemInfo
from ..windows.data_folder import share_audit_log

log = logging.getLogger(__name__)

FIRST_RUN_NOTICE = (
    "Smart PC Diagnostic is provided as-is, without warranty. Scanning only reads "
    "information. A fix changes system settings only after you confirm that "
    "specific fix, and every applied fix can be undone from the history."
)


@dataclass
class AppContext:
    config: AppConfig
    database: Database
    journal: AuditJournal
    scans: ScanRepository
    actions: ActionRepository
    system: SystemInfo
    # Replaced with fakes in tests; real Windows collectors by default.
    collectors_factory: Callable[[AppConfig], dict[Category, Collector]] = field(
        default=build_default_collectors)

    fix_context_factory: Callable[[AppConfig, SystemInfo], FixContext] = field(
        default=build_fix_context)
    restore_point_factory: Callable[[], RestorePointCreator] = field(
        default=PowerShellRestorePointCreator)

    def collectors(self) -> dict[Category, Collector]:
        return self.collectors_factory(self.config)

    def fix_context(self) -> FixContext:
        return self.fix_context_factory(self.config, self.system)

    @property
    def lock_path(self) -> Path:
        return self.config.data_dir / "operation.lock"

    @property
    def is_admin(self) -> bool:
        return self.system.is_admin()

    @property
    def windows_user(self) -> str:
        return self.system.windows_user()

    def close(self) -> None:
        self.database.close()


def build_context(config: AppConfig | None = None, system: SystemInfo | None = None,
                  database_path: Path | str | None = None) -> AppContext:
    """Create the context. Raises ``ConfigError`` or ``AuditLogUnavailable``."""
    config = config or load_config()
    system = system or WindowsSystemInfo()
    path = database_path if database_path is not None else config.database_path
    database = Database(path)
    if system.is_admin():
        # D10: an elevated run makes sure standard users can still write the log.
        for problem in share_audit_log(path):
            log.warning("%s", problem)
    journal = AuditJournal(database)
    return AppContext(
        config=config,
        database=database,
        journal=journal,
        scans=ScanRepository(database),
        actions=ActionRepository(database, journal),
        system=system,
    )


def first_run_notice(config: AppConfig) -> str | None:
    """Return the as-is notice the first time the tool runs (NFR-LEG-002), else None.

    A marker file in the data folder remembers that it has been shown. If the
    marker cannot be written the notice is simply shown again next time.
    """
    marker = config.data_dir / ".first_run_done"
    if marker.exists():
        return None
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("shown\n", encoding="utf-8")
    except OSError:
        pass
    return FIRST_RUN_NOTICE
