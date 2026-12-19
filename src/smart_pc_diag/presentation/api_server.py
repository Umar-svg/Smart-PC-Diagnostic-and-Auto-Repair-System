"""``serve``: a small read-only JSON API on this PC only (FR-API-001, FR-API-002).

Built with the standard library's ``http.server`` (no web framework). It lets
another program, a browser, or a future GUI read the same data the CLI
shows.

Endpoints (all GET):
    /api/v1/health                       status and version
    /api/v1/scans/latest                 latest scan with findings (same as the JSON report)
    /api/v1/scans/S-0004                 one stored scan
    /api/v1/findings?severity=Warning&category=disk
                                         findings of the latest scan, optionally filtered
    /api/v1/history?outcome=failed&category=network&since=2026-10-01&until=...
                                         past fixes and undos
    /api/v1/report                       the JSON report
    /api/v1/report.html                  the offline HTML report

Safety:
* It listens on the loopback address only (127.0.0.1); the configuration
  refuses anything else, so other computers cannot connect.
* Only GET is accepted. There is no endpoint that can scan, fix, undo or
  delete anything; other methods get "405 Method Not Allowed".
* Requests whose Host header is not a loopback name are refused (403). This
  blocks "DNS rebinding", where a web page tries to reach local servers
  through a domain name that points at 127.0.0.1.
* No CORS headers are sent, so scripts on web pages cannot read the answers.
* Each request opens its own read connection to the audit database, so
  requests never share state between threads.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .. import __version__
from ..application.context import AppContext
from ..application.history_service import HistoryFilter, list_history
from ..application.report_service import action_to_dict, build_report
from ..common.errors import NotFoundError, SmartPcDiagError
from ..common.models import Severity
from .reports import render_html

log = logging.getLogger(__name__)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
_SCAN_PATH = re.compile(r"^/api/v1/scans/(S-\d{4,})$", re.IGNORECASE)


def _one(query: dict[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    return values[0] if values else None


def host_is_loopback(host_header: str | None) -> bool:
    if not host_header:
        return False
    host = host_header.strip().lower()
    if host.startswith("["):                       # [::1]:8765
        host = host.split("]")[0] + "]"
    elif host.count(":") == 1:                     # 127.0.0.1:8765
        host = host.split(":")[0]
    return host in LOOPBACK_HOSTS


class ApiRequestHandler(BaseHTTPRequestHandler):
    """Answers one request. ``context_factory`` is set on the server."""

    server_version = f"SmartPCDiag/{__version__}"
    sys_version = ""

    # -- routing ---------------------------------------------------------------

    def do_GET(self) -> None:   # noqa: N802 (name required by http.server)
        if not host_is_loopback(self.headers.get("Host")):
            return self._send_json(HTTPStatus.FORBIDDEN, {"error": "Only local requests are accepted."})
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        try:
            context = self.server.context_factory()                    # type: ignore[attr-defined]
        except SmartPcDiagError as exc:
            return self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
        try:
            self._route(context, parts.path.rstrip("/") or "/", query)
        except NotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except SmartPcDiagError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:                                              # never crash the server
            log.exception("API request failed: %s", self.path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal error; see the log."})
        finally:
            context.close()

    def _route(self, context: AppContext, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/v1/health":
            return self._send_json(HTTPStatus.OK, {"status": "ok", "version": __version__,
                                                   "read_only": True})
        if path in ("/api/v1/scans/latest", "/api/v1/report"):
            return self._send_json(HTTPStatus.OK, build_report(context))
        match = _SCAN_PATH.match(path)
        if match:
            return self._send_json(HTTPStatus.OK, build_report(context, match.group(1).upper()))
        if path == "/api/v1/findings":
            return self._send_json(HTTPStatus.OK, self._findings(context, query))
        if path == "/api/v1/history":
            actions = list_history(context, HistoryFilter(
                category=_one(query, "category"), since=_one(query, "since"),
                until=_one(query, "until"), outcome=_one(query, "outcome")))
            return self._send_json(HTTPStatus.OK, {"actions": [action_to_dict(a) for a in actions]})
        if path == "/api/v1/report.html":
            return self._send(HTTPStatus.OK, render_html(build_report(context)).encode("utf-8"),
                              "text/html; charset=utf-8")
        raise NotFoundError(f"Unknown address {path}. Try /api/v1/health.")

    @staticmethod
    def _findings(context: AppContext, query: dict[str, list[str]]) -> dict[str, Any]:
        report = build_report(context)
        findings = report["findings"]
        severity = _one(query, "severity")
        if severity:
            valid = {s.value.lower(): s.value for s in Severity}
            if severity.lower() not in valid:
                raise SmartPcDiagError(f"severity must be one of {', '.join(valid.values())}")
            findings = [f for f in findings if f["severity"] == valid[severity.lower()]]
        category = _one(query, "category")
        if category:
            findings = [f for f in findings if f["category"] == category.lower()]
        return {"scan_id": report["scan"]["scan_id"], "findings": findings}

    # -- anything but GET is refused (FR-API-002) ---------------------------------

    def _refuse(self) -> None:
        self._send_json(HTTPStatus.METHOD_NOT_ALLOWED,
                        {"error": "This API is read-only; only GET is allowed."}, {"Allow": "GET"})

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _refuse   # noqa: N815

    # -- output ----------------------------------------------------------------

    def _send_json(self, status: HTTPStatus, body: dict[str, Any],
                   headers: dict[str, str] | None = None) -> None:
        self._send(status, json.dumps(body, indent=2, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", headers)

    def _send(self, status: HTTPStatus, payload: bytes, content_type: str,
              headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:   # noqa: A002 (signature from http.server)
        log.info("%s %s", self.address_string(), format % args)


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, host: str, port: int, context_factory: Callable[[], AppContext]) -> None:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise SmartPcDiagError("The API may only listen on the loopback address.")
        if ":" in host:
            import socket
            self.address_family = socket.AF_INET6
        super().__init__((host, port), ApiRequestHandler)
        self.context_factory = context_factory

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        host = f"[{host}]" if ":" in str(host) else host
        return f"http://{host}:{port}/api/v1/health"
