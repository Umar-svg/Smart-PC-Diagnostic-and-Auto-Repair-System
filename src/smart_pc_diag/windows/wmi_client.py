"""Read-only WMI queries (SRS Table 26).

``WmiClient`` is the interface the collectors depend on. ``WindowsWmiClient``
is the real implementation. It talks to WMI's scripting API
(``WbemScripting.SWbemLocator``) through pywin32 directly, so this module
creates, and therefore can release, every COM object involved.

Three Windows details are handled here so no collector has to know them:

* WMI is a COM API. Every thread that uses it must call ``CoInitialize``
  first. Collectors run WMI queries in worker threads (``asyncio.to_thread``),
  so each query initialises COM for its own thread.
* Every COM object must be released before ``CoUninitialize``. Otherwise
  pywin32 prints "Win32 exception occurred releasing IUnknown" when the
  objects are freed later. Results are therefore copied into plain Python
  values and all COM references are dropped first.
* WMI returns 64-bit numbers (disk sizes) as strings. ``as_int`` converts
  them safely.
"""
from __future__ import annotations

import gc
import logging
from typing import Any, Protocol

from ..common.errors import AccessDeniedError, WindowsApiError

log = logging.getLogger(__name__)

Row = dict[str, Any]

# WBEM_E_ACCESS_DENIED and E_ACCESSDENIED, as unsigned 32-bit values.
_ACCESS_DENIED_CODES = {0x80041003, 0x80070005}
# ExecQuery flags: return immediately + forward-only (fast, low memory).
_WBEM_FLAG_RETURN_IMMEDIATELY = 0x10
_WBEM_FLAG_FORWARD_ONLY = 0x20


class WmiClient(Protocol):
    def query(self, wql: str, namespace: str = "root\\cimv2") -> list[Row]:
        """Run a WQL SELECT and return each object as a plain dict."""
        ...


def escape_wql_string(value: str) -> str:
    """Escape a value for use inside a single-quoted WQL string."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def as_int(value: Any, default: int | None = None) -> int | None:
    """Convert a WMI number (often a string for uint64) to int."""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_list(value: Any) -> list[Any]:
    """WMI returns arrays as tuples, or None when empty."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


class WindowsWmiClient:
    """Real WMI access. Only SELECT queries are allowed (scans are read-only)."""

    def query(self, wql: str, namespace: str = "root\\cimv2") -> list[Row]:
        if not wql.lstrip().upper().startswith("SELECT"):
            raise WindowsApiError("Only SELECT queries are allowed through WmiClient.")
        try:
            import pythoncom          # provided by pywin32
            import win32com.client    # provided by pywin32
        except ImportError as exc:
            raise WindowsApiError(f"WMI is not available on this system: {exc}") from exc

        pythoncom.CoInitialize()
        rows: list[Row] = []
        error: WindowsApiError | None = None
        locator = service = results = item = prop = None
        try:
            locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
            service = locator.ConnectServer(".", namespace)
            results = service.ExecQuery(wql, "WQL",
                                        _WBEM_FLAG_RETURN_IMMEDIATELY | _WBEM_FLAG_FORWARD_ONLY)
            for item in results:
                row: Row = {}
                for prop in item.Properties_:
                    row[str(prop.Name)] = _plain(prop.Value)
                rows.append(row)
        except Exception as exc:  # COM raises many different types
            error = _translate_error(exc, namespace)
            exc.with_traceback(None)   # the traceback's frames hold COM objects
        finally:
            locator = service = results = item = prop = None
            gc.collect()
            pythoncom.CoUninitialize()
        if error is not None:
            raise error
        return rows


def _plain(value: Any) -> Any:
    """Copy a WMI value into plain Python types so no COM object outlives the query."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(_plain(v) for v in value)
    return str(value)


def _error_codes(exc: BaseException) -> set[int]:
    """All HRESULT/SCODE numbers a pywin32 com_error carries, as unsigned 32-bit values."""
    codes = []
    for candidate in (getattr(exc, "hresult", None),
                      getattr(getattr(exc, "com_error", None), "hresult", None)):
        codes.append(candidate)
    excepinfo = getattr(exc, "excepinfo", None)
    if isinstance(excepinfo, tuple) and len(excepinfo) > 5:
        codes.append(excepinfo[5])     # WMI puts its own error code (SCODE) here
    return {c & 0xFFFFFFFF for c in codes if isinstance(c, int) and not isinstance(c, bool)}


def _translate_error(exc: BaseException, namespace: str) -> WindowsApiError:
    """Build our own error from a COM error, keeping only its text (no traceback)."""
    text = str(exc)
    if _error_codes(exc) & _ACCESS_DENIED_CODES or "access is denied" in text.lower():
        return AccessDeniedError(f"Access denied for WMI query in {namespace}.")
    return WindowsApiError(f"WMI query failed in {namespace}: {text[:300]}")
