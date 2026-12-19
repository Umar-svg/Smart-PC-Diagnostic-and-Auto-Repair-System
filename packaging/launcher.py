"""Entry point for the Windows executable built with PyInstaller.

``SmartPCDiag.exe scan`` behaves exactly like ``python -m smart_pc_diag scan``.
"""
import sys

from smart_pc_diag.presentation.cli import main

if __name__ == "__main__":
    sys.exit(main())
