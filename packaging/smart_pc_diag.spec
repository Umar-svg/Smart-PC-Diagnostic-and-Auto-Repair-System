# PyInstaller build recipe (run through packaging\build_exe.ps1 or build_exe.bat).
#
# Builds two one-file programs from the same code:
#   SmartPCDiag.exe     console program, the command line (SRS 5.1). No Qt inside, so it stays small.
#   SmartPCDiagGUI.exe  windowed program, the PySide6 graphical interface.
#
# Both run "as invoker", NOT forced to administrator: standard users must be
# able to scan, view history and make reports (FR-AUT-001). For fixes that need
# it, right-click the program and choose "Run as administrator".
# The JSON configuration, rules and error-code files are bundled inside, so
# they are read from the program itself (NFR-SEC-004).
# UPX compression is off: packed executables trigger antivirus false alarms.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

datas = [(os.path.join(SRC, "smart_pc_diag", "data", "*.json"), os.path.join("smart_pc_diag", "data"))]
windows_com = ["win32com.client", "pythoncom", "pywintypes"]     # WMI and COM through pywin32
not_needed = ["tkinter", "pytest", "pcdoctor", "matplotlib", "numpy"]
# Qt modules the GUI does not use (keeps the GUI .exe much smaller).
unused_qt = ["PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
             "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSql", "PySide6.QtTest",
             "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtDBus", "PySide6.QtConcurrent",
             "PySide6.QtXml", "PySide6.QtPrintSupport", "PySide6.QtDesigner", "PySide6.QtHelp",
             "PySide6.QtUiTools", "PySide6.QtSvgWidgets"]
core_modules = [m for m in collect_submodules("smart_pc_diag") if ".presentation.gui" not in m]
gui_modules = collect_submodules("smart_pc_diag")

cli = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[SRC],
    hiddenimports=core_modules + windows_com,
    datas=datas,
    excludes=not_needed + ["PySide6", "shiboken6"],
    noarchive=False,
)
gui = Analysis(
    [os.path.join(SPECPATH, "gui_launcher.py")],
    pathex=[SRC],
    hiddenimports=gui_modules + windows_com + ["PySide6.QtSvg"],
    datas=datas,
    excludes=not_needed + unused_qt,
    noarchive=False,
)

cli_exe = EXE(
    PYZ(cli.pure), cli.scripts, cli.binaries, cli.datas, [],
    name="SmartPCDiag", console=True, upx=False, uac_admin=False,
    version=os.path.join(SPECPATH, "version_info.txt"),
)
gui_exe = EXE(
    PYZ(gui.pure), gui.scripts, gui.binaries, gui.datas, [],
    name="SmartPCDiagGUI", console=False, upx=False, uac_admin=False,
    version=os.path.join(SPECPATH, "version_info.txt"),
)
