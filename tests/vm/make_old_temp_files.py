"""Create test files in %TEMP% that look three days old (safe anywhere).

Used to demonstrate FIX-DSK-01 and NFR-REL-001 with files you made yourself:
    python tests\\vm\\make_old_temp_files.py          creates %TEMP%\\spd-test with 200 files (about 100 MB)
    python tests\\vm\\make_old_temp_files.py 50       creates 50 files instead

Delete the folder %TEMP%\\spd-test when you are done.
"""
import os
import sys
import time
from pathlib import Path

count = int(sys.argv[1]) if len(sys.argv) > 1 else 200
folder = Path(os.environ.get("TEMP", "/tmp")) / "spd-test"
three_days_ago = time.time() - 3 * 24 * 3600
for index in range(count):
    path = folder / f"sub{index % 5}" / f"file{index:04d}.tmp"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(512 * 1024))
    os.utime(path, (three_days_ago, three_days_ago))
print(f"Created {count} files ({count * 0.5:.0f} MB) in {folder}, dated three days ago.")
