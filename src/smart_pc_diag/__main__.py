"""Allows ``python -m smart_pc_diag`` (SRS section 5.1)."""
import sys

from smart_pc_diag.presentation.cli import main

if __name__ == "__main__":
    sys.exit(main())
