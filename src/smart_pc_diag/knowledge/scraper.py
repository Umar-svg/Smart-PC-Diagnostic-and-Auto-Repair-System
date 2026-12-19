"""``update-kb``: download Device Manager error messages from Microsoft Learn.

How it works (FR-KB-001 in the v1.1 amendment):
1. Download the index page, a table of "Code N" rows, each linking to a page
   for that problem.
2. Download all linked pages **at the same time** with ``aiohttp`` (a small
   pool of six connections, so the site is not hammered).
3. From each page take the text under its "Display Message" heading, which is
   exactly what Device Manager shows, for example
   "Windows has stopped this device because it has reported problems. (Code 43)".
4. Save the codes and messages to a JSON cache in the data folder.

Privacy and safety (NFR-SEC-001):
* Only plain GET requests for public pages; nothing about this PC is sent.
* Only links on the same host as the index page are followed.
* Every request has a timeout and a size limit.
* If too few codes are found (the page layout changed, the PC is offline...)
  the existing cache is left untouched (FR-KB-003).
* Scans never call this; they read the cache or the bundled copy.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .. import __version__
from ..common.errors import SmartPcDiagError
from ..common.files import write_atomically
from ..common.timeutil import utc_now_iso
from .error_codes import BUNDLED_PATH, parse_catalog

log = logging.getLogger(__name__)

MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PARALLEL_REQUESTS = 6
MIN_CODES_TO_ACCEPT = 20          # fewer than this means the page did not parse as expected
_CODE_CELL = re.compile(r"^\s*Code\s+(\d{1,2})\s*$", re.IGNORECASE)
_TRAILING_CODE = re.compile(r"\s*\(Code\s+\d+\)\s*$", re.IGNORECASE)


class ScrapeError(SmartPcDiagError):
    pass


@dataclass
class ScrapeResult:
    codes: dict[int, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Parsing (pure functions, tested with saved HTML)
# ---------------------------------------------------------------------------

def parse_index(page_html: str, base_url: str) -> dict[int, str]:
    """Code number -> absolute URL of its page, from the index table."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page_html, "html.parser")
    host = urlparse(base_url).netloc
    links: dict[int, str] = {}
    for row in soup.find_all("tr"):
        cells = row.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        match = _CODE_CELL.match(cells[0].get_text(" ", strip=True))
        anchor = cells[1].find("a", href=True)
        if not match or anchor is None:
            continue
        url = urljoin(base_url, anchor["href"])
        if urlparse(url).netloc == host:          # never follow links to other sites
            links[int(match.group(1))] = url
    return links


def parse_problem_page(page_html: str) -> str | None:
    """The text under the "Display Message" heading, without quotes and "(Code N)"."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(page_html, "html.parser")
    for heading in soup.find_all(["h2", "h3", "h4"]):
        if heading.get_text(" ", strip=True).lower() != "display message":
            continue
        for sibling in heading.find_next_siblings():
            if sibling.name in ("h1", "h2", "h3", "h4"):
                break
            text = " ".join(sibling.get_text(" ", strip=True).split())
            if text:
                text = _TRAILING_CODE.sub("", text.strip().strip('"“”').strip())
                return text if 5 <= len(text) <= 400 else None
    return None


# ---------------------------------------------------------------------------
# Downloading (async)
# ---------------------------------------------------------------------------

async def _fetch(session, url: str) -> str:
    async with session.get(url, allow_redirects=True) as response:
        if response.status != 200:
            raise ScrapeError(f"{url} answered HTTP {response.status}")
        if "html" not in response.headers.get("Content-Type", "html"):
            raise ScrapeError(f"{url} did not return a web page")
        body = await response.content.read(MAX_PAGE_BYTES + 1)
        if len(body) > MAX_PAGE_BYTES:
            raise ScrapeError(f"{url} is larger than {MAX_PAGE_BYTES // 1024} KB")
        return body.decode(response.charset or "utf-8", errors="replace")


async def scrape(index_url: str, timeout_seconds: float) -> ScrapeResult:
    import aiohttp
    result = ScrapeResult()
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    headers = {"User-Agent": f"SmartPCDiag/{__version__} (offline error-code cache; no PC data sent)"}
    limit = asyncio.Semaphore(MAX_PARALLEL_REQUESTS)

    # trust_env: use the proxy settings of the PC (HTTPS_PROXY), e.g. on a university network.
    async with aiohttp.ClientSession(timeout=timeout, headers=headers, trust_env=True) as session:
        try:
            links = parse_index(await _fetch(session, index_url), index_url)
        except (aiohttp.ClientError, asyncio.TimeoutError, ScrapeError) as exc:
            raise ScrapeError(f"The index page could not be downloaded: {exc}") from exc
        if not links:
            raise ScrapeError("The index page did not contain the expected table of codes.")

        async def one(code: int, url: str) -> None:
            async with limit:
                try:
                    message = parse_problem_page(await _fetch(session, url))
                except (aiohttp.ClientError, asyncio.TimeoutError, ScrapeError) as exc:
                    result.problems.append(f"Code {code}: {exc}")
                    return
            if message is None:
                result.problems.append(f"Code {code}: no 'Display Message' found")
            else:
                result.codes[code] = message

        await asyncio.gather(*(one(code, url) for code, url in sorted(links.items())))
    return result


# ---------------------------------------------------------------------------
# Updating the cache
# ---------------------------------------------------------------------------

def merge_with_bundled(scraped: dict[int, str], bundled_path: Path = BUNDLED_PATH) -> dict[str, str]:
    """Start from the bundled meanings and replace those Microsoft provided."""
    bundled = parse_catalog(json.loads(bundled_path.read_text(encoding="utf-8")))
    merged = {str(code): text for code, text in bundled.codes.items()}
    merged.update({str(code): text for code, text in scraped.items()})
    return dict(sorted(merged.items(), key=lambda item: int(item[0])))


def update_cache(index_url: str, timeout_seconds: float, cache_path: Path) -> tuple[int, list[str]]:
    """Run the scraper and replace the cache. Returns (codes saved, problems).

    Raises ScrapeError, leaving any existing cache as it was, when the result
    looks wrong.
    """
    result = asyncio.run(scrape(index_url, timeout_seconds))
    if len(result.codes) < MIN_CODES_TO_ACCEPT:
        raise ScrapeError(f"Only {len(result.codes)} codes could be read (at least {MIN_CODES_TO_ACCEPT} "
                          "expected), so the existing descriptions were kept.")
    document = {"source": index_url, "retrieved_at": utc_now_iso(),
                "note": "Display messages from Microsoft Learn, merged over the bundled descriptions.",
                "codes": merge_with_bundled(result.codes)}
    parse_catalog(document)                       # validate before saving
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(cache_path, json.dumps(document, indent=2, ensure_ascii=False))
    return len(result.codes), result.problems
