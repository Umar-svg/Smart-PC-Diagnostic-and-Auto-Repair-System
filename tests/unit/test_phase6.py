"""Phase 6: reports (FR-UI-002/003), the update-kb scraper (FR-KB-001..003) and the
read-only local API (FR-API-001/002)."""
import asyncio
import json
import threading
import urllib.error
import urllib.request

import pytest

from smart_pc_diag.application.context import build_context
from smart_pc_diag.application.report_service import build_report
from smart_pc_diag.common.errors import NotFoundError
from smart_pc_diag.common.models import Evidence, Severity
from smart_pc_diag.config import load_config
from smart_pc_diag.knowledge import scraper
from smart_pc_diag.knowledge.error_codes import load_catalog
from smart_pc_diag.knowledge.scraper import (
    MIN_CODES_TO_ACCEPT, ScrapeError, ScrapeResult, parse_index, parse_problem_page, update_cache,
)
from smart_pc_diag.presentation.api_server import ApiServer, host_is_loopback
from smart_pc_diag.presentation.cli import ExitCode, main
from smart_pc_diag.presentation.reports import render_html, render_json
from smart_pc_diag.windows import FakeSystemInfo
from tests.unit.conftest import make_finding, make_scan

NASTY = '<script>alert("x")</script> & "quotes"'


def saved_scan(ctx):
    findings = [
        make_finding(fix_id="FIX-DSK-01", target="C:", severity=Severity.WARNING, title="Drive C: is full"),
        make_finding(fix_id=None, severity=Severity.CRITICAL, title=NASTY,
                     evidence=[Evidence("System event log", "2026-12-09T16:42:06+00:00", NASTY)]),
    ]
    return ctx.scans.save(make_scan(findings))


# -- reports ------------------------------------------------------------------------------

def test_report_data_follows_the_data_model(context):
    scan = saved_scan(context)
    report = build_report(context)
    assert report["scan"]["scan_id"] == scan.scan_id
    assert report["summary"] == {"findings": 2, "critical": 1, "warning": 1, "info": 0, "fixable": 1}
    first = report["findings"][0]
    assert {"finding_id", "category", "severity", "title", "explanation", "target", "fix_id",
            "evidence", "recommended_action", "report_only"} <= set(first)
    assert report["findings"][0]["fix"]["class"] == "reversible"
    assert "--dry-run" in report["findings"][0]["recommended_action"]
    assert report["findings"][1]["report_only"] and report["findings"][1]["fix"] is None


def test_json_report_round_trips(context):
    saved_scan(context)
    assert json.loads(render_json(build_report(context)))["summary"]["findings"] == 2


def test_html_report_is_offline_escaped_and_not_colour_only(context):
    saved_scan(context)
    page = render_html(build_report(context))
    assert page.startswith("<!DOCTYPE html>") and "</html>" in page
    assert "<script" not in page                              # untrusted text is escaped
    assert "&lt;script&gt;" in page
    for external in ("http://", "https://", "src=", "<link", "@import"):
        assert external not in page                           # works with no internet (FR-UI-003)
    assert "CRITICAL" in page and "WARNING" in page           # severity as words, not only colour


def test_report_needs_a_scan(context):
    with pytest.raises(NotFoundError):
        build_report(context)


def test_report_command_writes_files(context, tmp_path, capsys):
    scan = saved_scan(context)
    assert main(["report", "--format", "html", "--out", str(tmp_path / "r.html")], context=context) == 0
    assert main(["report", "--format", "json", "--out", str(tmp_path / "r.json"),
                 "--scan", scan.scan_id.lower()], context=context) == 0
    assert (tmp_path / "r.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["scan"]["scan_id"] == scan.scan_id
    assert list(tmp_path.glob(".tmp-*")) == []                # no half-written leftovers
    assert main(["report", "--format", "json", "--out", str(tmp_path / "missing" / "r.json")],
                context=context) == ExitCode.FAILED


# -- scraper: parsing -----------------------------------------------------------------------

INDEX_HTML = """<html><body><h1>Device Manager Error Messages</h1><table>
<tr><th>Error code</th><th>Problem name</th></tr>
<tr><td>Code 10</td><td><a href="cm-prob-failed-start">CM_PROB_FAILED_START</a></td></tr>
<tr><td>Code 43</td><td><a href="/en-us/x/cm-prob-failed-post-start">CM_PROB_FAILED_POST_START</a></td></tr>
<tr><td>Code 99</td><td><a href="https://evil.example/steal">elsewhere</a></td></tr>
<tr><td>Not a code</td><td><a href="x">x</a></td></tr></table></body></html>"""

PAGE_43 = """<html><body><h1>Code 43 - CM_PROB_FAILED_POST_START</h1>
<h2>Error Code</h2><p>43</p>
<h3>Display Message</h3><p>"Windows has stopped this device because it has reported problems. (Code 43)"</p>
<h3>Recommended Resolution</h3><p>Uninstall and reinstall the device.</p></body></html>"""


def test_parse_index_keeps_same_host_links_only():
    links = parse_index(INDEX_HTML, "https://learn.microsoft.com/en-us/x/device-manager-error-messages")
    assert links == {10: "https://learn.microsoft.com/en-us/x/cm-prob-failed-start",
                     43: "https://learn.microsoft.com/en-us/x/cm-prob-failed-post-start"}


def test_parse_problem_page_takes_display_message():
    assert parse_problem_page(PAGE_43) == "Windows has stopped this device because it has reported problems."
    assert parse_problem_page("<h1>Code 1</h1><p>no display message heading</p>") is None


# -- scraper: real async HTTP against a local fake site ----------------------------------------

def _fake_site(codes: int, broken: set[int]):
    from aiohttp import web

    async def index(_request):
        rows = "".join(f'<tr><td>Code {c}</td><td><a href="/p/{c}">CM_{c}</a></td></tr>' for c in range(1, codes + 1))
        return web.Response(text=f"<table>{rows}</table>", content_type="text/html")

    async def page(request):
        code = int(request.match_info["code"])
        if code in broken:
            return web.Response(status=404)
        return web.Response(text=f'<h3>Display Message</h3><p>"Message number {code}. (Code {code})"</p>',
                            content_type="text/html")

    app = web.Application()
    app.add_routes([web.get("/index", index), web.get("/p/{code}", page)])
    return app


async def _run_against_site(codes, broken):
    from aiohttp import web
    runner = web.AppRunner(_fake_site(codes, broken))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        return await scraper.scrape(f"http://127.0.0.1:{port}/index", timeout_seconds=10)
    finally:
        await runner.cleanup()


def test_scrape_downloads_pages_concurrently_and_reports_failures():
    result = asyncio.run(_run_against_site(25, broken={7}))
    assert len(result.codes) == 24 and result.codes[3] == "Message number 3."
    assert len(result.problems) == 1
    assert result.problems[0].startswith("Code 7:") and "404" in result.problems[0]


def test_scrape_of_unreachable_site_raises():
    with pytest.raises(ScrapeError, match="index page"):
        asyncio.run(scraper.scrape("http://127.0.0.1:9/index", timeout_seconds=2))


# -- scraper: cache update (FR-KB-002/003) -------------------------------------------------------

def test_update_cache_merges_and_scans_use_it(tmp_path, monkeypatch):
    cache = tmp_path / "knowledge" / "device_error_codes.json"
    codes = {c: f"Microsoft text {c}." for c in range(1, MIN_CODES_TO_ACCEPT + 3)}

    async def fake_scrape(_url, _timeout):
        return ScrapeResult(codes=codes)

    monkeypatch.setattr(scraper, "scrape", fake_scrape)
    saved, problems = update_cache("https://learn.microsoft.com/x", 15, cache)
    assert saved == len(codes) and problems == []
    catalog = load_catalog(cache)
    assert catalog.meaning(10) == "Microsoft text 10."
    assert "firmware" in catalog.meaning(29)               # not scraped (1-22 only): bundled text kept


def test_too_few_codes_keep_the_existing_cache(tmp_path, monkeypatch):
    cache = tmp_path / "codes.json"
    cache.write_text('{"source": "old", "codes": {"10": "old text"}}')

    async def thin_scrape(_url, _timeout):
        return ScrapeResult(codes={10: "new"})

    monkeypatch.setattr(scraper, "scrape", thin_scrape)
    with pytest.raises(ScrapeError, match="kept"):
        update_cache("https://learn.microsoft.com/x", 15, cache)
    assert json.loads(cache.read_text())["source"] == "old"


def test_update_kb_command_reports_failure(context, monkeypatch, capsys):
    def failing(*_args):
        raise ScrapeError("offline")

    monkeypatch.setattr("smart_pc_diag.presentation.cli.update_cache", failing)
    assert main(["update-kb"], context=context) == ExitCode.FAILED
    out = capsys.readouterr()
    assert "nothing about this PC is sent" in out.out and "offline" in out.err


# -- API ----------------------------------------------------------------------------------------

@pytest.fixture
def api(tmp_path):
    db = tmp_path / "audit.db"
    config = load_config()
    seed = build_context(config, FakeSystemInfo(admin=True), database_path=db)
    saved_scan(seed)
    seed.close()
    server = ApiServer("127.0.0.1", 0, lambda: build_context(config, FakeSystemInfo(), database_path=db))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def call(url, method="GET", host=None):
    request = urllib.request.Request(url, method=method)
    if host:
        request.add_header("Host", host)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read().decode("utf-8")


def test_api_endpoints(api):
    status, _h, body = call(f"{api}/api/v1/health")
    assert status == 200 and json.loads(body)["read_only"] is True
    latest = json.loads(call(f"{api}/api/v1/scans/latest")[2])
    assert latest["summary"]["findings"] == 2
    assert json.loads(call(f"{api}/api/v1/scans/{latest['scan']['scan_id']}")[2])["scan"]["status"]
    critical = json.loads(call(f"{api}/api/v1/findings?severity=critical")[2])["findings"]
    assert [f["severity"] for f in critical] == ["Critical"]
    assert json.loads(call(f"{api}/api/v1/history?outcome=failed")[2]) == {"actions": []}
    status, headers, page = call(f"{api}/api/v1/report.html")
    assert status == 200 and headers["Content-Type"].startswith("text/html") and "&lt;script&gt;" in page


def test_api_is_read_only(api):
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        status, headers, _b = call(f"{api}/api/v1/scans/latest", method=method)
        assert status == 405 and headers["Allow"] == "GET"


def test_api_refuses_non_local_host_header(api):
    assert call(f"{api}/api/v1/health", host="attacker.example:8765")[0] == 403


def test_api_errors_are_json(api):
    assert call(f"{api}/api/v1/nope")[0] == 404
    assert call(f"{api}/api/v1/scans/S-0999")[0] == 404
    status, _h, body = call(f"{api}/api/v1/findings?severity=extreme")
    assert status == 400 and "severity" in json.loads(body)["error"]


@pytest.mark.parametrize("header,ok", [("127.0.0.1:8765", True), ("localhost", True), ("[::1]:8765", True),
                                       ("example.com", False), ("127.0.0.1.evil.com", False), (None, False)])
def test_host_header_check(header, ok):
    assert host_is_loopback(header) is ok


def test_api_server_refuses_non_loopback_address():
    from smart_pc_diag.common.errors import SmartPcDiagError
    with pytest.raises(SmartPcDiagError):
        ApiServer("0.0.0.0", 0, lambda: None)
