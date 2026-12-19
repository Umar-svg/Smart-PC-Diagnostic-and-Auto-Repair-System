"""Plain-language meanings of Device Manager error codes (FR-SCN-006, NFR-USA-001).

Lookup order:
1. the cache written by ``update-kb`` in the data folder, if it is valid;
2. the copy bundled with the program.

Scans never use the network for this (FR-KB-002 in the v1.1 amendment).
A damaged cache is ignored rather than trusted (defensive programming).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

BUNDLED_PATH = Path(__file__).resolve().parent.parent / "data" / "device_error_codes.json"


@dataclass(frozen=True)
class ErrorCodeCatalog:
    codes: dict[int, str]
    source: str
    retrieved_at: str

    def meaning(self, code: int) -> str:
        return self.codes.get(code, f"Windows reports problem code {code}, which this tool "
                                    "does not have a description for.")


def parse_catalog(raw: object) -> ErrorCodeCatalog:
    """Validate the JSON structure; raise ValueError if it is unusable."""
    if not isinstance(raw, dict) or not isinstance(raw.get("codes"), dict):
        raise ValueError("expected an object with a 'codes' object")
    codes: dict[int, str] = {}
    for key, text in raw["codes"].items():
        number = int(key)
        if not 1 <= number <= 99 or not isinstance(text, str) or not text.strip():
            raise ValueError(f"bad entry for code {key!r}")
        codes[number] = text.strip()
    if not codes:
        raise ValueError("no codes")
    return ErrorCodeCatalog(codes, str(raw.get("source", "unknown")), str(raw.get("retrieved_at", "")))


def _read(path: Path) -> ErrorCodeCatalog:
    return parse_catalog(json.loads(path.read_text(encoding="utf-8")))


def load_catalog(cache_path: Path | None = None, bundled_path: Path = BUNDLED_PATH) -> ErrorCodeCatalog:
    if cache_path is not None and cache_path.exists():
        try:
            return _read(cache_path)
        except (OSError, ValueError) as exc:
            log.warning("Ignoring damaged error-code cache %s: %s", cache_path, exc)
    return _read(bundled_path)
