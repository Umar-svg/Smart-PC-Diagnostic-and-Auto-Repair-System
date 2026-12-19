"""Path helpers shared by the disk collector and the temp-file fix."""
from __future__ import annotations

import os
import re
from collections.abc import Iterable

_PERCENT_VAR = re.compile(r"%([^%]+)%")


def expand_percent_vars(text: str) -> str | None:
    """Expand Windows-style %VARIABLES%; None if one of them is not set."""
    missing = False

    def replace(match: re.Match[str]) -> str:
        nonlocal missing
        value = os.environ.get(match.group(1))
        if value is None:
            missing = True
            return ""
        return value

    expanded = _PERCENT_VAR.sub(replace, text)
    return None if missing else expanded


def expand_folders(folders: Iterable[str]) -> list[str]:
    """Expand %VARIABLES%; drop entries whose variable is unset or that are not folders."""
    expanded = []
    for folder in folders:
        path = expand_percent_vars(folder)
        if path and os.path.isdir(path):
            expanded.append(os.path.normpath(path))
    return sorted(set(expanded))


def drive_of(path: str) -> str:
    """'C:\\Users\\x' -> 'C:' (empty string on systems without drive letters)."""
    return os.path.splitdrive(path)[0].upper()
