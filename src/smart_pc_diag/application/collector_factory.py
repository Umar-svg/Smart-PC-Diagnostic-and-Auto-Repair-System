"""Creates the real collectors and fix receivers with real Windows adapters.

This is the composition root: the only place that chooses concrete Windows
classes. Tests pass fakes instead.
"""
from __future__ import annotations

from ..collection.base import Collector
from ..collection.disk import DiskCollector
from ..collection.drivers import DriverCollector
from ..collection.network import NetworkCollector
from ..collection.processes import ProcessCollector
from ..common.models import Category
from ..config import AppConfig
from ..knowledge.error_codes import load_catalog
from ..remediation import FixContext
from ..windows import SystemInfo
from ..windows.desktop import Win32HungWindowDetector
from ..windows.device_control import WindowsDeviceControl
from ..windows.event_log import PowerShellEventLogReader
from ..windows.icmp import WindowsIcmpPinger
from ..windows.network_control import WindowsNetworkControl
from ..windows.process_control import PsutilProcessControl
from ..windows.processes import PsutilProcessSource
from ..windows.registry import WinRegRegistryReader
from ..windows.wmi_client import WindowsWmiClient


def build_default_collectors(config: AppConfig) -> dict[Category, Collector]:
    wmi = WindowsWmiClient()
    events = PowerShellEventLogReader()
    return {
        Category.DISK: DiskCollector(wmi, events, config.disk, config.remediation.temp_folders),
        Category.DRIVERS: DriverCollector(wmi, events, load_catalog(config.knowledge_cache_path),
                                          config.driver_event_lookback_days),
        Category.PROCESSES: ProcessCollector(PsutilProcessSource(), Win32HungWindowDetector(),
                                             events, config.processes),
        Category.NETWORK: NetworkCollector(wmi, WinRegRegistryReader(), WindowsIcmpPinger(),
                                           config.network),
    }


def build_fix_context(config: AppConfig, system: SystemInfo) -> FixContext:
    wmi = WindowsWmiClient()
    return FixContext(
        config=config,
        network=WindowsNetworkControl(wmi, WinRegRegistryReader(), WindowsIcmpPinger()),
        devices=WindowsDeviceControl(wmi),
        processes=PsutilProcessControl(),
        current_user=system.windows_user(),
        is_admin=system.is_admin(),
    )
