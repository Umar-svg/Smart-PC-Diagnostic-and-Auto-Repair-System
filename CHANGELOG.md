# Changelog

All notable changes to this project are listed here. Each entry matches a Git tag.

## [0.8.1] - 2026-12-19 - Submission fixes

### Fixed
- Standard users could not write the audit log after the tool had first run as administrator ("attempt to write a readonly database"): their scans were not saved and no fix could run. An elevated run now grants the local Users group write access to `audit.db` and its WAL files and lets them create files in the data folder, as design decision D10 intended. `quarantine\` stays administrator-only. New module `windows/data_folder.py`, `icacls` added to the allowed system tools, 8 new tests.
- `scripts/gui_screenshots.py`: the sample confirmation dialog quoted the wrong finding ID.

## [0.8.0] - 2026-12-11 - Phase 8 desktop GUI

### Added
- PySide6 desktop interface (`python -m smart_pc_diag gui`, `SmartPCDiagGUI.exe`) with seven pages: Dashboard, System Scan, Diagnostic Findings, Repair Center, Scan History, Reports, Settings.
- Windows 11 style dark and light themes, own line icons drawn as SVG (no icon files shipped), charts painted with QPainter (no numpy/PyQtGraph).
- Background workers (QThread): scans with cancel, repairs and undos whose confirmation question is answered in a dialog, start-up checks.
- Application-layer helpers shared by every interface: `overview_service` (finding status from the audit log, documented health score, scan summaries, quick/full scan sets), `create_scan_coordinator`, `ScanCoordinator.run_cancellable`, risk level per fix in the catalogue, `ActionRepository.for_finding`, `ScanRepository.summaries`.
- `windows/live_metrics.py`: live CPU, memory, drive and (where Windows reports it) temperature readings.
- Per-user GUI settings in `%APPDATA%\SmartPCDiag\gui_settings.json`.
- 26 offscreen GUI tests; contrast (WCAG AA) and keyboard checks for NFR-USA-004; `scripts/gui_screenshots.py`.

### Changed
- The PyInstaller recipe builds two programs; the console one contains no Qt and stays small.
- `pyproject.toml`: new `gui` extra; PySide6 added to the `dev` and `build` extras.
- The CLI scan uses the shared `create_scan_coordinator`.

## [0.7.0] - 2026-12-09 - Phase 7 testing, quality and release

### Added
- `packaging/`: PyInstaller recipe, Windows version information, `build_exe.bat`/`build_exe.ps1` (clean build environment, pinned dependency list, SHA-256 of the exe).
- GitHub Actions workflow on Windows: flake8, tests with coverage, read-only scan, exe build as a downloadable artifact.
- `docs/vm-test-plan.md` with 20 scripted checks for SRS Table 33, and helpers in `tests/vm/`.
- `docs/traceability.md`: all 77 requirements mapped to code, tests and status.
- Test hooks for the VM plan; performance test for history queries over 10,000 entries.
- Coverage gate (`fail_under = 70`).

## Phase 6 reporting and integrations

### Added
- `report --format json|html --out FILE [--scan S-NNNN]`: JSON report and a single offline HTML page.
- `update-kb`: async scraper (aiohttp + BeautifulSoup) for Microsoft's Device Manager error messages, saved to a local cache; the old cache is kept if the download looks wrong.
- `serve`: read-only JSON API on 127.0.0.1 (standard library only), GET only, with Host-header checking.
- 23 more tests (363 in total), including a fake website on 127.0.0.1 for the scraper and real HTTP calls to the API.

## Phase 5 audit and history

### Added
- Start-up maintenance: expired snapshots and quarantine folders are removed (Table 30), old scans trimmed.
- Crash recovery: an interrupted fix is offered for undo the next time any command runs (FR-ERR-005).
- Scan output explains when a fix is not offered because it failed on the same item in the last 30 days.
- `purge --before YYYY-MM-DD` for administrators (FR-LOG-005), logged as an audit entry.
- 20 more tests (336 in total).

## Phase 4 repair engine

### Added
- `fix F-NNNN [--dry-run] [--force]` and `undo A-NNNN`.
- Command pattern: `FixCommand` (preview, snapshot, execute, verify, undo, verify_undo, manual recovery), a registry, and all eight fixes from Table 12.
- Fix invoker following SRS Table 13: confirmation, dry run, restore point for driver fixes, snapshot, 120 s limit, verification, automatic rollback, manual recovery steps, failed-fix memory, administrator checks, one-at-a-time lock.
- Windows change adapters that run only allow-listed tools from System32 with validated arguments.
- New action state "cancelled" for fixes stopped before any change.
- 69 more tests (315 in total), including the Table 33 acceptance criteria with fakes.

## Phase 3 diagnosis

### Added
- Finding builder: every category's raw data becomes findings with severity, plain-language explanation, evidence and the applicable fix from Table 12, or report-only.
- `data/rules.json` with three cross-category rules (display driver + crashes, disk errors + crashes, network adapter driver + dead router) and a loader that skips invalid rules with a reason.
- Correlation engine that merges findings whose evidence falls inside a rule's time window, and ranking by severity then evidence count.
- Fix catalogue (`common/catalogue.py`) used to validate rules.
- `scan` now prints findings, `--details` prints the raw data, and the exit code is 1 when a Warning or Critical finding exists.
- `scripts/run_scan_admin.bat` to run a scan as administrator and save the output.

### Changed
- Database schema version 2 (`findings.kind`, `findings.details`), upgraded automatically.

### Fixed
- "Win32 exception occurred releasing IUnknown" messages after a refused WMI query (COM objects are now released before COM is shut down).
- Gateway round-trip times under 1 ms are shown as "under 1 ms" instead of "0 ms".
- Event text containing Windows line breaks (event 7026) no longer garbles the scan output.
- The last "releasing IUnknown" message at exit: WMI is now queried through pywin32 directly, and the `wmi` wrapper package is no longer a dependency.

## Phase 2 data collection

### Added
- `scan` command: disk, driver, process and network collectors running concurrently with asyncio, with progress lines, Ctrl+C cancel, per-category "incomplete" reasons and a 90 s safety timeout per collector.
- Read-only Windows adapters: WMI (SELECT only), Event Log through `Get-WinEvent` (matched by event ID), ICMP echo through `IcmpSendEcho`, hung-window detection through `IsHungAppWindow`, registry DNS lookup, psutil process sampling.
- Async DNS probe that tests each configured DNS server separately.
- Bundled plain-language meanings for Device Manager error codes.
- Scans still run, and say so, when the audit log cannot be written.
- 72 more unit tests (192 in total, including the 7 prototype tests).

### Changed
- README lists all five group members from the SRS.

## Phase 1 foundation

### Added
- New package `smart_pc_diag`, started with `python -m smart_pc_diag` (SRS 5.1).
- Validated configuration file loaded from the installation folder.
- Domain model with SRS IDs (`F-NNNN`, `A-NNNN`, `FIX-AAA-NN`) and the action state machine from Figure 3.
- SQLite audit log in WAL mode with transactions, an append-only journal enforced by triggers, scan/finding/evidence storage, action records, snapshots and history filters.
- CLI with `scan`, `fix`, `undo`, `history` and `report`; `history` works, the rest announce their phase.
- 113 unit tests including an automatic layer-import check; flake8 configuration.
- `docs/implementation-plan.md`, `docs/srs-amendments.md`, `THIRD_PARTY_LICENSES.md`.

### Changed
- Python 3.11 or newer is required.
- Fix ID convention follows the SRS (`FIX-NET-02`).
- `pyproject.toml` now declares psutil, WMI, pywin32, aiohttp and beautifulsoup4, with dev and build extras.

### Deprecated
- The `pcdoctor` prototype. It stays until Phase 4 ports its tests, then will be removed.

## [v0.1.0] - 2026-10-20

Milestone 1: project initiation and requirements.

### Added
- Requirements document (`docs/requirements/`) with problem description, objectives, users, functional and non-functional requirements, prioritized backlog, assumptions, constraints and limitations.
- Product backlog and sprint plan (`docs/backlog.md`).
- Architecture diagram of the planned layers (`docs/diagrams/`).
- README with project overview, group members and status.
- CONTRIBUTING guide with naming, commit, branch and versioning rules.
- Starter code (`src/pcdoctor`): fix contract, SQLite journal, engine with rollback, DNS check and repair with undo, CLI (`scan`, `fix`, `history`, `undo`), engine tests.
- Original project proposal (`docs/PROPOSAL.md`).
