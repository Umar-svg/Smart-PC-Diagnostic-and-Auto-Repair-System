# Smart PC Diagnostic & Auto-Repair System

A Python tool for Windows 10 and 11 that scans a PC for problems in four areas (disk health, drivers, unresponsive or heavy processes, and network configuration), explains them in plain language, and fixes the ones it safely can, but only after you confirm each fix. Every fix saves the state it is about to change, checks that it worked, rolls itself back if it did not, and can be undone later. A local audit log remembers what was changed and stops the tool from retrying fixes that already failed.

Semester project for **Software Construction and Development**, Institute of Management Sciences, Peshawar.
Instructor: Engr. Muhammad Umer Haroon

> The software is provided as-is, without warranty. Fixes change system settings only with your confirmation.

**Demo video (about 3 minutes):** [watch on Google Drive](https://drive.google.com/file/d/17YhxfYEc4AYXVlC_Tao9a_uRIrX-K_AB/view?usp=drive_link)

## Developer

| Name | GitHub | Responsibility |
|------|--------|----------------|
| Umer Daraz | [@Umar-svg](https://github.com/Umar-svg) | All of the project: requirements and SRS, architecture, repair engine, audit log, collectors, rule engine, fixes, CLI, API, GUI, tests, packaging and CI |

## Current status

**Version:** `0.8.1` (all 8 phases built; 442 automated tests pass; VM test runs pending). See [`docs/implementation-plan.md`](docs/implementation-plan.md) for the full plan and requirement checklist.

- [x] Requirements: SRS v1.0, plus proposed v1.1 changes in [`docs/srs-amendments.md`](docs/srs-amendments.md)
- [x] Phase 1: package, configuration, data model, SQLite audit log, CLI entry point
- [x] Phase 2: disk, driver, process and network collectors (async), `scan` command
- [x] Phase 3: findings with severity and fixes, JSON correlation rules, ranking
- [x] Phase 4: repair engine (Command pattern): `fix` with dry-run, confirmation, snapshot, verify, automatic rollback; `undo`
- [x] Phase 5: crash recovery, failed-fix protection in scans, retention clean-up, administrator purge
- [x] Phase 6: JSON and offline HTML reports, `update-kb` scraper (async), local read-only API
- [x] Phase 7: Windows `.exe` build, CI on Windows, VM test plan and scripts, performance tests, [requirement traceability](docs/traceability.md)
- [x] Phase 8: desktop GUI (PySide6): dashboard, scan, findings, repair center, history, reports, settings
- [x] v0.8.1: standard users can write the audit log after an administrator run; submission packaging
- [ ] Scripted test run in a Windows virtual machine ([`docs/vm-test-plan.md`](docs/vm-test-plan.md))

## Quick start

1. Get the program. If you have the submission ZIP, extract it to any folder (for example `C:\SmartPCDiag`); the ready-made exe files are in its `dist` folder. From GitHub, either build them yourself by double-clicking `packaging\build_exe.bat` (needs Python 3.11+), or run from source (see [Installing from source](#installing-from-source)).
2. Double-click **`dist\SmartPCDiagGUI.exe`**. No Python is needed to run the exe.
3. On the Dashboard, press **Quick scan**. Scanning only reads information; nothing on the PC changes.
4. Open **Diagnostic Findings** to read each problem with its evidence, or **Repair Center** to preview a fix. A fix runs only after you confirm it, and every applied fix can be undone.

For fixes that need administrator rights (drivers, network settings, disk health), right-click `SmartPCDiagGUI.exe` and choose **Run as administrator**. If Windows SmartScreen warns about an unknown publisher, choose **More info**, then **Run anyway** (the exe is not code-signed).

To run from the Python source instead, see [Installing from source](#installing-from-source).

## System requirements

| | Minimum |
|---|---|
| Operating system | Windows 10 22H2 or Windows 11, 64-bit |
| For the .exe files | nothing else |
| For running from source | Python 3.11 or newer (3.12 or 3.13 recommended), pip |
| Disk space | about 150 MB for the source with a virtual environment; 60 MB for the two exe files |
| Rights | a standard account can scan; most fixes need an administrator account |
| Internet | not needed. Only the optional `update-kb` command downloads anything |

The code also installs and its tests run on Linux and macOS, but scanning and fixing work only on Windows. On other systems every category is reported as "incomplete" instead of failing.

## How it works

The code is split into layers so each part can be built and tested on its own (SRS Figure 2):

1. **Presentation**: the command-line interface, the desktop GUI and a local read-only API. All three call the same application layer, so they always behave the same.
2. **Application**: coordinates scans, asks for confirmation, runs one fix at a time.
3. **Diagnosis**: turns raw data into ranked findings and links related evidence across categories using rules from a JSON file.
4. **Remediation**: each fix is a command object with `execute`, `verify` and `undo`, plus a saved snapshot.
5. **Data collection**: reads the system through WMI, the Event Log, Win32 APIs and psutil, without changing anything.
6. **Logging**: a local SQLite database (WAL mode) with an append-only audit journal.

## Repository layout

```
src/smart_pc_diag/
├── __main__.py        python -m smart_pc_diag
├── config.py          settings, validated on load
├── data/              default_config.json, rules.json, device_error_codes.json
├── common/            data model, errors, time helpers
├── presentation/      cli.py, reports.py (JSON/HTML), api_server.py (local read-only API),
│                      gui/ (PySide6 desktop interface: pages, components, workers, theme)
├── application/       start-up context, scan coordinator, fix invoker, operation lock, history
├── audit/             SQLite database, audit journal, scans, actions
├── collection/        disk, driver, process, network collectors (async), DNS probe
├── knowledge/         Device Manager error-code meanings, async scraper for update-kb
├── windows/           adapters: WMI, Event Log, ICMP, hung windows, registry, psutil,
│                      network/device/driver/process control, restore points
├── diagnosis/         finding builder, rules loader, correlation engine, ranking
├── remediation/       fix commands (Command pattern), registry, the eight fixes
tests/unit/            unit tests, run on any OS
tests/gui/             GUI tests, run without a screen (skipped if PySide6 is missing)
tests/vm/              VM test helpers (not run by pytest)
packaging/             PyInstaller recipe and build script for SmartPCDiag.exe and SmartPCDiagGUI.exe
scripts/               helper scripts (admin scan, GUI screenshots for review)
.github/workflows/     CI on Windows: style, tests, scan, exe build (copy of packaging/ci.yml)
docs/                  SRS, proposal, implementation plan, traceability, VM test plan, SRS amendments
dist/                  SmartPCDiag.exe (command line) and SmartPCDiagGUI.exe (window), with SHA-256 hashes
src/pcdoctor/          Milestone 1 prototype, kept for reference only (not packaged or used)
pyproject.toml         package metadata and dependencies (pip reads this)
requirements.txt       the same runtime dependencies as a plain list
```

There are no image or icon files to ship: the GUI draws its own line icons as SVG and paints its charts with Qt.

## Installing from source

Requires Python 3.11 or newer. Check with `python --version` in a Command Prompt.

1. Extract the ZIP (or `git clone https://github.com/Umar-svg/Smart-PC-Diagnostic-and-Auto-Repair-System.git`) and open a Command Prompt in that folder.
2. Create and activate a virtual environment:

   ```
   python -m venv .venv
   .venv\Scripts\activate
   ```

3. Install the program with its dependencies. Pick one:

   ```
   pip install -e .[gui]        # program + desktop interface (PySide6)
   pip install -e .[dev]        # the same, plus pytest, coverage and flake8 for development
   pip install -r requirements.txt && pip install -e .   # same result as .[gui], using the plain list
   ```

4. Start it:

   ```
   python -m smart_pc_diag gui          # desktop interface
   python -m smart_pc_diag scan         # command line, read-only scan
   ```

### Dependencies

| Package | Used for |
|---|---|
| psutil | process, CPU, memory and drive readings |
| pywin32 | WMI queries and Windows APIs (installed only on Windows) |
| aiohttp, beautifulsoup4 | the optional `update-kb` scraper |
| PySide6-Essentials | the desktop interface (optional; the command line works without it) |
| pytest, pytest-cov, flake8 | tests and style checks (development only) |
| pyinstaller | building the .exe files (build only) |

Everything else (`sqlite3`, `asyncio`, `ctypes`, `http.server`, `json`, `argparse`) is in the Python standard library. Exact versions used for the release build are pinned in `packaging/requirements-lock.txt`.

## Database setup

There is nothing to install or configure. The audit log is a single SQLite file that the program creates on its first run:

```
C:\ProgramData\SmartPCDiag\audit.db        scans, findings, evidence, fixes, undo snapshots, audit journal
C:\ProgramData\SmartPCDiag\quarantine\     temp files moved aside by the disk clean-up fix (admin only)
C:\ProgramData\SmartPCDiag\knowledge\      error messages downloaded by update-kb (optional)
```

On start-up the program creates the tables if they are missing, upgrades an older file in place (schema version in `PRAGMA user_version`), and switches SQLite to WAL mode so a crash cannot corrupt it. When it runs as administrator it also lets standard users write `audit.db`, so their scans are recorded too; the quarantine folder stays administrator-only. The settings file `src/smart_pc_diag/data/default_config.json` (bundled inside the exe) sets thresholds, retention times and the data folder.

To start with an empty history, close the program and delete the `C:\ProgramData\SmartPCDiag` folder; it is recreated on the next run. To keep test data away from the real folder, set `SMART_PC_DIAG_HOME` first (see below).

## The desktop interface (GUI)

```
pip install -e .[gui]          # once: adds PySide6 (already included in .[dev])
python -m smart_pc_diag gui
```

Or double-click `SmartPCDiagGUI.exe` (see below). The window has seven pages:

| Page | What it shows |
|---|---|
| Dashboard | health score from the latest scan (with its formula), issues by category, pending repairs, live CPU, memory, drive and temperature readings, Quick scan and Full scan buttons |
| System Scan | quick or full scan, progress per category, elapsed time, findings count, cancel at any time |
| Diagnostic Findings | every finding with search, filters (severity, category, status, scan), sorting and a detail panel with evidence and the recommended action |
| Repair Center | available fixes with risk level, preview, apply; applied fixes to undo; recent activity |
| Scan History | earlier scans with type, status, findings and duration; the full repair log with filters |
| Reports | summary, issues and repairs of any scan; export as HTML or JSON, or open in the browser |
| Settings | theme (dark/light), default scan, live-reading interval, notifications, repair confirmation options, database information, About |

Scans and repairs run in background threads, so the window never freezes. A fix is never applied without a confirmation dialog that shows exactly what will change; high-risk (driver) fixes also need a tick box and, by default, the fix ID typed in. There is no setting that turns confirmation off. Keyboard: Tab, arrow keys, Space and Enter work everywhere; Ctrl+1 to Ctrl+7 open the pages.

Some numbers can be missing on purpose: Windows reports temperature only on some PCs (otherwise "Not available"), and disk SMART health needs administrator rights. Nothing is estimated. Start-up apps, Windows services and a full hardware inventory are not scanned (outside the SRS scope).

## Running it (command line)

```
python -m smart_pc_diag --help
python -m smart_pc_diag scan
python -m smart_pc_diag scan --category network,disk
python -m smart_pc_diag scan --details        # also show the raw data per category
python -m smart_pc_diag history
python -m smart_pc_diag history --outcome failed --since 2026-10-01
```

`scan` is read-only: it collects disk, driver, process and network data (all four at the same time, about 10–15 seconds because CPU use is averaged over 10 seconds), turns it into findings ranked by severity, and records the scan. Each finding shows its evidence and the fix that applies, or "report only". Exit code 0 means no Warning or Critical findings, 1 means there are some. Run it from an administrator terminal to include disk health (SMART); as a standard user that part is reported as incomplete. To run it as administrator without typing anything, right-click `scripts\run_scan_admin.bat` and choose "Run as administrator"; the output is saved to `scripts\scan_output.txt`.

Cross-category rules live in `src/smart_pc_diag/data/rules.json`; adding a rule needs no code change.

### Fixing and undoing

```
python -m smart_pc_diag fix F-0007 --dry-run    # show exactly what would change; changes nothing
python -m smart_pc_diag fix F-0007              # asks before changing anything
python -m smart_pc_diag undo A-0012             # put back what the fix changed
```

Every fix shows what it will change, its class (reversible or best-effort) and how to undo it, then asks. It saves the current state first, checks its own result afterwards, and undoes itself automatically if the check fails. Driver fixes create a Windows restore point first and are cancelled if that is not possible. Only one fix or undo runs at a time. A fix that failed on the same item in the last 30 days is not offered again unless you add `--force`.

If the program is closed or the PC loses power in the middle of a fix, the next time you run any command it offers to undo that fix.

> **Try real fixes only inside a Windows virtual machine with a snapshot.** `--dry-run` is safe anywhere.

### History and housekeeping

```
python -m smart_pc_diag history --outcome failed --since 2026-10-01
python -m smart_pc_diag purge --before 2026-01-01     # administrators only, asks first
```

Saved states for undo are kept for 30 days and quarantined temp files for 14 days (configurable from 1 to 90); after that they are removed automatically the next time the program starts. Only the latest 50 scans are kept. Audit entries are never edited, and are removed only by an administrator's purge, which is itself logged.

### Reports, error-code update and local API

```
python -m smart_pc_diag report --format html --out report.html     # one offline page, open in any browser
python -m smart_pc_diag report --format json --out report.json
python -m smart_pc_diag update-kb       # optional: download Device Manager error messages from Microsoft
python -m smart_pc_diag serve           # read-only JSON API at http://127.0.0.1:8765/api/v1/health
```

`update-kb` is the only command that uses the internet beyond the gateway and DNS tests; it downloads public Microsoft Learn pages and sends nothing about the PC. Scans never need it: they use the downloaded messages if present, or the descriptions bundled with the program.

`serve` answers only requests from this PC, only GET, and has no way to change anything. Endpoints: `/api/v1/health`, `/api/v1/scans/latest`, `/api/v1/scans/S-0004`, `/api/v1/findings?severity=Warning`, `/api/v1/history?outcome=failed`, `/api/v1/report`, `/api/v1/report.html`.

Data (audit log, snapshots, quarantine) is stored in `%ProgramData%\SmartPCDiag`. For development you can point it elsewhere:

```
set SMART_PC_DIAG_HOME=%CD%\.devdata
```

## The Windows program (.exe)

Two programs run on 64-bit Windows 10 22H2 and Windows 11 without Python installed:

- `SmartPCDiagGUI.exe`: the desktop interface. Double-click it; for fixes that need administrator rights, right-click it and choose "Run as administrator".
- `SmartPCDiag.exe`: the command line, with the same commands (`SmartPCDiag.exe scan`, `SmartPCDiag.exe fix F-0007 --dry-run`, ...). For fixes, start it from a terminal opened with "Run as administrator".

Two ways to get it:
- **Build it yourself** (needs Python 3.11+): double-click `packaging\build_exe.bat`. The results are `dist\SmartPCDiag.exe` and `dist\SmartPCDiagGUI.exe`, each with its SHA-256 hash next to it.
- **From GitHub**: every push runs the CI workflow on a Windows machine; open the run under the Actions tab and download the `SmartPCDiag-exe` artifact.

Windows SmartScreen may warn the first time because the exe is not code-signed (open issue OI-04); choose "More info" > "Run anyway".

## Tests and style checks

```
python -m pytest
python -m pytest --cov=smart_pc_diag --cov-report=term-missing
python -m flake8
```

Unit tests replace every Windows call with a fake, so they run on any OS. GUI tests in `tests/gui` run without a screen (Qt's "offscreen" mode) and drive the real window: navigation, scanning and cancelling, applying and undoing a fix through the confirmation dialog, filters, exports, settings, keyboard access and colour contrast. To look at every page without a real scan, `python scripts/gui_screenshots.py screenshots` saves PNG files using sample data in a temporary folder. Coverage below 70 % fails the run. Real fixes are tested only inside a Windows virtual machine with a snapshot, never on your own PC: follow [`docs/vm-test-plan.md`](docs/vm-test-plan.md), which uses the helper scripts in `tests/vm/` (state snapshot and compare, a hung test window, old temp files, performance timing).

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| "Audit log unavailable" in the top bar, or "attempt to write a readonly database" | The log was created by an administrator run with an older version. Right-click `SmartPCDiagGUI.exe`, choose **Run as administrator** once, close it, and start it normally again. Scans still work meanwhile, but they are not saved and fixes are disabled. |
| SmartScreen: "Windows protected your PC" | The exe is not code-signed. Choose **More info**, then **Run anyway**. Some antivirus tools also flag new PyInstaller programs; the SHA-256 hash next to each exe lets you check the file is the one that was built. |
| Disk shows "incomplete: disk health (SMART) needs administrator rights" | Expected for a standard user. Run as administrator to include SMART data. |
| Temperature says "Not available" | Many PCs do not report temperature to Windows, or need administrator rights. The program shows nothing rather than a guess. |
| A fix is greyed out or refused with "needs administrator rights" | Start the program with **Run as administrator**. |
| "This fix failed on this item in the last 30 days" | Deliberate, so the tool does not repeat a fix that did not work. Use `fix F-NNNN --force` on the command line if you really want to try again. |
| `python -m smart_pc_diag gui` says PySide6 is missing | Run `pip install -e .[gui]` inside the activated virtual environment. |
| `ModuleNotFoundError: No module named 'smart_pc_diag'` | The virtual environment is not active, or step 3 of the installation was skipped. Run `.venv\Scripts\activate`, then `pip install -e .` |
| `'python' is not recognized` | Python is not on PATH. Reinstall it from python.org with "Add python.exe to PATH" ticked, or use `py -3.12` instead of `python`. |
| The GUI window opens minimized | Click its icon in the taskbar. |
| A scan takes about 10-15 seconds | CPU use is averaged over 10 seconds on purpose; a Quick scan skips that and takes about 2 seconds. |

## Versioning

Tags use `vMAJOR.MINOR.PATCH`. `v0.x.y` versions are in development and `v1.0.0` will be the first complete release. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`CHANGELOG.md`](CHANGELOG.md).

Third-party libraries and their licences are listed in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).
