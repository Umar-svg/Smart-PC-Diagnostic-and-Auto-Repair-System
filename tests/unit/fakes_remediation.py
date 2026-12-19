"""In-memory stand-ins for the Windows receivers used by the fixes.

Each fake holds a small model of the system state, so a test can check that
undo really returns it to the snapshot (NFR-REL-001) without touching Windows.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from smart_pc_diag.common.errors import WindowsApiError
from smart_pc_diag.config import load_config
from smart_pc_diag.remediation import FixContext
from smart_pc_diag.windows.device_control import DeviceState, DriverPackage, InstalledDriver
from smart_pc_diag.windows.network_control import AdapterState
from smart_pc_diag.windows.process_control import ProcessInfo


@dataclass
class FakeNetwork:
    adapters: dict[str, AdapterState] = field(default_factory=dict)
    static_dns: dict[str, list[str]] = field(default_factory=dict)        # by GUID
    reachable: set[str] = field(default_factory=set)
    dhcp_gives: tuple[str, ...] = ("192.168.1.50",)
    fail_on: set[str] = field(default_factory=set)
    calls: list[str] = field(default_factory=list)

    def _check(self, name):
        self.calls.append(name)
        if name in self.fail_on:
            raise WindowsApiError(f"{name} failed")

    def adapter_state(self, adapter):
        return self.adapters.get(adapter, AdapterState(adapter, False, False, False))

    def static_dns_servers(self, guid):
        return list(self.static_dns.get(guid, []))

    def flush_dns_cache(self):
        self._check("flush")

    def set_dns_automatic(self, adapter):
        self._check("dns_auto")
        self.static_dns[self.adapters[adapter].guid] = []

    def set_dns_static(self, adapter, servers):
        self._check("dns_static")
        self.static_dns[self.adapters[adapter].guid] = list(servers)

    def set_adapter_enabled(self, adapter, enabled):
        self._check(f"enable={enabled}")
        state = self.adapters[adapter]
        self.adapters[adapter] = replace(state, enabled=enabled, connected=enabled)

    def release_dhcp(self, adapter):
        self._check("release")
        self.adapters[adapter] = replace(self.adapters[adapter], ipv4_addresses=())

    def renew_dhcp(self, adapter):
        self._check("renew")
        self.adapters[adapter] = replace(self.adapters[adapter], ipv4_addresses=self.dhcp_gives)

    def gateway_reachable(self, gateway, timeout_seconds, attempts):
        return gateway in self.reachable


@dataclass
class FakeDevices:
    devices: dict[str, DeviceState] = field(default_factory=dict)
    drivers: dict[str, InstalledDriver] = field(default_factory=dict)
    packages: list[DriverPackage] = field(default_factory=list)
    code_after_restart: int = 0
    fail_on: set[str] = field(default_factory=set)

    def device_state(self, device_id):
        return self.devices.get(device_id, DeviceState(device_id, exists=False))

    def devices_of_class(self, device_class):
        return [d for d in self.devices.values() if d.device_class == device_class]

    def set_device_enabled(self, device_id, enabled):
        if f"enable={enabled}" in self.fail_on:
            raise WindowsApiError("pnputil failed")
        state = self.devices[device_id]
        self.devices[device_id] = replace(state, error_code=self.code_after_restart if enabled else 22)
        return False

    def installed_driver(self, device_id):
        return self.drivers.get(device_id)

    def driver_packages(self):
        return list(self.packages)

    def package_for(self, published_name):
        return next((p for p in self.packages if p.published_name == published_name), None)

    def install_driver(self, hardware_id, inf_path):
        if "install" in self.fail_on:
            raise WindowsApiError("UpdateDriverForPlugAndPlayDevices failed")
        package = next(p for p in self.packages if p.inf_path == inf_path)
        for device_id, driver in self.drivers.items():
            if driver.hardware_id == hardware_id:
                self.drivers[device_id] = replace(driver, inf_name=package.published_name,
                                                  version=package.version)
        return False


@dataclass
class FakeProcesses:
    running: dict[int, ProcessInfo] = field(default_factory=dict)
    started: list[tuple] = field(default_factory=list)
    refuse_end: bool = False

    def process_info(self, pid):
        return self.running.get(pid)

    def is_running(self, pid, create_time):
        info = self.running.get(pid)
        return info is not None and info.create_time == create_time

    def end_process(self, pid, create_time, timeout_seconds):
        if self.refuse_end:
            raise WindowsApiError("access denied")
        self.running.pop(pid, None)

    def start_process(self, exe, args, cwd):
        self.started.append((exe, tuple(args), cwd))
        return 9999


def fix_context(network=None, devices=None, processes=None, *, admin=True, user="alice",
                config=None) -> FixContext:
    return FixContext(config=config or load_config(), network=network or FakeNetwork(),
                      devices=devices or FakeDevices(), processes=processes or FakeProcesses(),
                      current_user=user, is_admin=admin, sleep=lambda _s: None)


class FakeRestorePoints:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.created: list[str] = []

    def create(self, description: str) -> int:
        if self.fail:
            raise WindowsApiError("Windows did not create a new restore point.")
        self.created.append(description)
        return 41 + len(self.created)


class ScriptedUI:
    """Answers confirmations from a list and records everything shown."""

    def __init__(self, *answers: bool) -> None:
        self.answers = list(answers)
        self.shown: list[str] = []
        self.questions: list[str] = []

    def show(self, text: str) -> None:
        self.shown.append(text)

    def confirm(self, question: str) -> bool:
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else False
