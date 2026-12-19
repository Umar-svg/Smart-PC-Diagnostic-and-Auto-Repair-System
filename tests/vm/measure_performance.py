"""Time scans and measure the tool's own CPU and memory use (read-only; safe anywhere).

Checks, on the machine it runs on:
* NFR-PER-001  full scan within 60 s        (90th percentile of 10 runs = 9th fastest)
* NFR-PER-002  single-category scan within 15 s
* NFR-PER-003  average CPU below 20 % of total, memory below 200 MB while scanning

    python tests\\vm\\measure_performance.py            10 full scans + 10 single-category scans
    python tests\\vm\\measure_performance.py 3          3 runs each (quick check)

The SRS reference machine is a 4-core, 8 GB Windows 11 VM (Table 6).
"""
from __future__ import annotations

import math
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]


def run_once(args: list[str]) -> tuple[float, float, float]:
    """Wall time (s), average CPU (% of total), peak memory (MB) of one scan."""
    started = time.perf_counter()
    child = subprocess.Popen([sys.executable, "-m", "smart_pc_diag", "scan", *args], cwd=ROOT,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(child.pid)
    cpu_samples, peak_mb = [], 0.0
    proc.cpu_percent(None)
    while child.poll() is None:
        time.sleep(0.5)
        try:
            cpu_samples.append(proc.cpu_percent(None) / psutil.cpu_count())
            peak_mb = max(peak_mb, proc.memory_info().rss / 1024 ** 2)
        except psutil.NoSuchProcess:
            break
    elapsed = time.perf_counter() - started
    return elapsed, (sum(cpu_samples) / len(cpu_samples) if cpu_samples else 0.0), peak_mb


def p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.9 * len(ordered)) - 1)]


def report(name: str, runs: list[tuple[float, float, float]], limit_s: float) -> bool:
    times = [r[0] for r in runs]
    cpu = max(r[1] for r in runs)
    memory = max(r[2] for r in runs)
    ok_time, ok_cpu, ok_mem = p90(times) <= limit_s, cpu < 20, memory < 200
    print(f"{name}: 90th percentile {p90(times):.1f} s (limit {limit_s:.0f} s) {'PASS' if ok_time else 'FAIL'}; "
          f"worst average CPU {cpu:.1f} % {'PASS' if ok_cpu else 'FAIL'}; "
          f"peak memory {memory:.0f} MB {'PASS' if ok_mem else 'FAIL'}")
    return ok_time and ok_cpu and ok_mem


def main() -> int:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    print(f"Machine: {psutil.cpu_count()} logical CPUs, {psutil.virtual_memory().total / 1024 ** 3:.1f} GB RAM")
    full = [run_once([]) for _ in range(count)]
    single = [run_once(["--category", "network"]) for _ in range(count)]
    ok = report("Full scan (NFR-PER-001/003)", full, 60) & report("Network only (NFR-PER-002)", single, 15)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
