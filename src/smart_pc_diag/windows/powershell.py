"""Running Windows PowerShell for read-only queries.

Only used where Python has no simple read API (the Event Log query). The
script text is built from constants and values quoted with ``quote``; user
input never reaches it unquoted.
"""
from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

from ..common.errors import WindowsApiError

_CREATE_NO_WINDOW = 0x08000000


def quote(value: str) -> str:
    """Quote a value as a PowerShell single-quoted string literal."""
    return "'" + value.replace("'", "''") + "'"


def run_json(script: str, timeout_seconds: float = 30.0) -> Any:
    """Run ``script`` and parse its standard output as JSON.

    The script must print JSON (for example ``ConvertTo-Json``). Empty output
    is returned as an empty list.
    """
    if sys.platform != "win32":
        raise WindowsApiError("PowerShell queries are only available on Windows.")
    full_script = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; " + script
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", full_script],
            capture_output=True, timeout=timeout_seconds, check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
    except FileNotFoundError as exc:
        raise WindowsApiError("powershell.exe was not found.") from exc
    except subprocess.TimeoutExpired as exc:
        raise WindowsApiError(f"PowerShell query took longer than {timeout_seconds:.0f} s.") from exc

    stdout = completed.stdout.decode("utf-8", errors="replace").strip()
    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        raise WindowsApiError(f"PowerShell query failed (exit {completed.returncode}): {stderr[:300]}")
    return parse_json_output(stdout)


def parse_json_output(text: str) -> Any:
    """Parse PowerShell JSON output; '' means no results."""
    if not text:
        return []
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise WindowsApiError(f"PowerShell returned output that is not JSON: {text[:200]}") from exc
