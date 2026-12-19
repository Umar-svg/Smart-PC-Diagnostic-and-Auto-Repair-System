"""Running Windows' own command-line tools for the fixes (CON-05, SRS Table 26).

Defensive choices:
* Only an allow-list of Windows-supplied tools can be run.
* They are started from their fixed location under %SystemRoot%\\System32,
  never looked up through PATH, so a planted ``netsh.exe`` in another folder
  cannot be picked up.
* Arguments are passed as a list (no shell), so values such as adapter names
  cannot inject extra commands.
* Every call has a timeout.
* Success is judged by the exit code, never by reading the (translated)
  message text (NFR-POR-003).
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass

from ..common.errors import WindowsApiError

_CREATE_NO_WINDOW = 0x08000000

ALLOWED_TOOLS: dict[str, str] = {
    "icacls": r"System32\icacls.exe",
    "ipconfig": r"System32\ipconfig.exe",
    "pnputil": r"System32\pnputil.exe",
    "powershell": r"System32\WindowsPowerShell\v1.0\powershell.exe",
}
REBOOT_REQUIRED_EXIT_CODE = 3010   # pnputil: success, restart needed


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


def tool_path(tool: str) -> str:
    if tool not in ALLOWED_TOOLS:
        raise WindowsApiError(f"'{tool}' is not an allowed system tool.")
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    return os.path.join(root, ALLOWED_TOOLS[tool])


def run_tool(tool: str, args: list[str], timeout_seconds: float = 60.0,
             ok_exit_codes: tuple[int, ...] = (0,)) -> CommandResult:
    """Run an allowed tool; raise WindowsApiError unless the exit code is acceptable."""
    if sys.platform != "win32":
        raise WindowsApiError(f"{tool} is only available on Windows.")
    encoding = "oem" if sys.platform == "win32" else "utf-8"
    try:
        completed = subprocess.run(
            [tool_path(tool), *args], capture_output=True, timeout=timeout_seconds,
            check=False, creationflags=_CREATE_NO_WINDOW)
    except FileNotFoundError as exc:
        raise WindowsApiError(f"{tool} was not found at {tool_path(tool)}.") from exc
    except subprocess.TimeoutExpired as exc:
        raise WindowsApiError(f"{tool} did not finish within {timeout_seconds:.0f} s.") from exc
    result = CommandResult(completed.returncode,
                           completed.stdout.decode(encoding, errors="replace").strip(),
                           completed.stderr.decode(encoding, errors="replace").strip())
    if result.exit_code not in ok_exit_codes:
        message = (result.stderr or result.stdout)[:300]
        raise WindowsApiError(f"{tool} {' '.join(args[:2])} failed with exit code "
                              f"{result.exit_code}: {message}")
    return result


def run_powershell(script: str, timeout_seconds: float = 60.0) -> CommandResult:
    """Run a PowerShell script that stops at the first error."""
    full = ("$ErrorActionPreference = 'Stop'; "
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; " + script)
    return run_tool("powershell", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-Command", full], timeout_seconds)
