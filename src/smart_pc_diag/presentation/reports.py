"""Writing reports as JSON (FR-UI-002) and as a single offline HTML page (FR-UI-003).

The HTML page:
* is one file with its styles inside it: no scripts, fonts, images or links to
  the internet, so it opens in any browser without a connection;
* escapes every value with ``html.escape`` (event text and program names come
  from the system, so they are treated as untrusted);
* never relies on colour alone: every severity is also written as a word
  (SRS 5.1), and text colours meet the 4.5:1 contrast ratio (NFR-USA-004).

Files are written with ``common.files.write_atomically`` (temporary name, then
rename), so a crash can never leave a half-written report behind.
"""
from __future__ import annotations

import html
import json
from typing import Any

from ..common.files import write_atomically  # noqa: F401  (re-exported for the CLI)
from ..common.timeutil import to_local_display

_CSS = """
body{font-family:Segoe UI,Arial,sans-serif;margin:2rem auto;max-width:960px;color:#1a1a1a;line-height:1.45}
h1{font-size:1.6rem;margin-bottom:.2rem} h2{font-size:1.2rem;margin-top:2rem;border-bottom:1px solid #ccc}
.meta{color:#444} table{border-collapse:collapse;width:100%;margin:.5rem 0}
th,td{border:1px solid #bbb;padding:.35rem .5rem;text-align:left;vertical-align:top}
th{background:#f0f0f0} .finding{border:1px solid #bbb;border-left-width:8px;padding:.6rem 1rem;margin:1rem 0}
.Critical{border-left-color:#a4000f} .Warning{border-left-color:#8a5a00} .Info{border-left-color:#1f4e8c}
.sev{font-weight:bold} .Critical .sev{color:#a4000f} .Warning .sev{color:#7a4f00} .Info .sev{color:#1f4e8c}
.small{font-size:.9rem;color:#333} code{background:#f3f3f3;padding:0 .2rem}
@media print{body{margin:0} .finding{break-inside:avoid}}
"""


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _when(stamp: str | None) -> str:
    return to_local_display(stamp) if stamp else "-"


def render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, ensure_ascii=False)


def render_html(report: dict[str, Any]) -> str:
    scan, summary = report["scan"], report["summary"]
    parts = [
        "<!DOCTYPE html>", '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>PC diagnostic report {_e(scan['scan_id'])}</title><style>{_CSS}</style></head><body>",
        "<h1>Smart PC Diagnostic report</h1>",
        f'<p class="meta">Computer <strong>{_e(report["computer"]["name"])}</strong> '
        f'({_e(report["computer"]["windows"])}) &middot; scan {_e(scan["scan_id"])} &middot; '
        f'{_e(_when(scan["started_at"]))} to {_e(_when(scan["finished_at"]))} (local time) &middot; '
        f'status <strong>{_e(scan["status"])}</strong></p>',
        "<h2>Summary</h2><table><tr><th>Findings</th><th>Critical</th><th>Warning</th><th>Info</th>"
        "<th>With an automatic fix</th></tr>",
        f"<tr><td>{summary['findings']}</td><td>{summary['critical']}</td><td>{summary['warning']}</td>"
        f"<td>{summary['info']}</td><td>{summary['fixable']}</td></tr></table>",
        "<h2>Categories scanned</h2><table><tr><th>Category</th><th>Result</th></tr>",
    ]
    for result in scan["category_results"]:
        state = "complete" if result["complete"] else f"incomplete: {result['reason']}"
        parts.append(f"<tr><td>{_e(result['category'])}</td><td>{_e(state)}</td></tr>")
    parts.append("</table><h2>Findings, most serious first</h2>")
    if not report["findings"]:
        parts.append("<p>No problems were found in the scanned categories.</p>")
    for finding in report["findings"]:
        severity = finding["severity"] if finding["severity"] in ("Critical", "Warning", "Info") else "Info"
        parts.append(f'<div class="finding {severity}">')
        parts.append(f'<p><span class="sev">{_e(severity.upper())}</span> &middot; '
                     f'{_e(finding["finding_id"])} &middot; {_e(finding["category"])}</p>'
                     f'<h3>{_e(finding["title"])}</h3>')
        parts.append(f"<p>{_e(finding['explanation'])}</p>")
        parts.append(f'<p><strong>Recommended action:</strong> {_e(finding["recommended_action"])}</p>')
        if finding["rule_id"]:
            parts.append(f'<p class="small">Combined evidence from several categories (rule '
                         f'{_e(finding["rule_id"])}).</p>')
        parts.append('<table class="small"><tr><th>When (local)</th><th>Source</th><th>Evidence</th></tr>')
        for item in finding["evidence"]:
            parts.append(f"<tr><td>{_e(_when(item['observed_at']))}</td><td>{_e(item['source'])}</td>"
                         f"<td>{_e(item['detail'])}</td></tr>")
        parts.append("</table></div>")
    parts.append(f'<p class="small">Generated {_e(_when(report["generated_at"]))} by '
                 f'{_e(report["tool"]["name"])} {_e(report["tool"]["version"])}. This report was created '
                 "on this PC and has not been sent anywhere.</p></body></html>")
    return "\n".join(parts)
