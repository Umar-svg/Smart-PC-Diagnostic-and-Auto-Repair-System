"""The interface every collector implements, and a helper to run blocking calls.

Collectors are ``async``. Most Windows APIs they call are blocking, so they
are run in a worker thread with ``asyncio.to_thread``; that lets the four
categories, and the individual network checks, run at the same time.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Protocol, TypeVar

from ..common.models import Category
from .models import CollectionResult

T = TypeVar("T")


class Collector(Protocol):
    category: Category

    async def collect(self) -> CollectionResult:
        """Gather data for this category. Must never change the system (FR-SCN-014)."""
        ...


async def in_thread(function: Callable[..., T], *args: object) -> T:
    """Run a blocking function without blocking the event loop."""
    return await asyncio.to_thread(function, *args)
