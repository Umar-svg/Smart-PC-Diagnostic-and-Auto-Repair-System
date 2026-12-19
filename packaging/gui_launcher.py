"""Entry point for SmartPCDiagGUI.exe (windowed, no console window)."""
import sys

from smart_pc_diag.presentation.gui.app import main

if __name__ == "__main__":
    sys.exit(main())
