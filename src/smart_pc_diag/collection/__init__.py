"""Data collection layer: disk, driver, process and network collectors (Phase 2).

Collectors run concurrently with asyncio; blocking WMI and psutil calls are
moved to worker threads with asyncio.to_thread.
"""
