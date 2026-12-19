# Implementation Plan and Development Checklist

Smart PC Diagnostic and Auto-Repair System. Source of truth: `SRS v1.0` (28 Oct 2026), plus the amendment proposal in [`srs-amendments.md`](srs-amendments.md) that brings in the course rules. Last updated: 9 Dec 2026, end of Phase 7 (automated part). The full requirement-by-requirement status is in [`traceability.md`](traceability.md).

## 1. What existed before Phase 1

The repository held the Milestone 1 prototype (`v0.1.0`):

| Item | What it is | Verdict |
|---|---|---|
| `src/pcdoctor/core/fix.py` | Abstract `Fix` with snapshot / apply / verify / undo | Good idea, kept as the basis of the Phase 4 command class |
| `src/pcdoctor/core/engine.py` | Runs a fix with rollback on failure | Logic carried into the Phase 4 fix invoker |
| `src/pcdoctor/core/journal.py` | One-table SQLite journal | Replaced by the new `audit` package |
| `src/pcdoctor/modules/network.py` | DNS check, "set public DNS" fix | Replaced in Phase 2/4 (see conflict C3) |
| `src/pcdoctor/cli.py` | `pcdoctor scan/fix/history/undo` | Replaced by `python -m smart_pc_diag` |
| `tests/test_core.py` | 7 engine tests with a fake fix | Still passing; will be ported in Phase 4 |

The prototype is left untouched for now so nothing that works is lost. Once Phase 4 has ported its tests, `src/pcdoctor` and `tests/test_core.py` should be removed with `git rm` (needs your OK).

### Conflicts between the existing code and the SRS

| ID | Conflict | Resolution |
|---|---|---|
| C1 | Package is `pcdoctor`; SRS 5.1 requires `python -m smart_pc_diag` | New package `smart_pc_diag` |
| C2 | CONTRIBUTING uses fix IDs like `network.reset_dns`; VR-04 says `FIX-AAA-NN` | CONTRIBUTING updated |
| C3 | The prototype fix points DNS at 1.1.1.1 / 8.8.8.8 and probes 1.1.1.1. That fix is not in Table 12, and the probe breaks NFR-SEC-001 | Dropped; FIX-NET-02 (reset DNS to DHCP) takes its place |
| C4 | `requires-python >=3.10`; CON-01 says 3.11 | Now `>=3.11` |
| C5 | Journal in `%LOCALAPPDATA%`; NFR-SEC-002 says `%ProgramData%\SmartPCDiag` | Config default is `%ProgramData%\SmartPCDiag` |
| C6 | Integer IDs, epoch timestamps | `F-NNNN`, `A-NNNN`, UTC ISO 8601 (VR-03, VR-04) |
| C7 | README listed 2 members; SRS lists 5 | Resolved: the SRS (newer, signed-off baseline) is followed; README now lists all five |
| C8 | Course rules (web scraping, an API) vs. NFR-SEC-001 and SRS 5.4 | SRS v1.1 amendment (opt-in `update-kb` and `serve`), agreed 9 Dec 2026 |

## 2. Final folder structure

```
Smart-PC-Diagnostic-and-Auto-Repair-System/
├── src/smart_pc_diag/
│   ├── __main__.py              python -m smart_pc_diag
│   ├── config.py                load + validate settings
│   ├── data/                    default_config.json, rules.json, bundled error-code cache
│   ├── common/                  shared kernel: models, errors, time helpers
│   ├── presentation/            cli.py, api_server.py (local read-only API), gui/ (optional)
│   ├── application/             context, scan_coordinator, fix_invoker, history_service, operation_lock
│   ├── diagnosis/               finding_builder, ranking, rule_loader, rule_engine
│   ├── remediation/             fix_command (base), registry, snapshots, fixes/ (one file per fix)
│   ├── collection/              disk, driver, process, network collectors (async)
│   ├── audit/                   database, journal, scans, actions  (the "logging layer")
│   ├── knowledge/               scraper (async), cache
│   └── windows/                 adapters: system_info, wmi_client, event_log, commands, restore_point
├── tests/
│   ├── unit/                    run on any OS with fakes
│   └── vm/                      scripted tests for the Windows VM only
├── packaging/                   PyInstaller spec + build_exe.ps1
├── docs/                        SRS amendments, this plan, diagrams
├── pyproject.toml   .flake8   README.md   CHANGELOG.md   THIRD_PARTY_LICENSES.md
```

## 3. Architecture

The layers follow SRS Figure 2. An arrow means "may call".

```
presentation ──► application ──► diagnosis ──► collection
                      │      └──► remediation ──► audit
                      └──────────────────────────► audit   (scan records, Figure 2 dashed line)
```

Three packages sit beside the stack and may be used by any layer at or above them:

* **common** holds only data classes, enums and errors. It imports nothing from the project, so everyone can use it without creating an upward dependency.
* **windows** wraps every Windows call (WMI, Win32, Event Log, `ipconfig`/`netsh`/`pnputil`, System Restore) behind small interfaces. Collectors and fixes receive these through their constructors, which is what lets the unit tests run on Linux with fakes.
* **knowledge** reads the local error-code cache. The scraper that refreshes it runs only when the user types `update-kb`.

`tests/unit/test_architecture.py` parses every module's imports and fails if a lower layer imports a higher one (NFR-MNT-001), so the rule is checked automatically, not only by inspection.

### Why each module exists

| Module | Responsibility |
|---|---|
| `common/models.py` | Finding, Evidence, Scan, ActionRecord, Snapshot; severity, fix class, action states and the allowed transitions between them (Figure 3) |
| `config.py` | Reads `data/default_config.json` from the installation folder only (NFR-SEC-004) and rejects bad values (VR-05, VR-06) |
| `audit/database.py` | SQLite connection, WAL, schema, nested transactions, triggers that make the journal append-only |
| `audit/journal.py` | Appends audit events; has no edit or delete method (FR-LOG-004) |
| `audit/scans.py` | Saves a scan with its findings and evidence in one transaction; keeps the latest 50 |
| `audit/actions.py` | Action records, validated state changes, history filters, failed-fix lookup, unfinished-action lookup, snapshots |
| `application/context.py` | Builds the database, repositories and system adapter once; first-run notice |
| `application/history_service.py` | Turns `--category/--since/--until/--outcome` into a query |
| `presentation/cli.py` | Argument parsing, printing, exit codes 0/1/2 |
| `windows/system_info.py` | Administrator check and Windows user name |

## 4. Dependencies (managed with pip + `pyproject.toml`)

| Package | Why | Licence |
|---|---|---|
| psutil | processes, CPU, memory, adapters | BSD-3-Clause |
| pywin32 (Windows only) | WMI queries (through WbemScripting), Win32 and COM calls | PSF |
| aiohttp | async HTTP for the scraper | Apache-2.0 |
| beautifulsoup4 | HTML parsing for the scraper | MIT |
| pytest, pytest-cov, flake8 (dev) | tests, coverage, style | MIT |
| pyinstaller (build) | the Windows `.exe` | GPL-2.0 with bootloader exception (allows distributing the built exe) |

Everything else is the standard library: `sqlite3`, `asyncio`, `argparse`, `json`, `http.server`, `ctypes`, `subprocess`, `dataclasses`.

Windows-only packages carry a `sys_platform == 'win32'` marker so the project installs and its unit tests run on any OS.

## 5. How the course requirements are met

| Course rule | Where it lives |
|---|---|
| Functions / modular programming | One package per layer, one class per fix, small focused functions |
| Web scraping | `knowledge/scraper.py`: `update-kb` downloads Microsoft's "Device Manager error messages" page and extracts each code's meaning into `knowledge/device_error_codes.json`. Driver findings then explain codes in plain words (FR-SCN-006, NFR-USA-001). A bundled copy means scans never need the internet |
| async where it makes sense | (1) the scan coordinator runs the four collectors at once with `asyncio.gather`, moving blocking WMI/psutil calls to threads with `asyncio.to_thread`, so the 10-second CPU sample overlaps the other checks (NFR-PER-001); (2) gateway pings and DNS tests for all adapters run concurrently, each under `asyncio.wait_for` with the 2 s / 3 s limits; (3) the scraper fetches with `aiohttp`. Fixes stay strictly sequential (FR-REM-010) |
| Meaningful names, readability, clean code | Type hints, docstrings that name the requirement, flake8 with zero errors (NFR-MNT-004) |
| Defensive programming | Config validated on load; ID and date parsing; state machine rejects illegal moves; database triggers block edits; "no snapshot, no fix"; "no restore point, no driver fix"; admin check before privileged fixes; timeouts on every external call; one fix at a time |
| Use of an API | **Uses** the Windows APIs (WMI/CIM, Win32 `IsUserAnAdmin`, `IsHungAppWindow`, Event Log, System Restore) and a public web page. **Provides** its own local, read-only JSON API: `serve` starts `http.server` on 127.0.0.1 with `GET /api/v1/scans/latest`, `/api/v1/findings`, `/api/v1/history`, `/api/v1/report`. No endpoint can apply or undo a fix |
| Dependency and package managers | pip with PEP 621 `pyproject.toml`, extras `[dev]` and `[build]`, virtual environment, platform markers, `requirements-lock.txt` frozen at each release |
| `.exe` that runs on Windows | **Done**: PyInstaller one-file build (`packaging/build_exe.bat` or CI), with config, rules and error codes bundled. It runs on 64-bit Windows 10 22H2 and Windows 11 without Python installed. Windows 7/8 cannot be supported because Python 3.11 itself does not run there (and the SRS targets 10/11 only) |

## 6. Development phases

| Phase | Content | Status |
|---|---|---|
| 1 Foundation | package, config, models, audit database, CLI entry point, packaging metadata | **Done** |
| 2 Data collection | Windows adapters; async scan coordinator; disk, driver, process, network collectors; progress and cancel (FR-SCN-013); "incomplete" categories (FR-ERR-001); `scan` command | **Done** (first real run on the team lead's Windows PC: all four categories returned data) |
| 3 Diagnosis | finding builder, ranking (FR-DIA-004), `rules.json`, rule loader that skips bad rules (FR-ERR-006), correlation within the time window | **Done** |
| 4 Repair engine | `FixCommand` base (execute/verify/undo/snapshot/preview), registry, the 8 fixes, fix invoker with confirmation, dry-run, operation lock, 120 s timeout, rollback, restore point, admin checks; `fix` and `undo` commands | **Done** (tested with fakes; real fixes still need the VM) |
| 5 Audit and history | crash recovery prompt (FR-ERR-005), failed-fix hiding with `--force` (FR-LOG-002), snapshot and quarantine expiry, scan retention on start-up, admin purge (FR-LOG-005) | **Done** |
| 6 Reporting and integrations | JSON and offline HTML reports; `update-kb` scraper; `serve` local API | **Done** (scraper still needs one real run on a PC with internet) |
| 7 Testing, quality, release | VM integration tests, performance runs, coverage and flake8 gates, traceability table, PyInstaller `.exe`, licence list, README | **Done except the VM runs**: build recipe, CI, VM test plan and scripts, traceability, performance tests ready; the VM tests in `vm-test-plan.md` must be run and recorded |
| 8 Desktop GUI | PySide6 GUI over the same application layer (OI-01 decided: PySide6); seven pages; background workers; dark/light themes; offscreen tests | **Done** (tested offscreen on Linux; needs a demonstration run on Windows) |

## 7. Testing strategy

* **Unit tests** (`tests/unit`) run on any OS. Windows calls are replaced with fakes injected through constructors. Target: at least 70% statement coverage of `remediation`, `diagnosis` and `audit` (NFR-MNT-003).
* **Architecture test** checks the import rules on every run.
* **VM tests** (`tests/vm`, Phase 7) run only inside a Windows VM with a snapshot: break something on purpose, scan, fix, undo, compare state (Table 33). Never on a personal PC (AS-05).
* **Static checks**: `flake8` must report zero errors.

## 8. Decisions taken where the SRS is silent

| ID | Decision | Why |
|---|---|---|
| D1 | Scan IDs use `S-NNNN` | VR-04 defines F, A and FIX only |
| D2 | IDs grow past four digits (`F-10000`) | Never reuse IDs (SRS 1.6) |
| D3 | Audit log = append-only `audit_events` table + `action_records` that hold current state | Figure 3 needs state changes, FR-LOG-004 forbids editing entries; two tables satisfy both |
| D4 | Every state change is validated against Figure 3 and logged as an event in the same transaction | VR-02, FR-LOG-001 |
| D5 | Deleting `audit_events` or `action_records` is blocked by triggers unless the purge guard is on | FR-LOG-004 enforced in the database, not only in code |
| D6 | `history --outcome failed` covers "rolled back", "failed, rolled back" and "undo failed" | SRS example uses `failed` |
| D7 | `SMART_PC_DIAG_HOME` environment variable may move the data folder (tests and development only); thresholds cannot be overridden | Tests must not touch `%ProgramData%`; NFR-SEC-004 still holds |
| D8 | Dry runs are not written to the audit log | Table 13 stops before the "declined" record; FR-LOG-001 does not list dry runs |
| D9 | The local API refuses any host that is not loopback, and has GET endpoints only | Keeps NFR-SEC-001's intent: nothing leaves the PC, nothing changes over HTTP |
| D10 | Data-folder permissions (was Q1): Users may write `audit.db` (so standard users' scans are logged); only Administrators and SYSTEM may write `quarantine\`. Snapshots live inside `audit.db`. The installer/first admin run sets these ACLs (Phase 7) | Satisfies FR-AUT-001 and FR-LOG-001 while keeping privileged material admin-only |
| D11 | Gateway test (was Q5): up to 4 echo requests, 2 s each, reachable on the first reply | Matches Table 27 (4 packets, 2 s) without waiting 8 s for a healthy gateway |
| D12 | ICMP uses `IcmpSendEcho` (iphlpapi) instead of `ping.exe` | Status codes, not text: language-independent (NFR-POR-003), no admin needed |
| D13 | DNS test sends a hand-built query straight to each server over UDP 53. "Answered" = any valid reply within 3 s; "resolved" = NOERROR with at least one answer | The normal resolver cannot target one server; the two flags let diagnosis tell a dead server from one that answers wrongly |
| D14 | Event logs are read with `Get-WinEvent`, filtered by provider and event ID, never by message text | NFR-POR-003. Disk: providers disk, Ntfs, Microsoft-Windows-Ntfs, levels Critical/Error. Drivers: Kernel-PnP 219/411, Display 4101, Service Control Manager 7026. Crashes: Application Error 1000 (kept for cross-category correlation in Phase 3) |
| D15 | CPU % = CPU seconds used in the window ÷ (window × logical CPUs) × 100; "above 80%" is strictly greater | Matches "80% of total CPU" in FR-SCN-009 |
| D16 | Temp-folder sizes are measured during the disk scan (file sizes only, capped at 200,000 files per folder) | Lets diagnosis tell "temp clean-up can help" from "nothing to clean, report only" (Table 12) |
| D17 | Each collector has a 90 s safety timeout; a timed-out or crashing collector makes only its category "incomplete" | FR-ERR-001; NFR-PER-001 expects scans well under 60 s |
| D18 | SMART access denied (standard user) = category incomplete with "needs administrator rights"; a disk with no SMART support = no data, not an error | FR-ERR-001 and AS-03 |
| D19 | Device error-code meanings are written by the team in plain words and bundled; `update-kb` (Phase 6) replaces them with a cache scraped from Microsoft Learn | NFR-USA-001; scans stay offline |
| D20 | Severity mapping: disk free < 5% Critical, < 15% Warning; SMART failure Critical; disk/NTFS events Warning; device codes 22/45/47 (user-disabled, unplugged, safe-removal) Info, other codes Warning; driver events Warning; hung process Warning; CPU/memory over limit Warning; app crashes Warning at 3+ per week, else Info; offline Info; APIPA, dead gateway, DNS failure Warning; correlated findings take the rule's severity | FR-SCN-003/004 fix the disk levels; the rest is the simplest reading of "raise a finding" |
| D21 | Fix selection: low space → FIX-DSK-01 only when ≥ 50 MB of temp files exist (else report-only, Table 12); hung process → FIX-PRC-01; APIPA → FIX-NET-04; dead gateway → FIX-NET-03; DNS server not answering → FIX-NET-02 if it was set by hand, FIX-NET-03 if it came from DHCP; DNS answered but did not resolve → FIX-NET-01; device codes 10/31/43 → FIX-DRV-01, 39/52 → FIX-DRV-02; everything else report-only | Matches the purpose of each fix in Table 12 |
| D22 | Findings carry a machine-readable `kind` (e.g. `disk.low_space`) and `details` (parameters the fix will need: drive, PID, adapter, device ID). Rules match on kind, never on titles | Language-independent rules; fixes get exact targets |
| D23 | Database schema version 2 adds `findings.kind` and `findings.details`; older databases are upgraded automatically on start-up | The Phase 2 database on the team lead's PC must keep working |
| D24 | A rule fires when every condition has at least one evidence time inside one window of `window_minutes`; the matching findings are replaced by one correlated finding with all their evidence; each finding can be merged once; rules run in file order. `primary` names the condition whose finding supplies the fix's target | FR-DIA-002, deterministic and explainable |
| D25 | Rules must combine at least two categories, name an existing fix or null, and use window 1–1440; a bad rule is skipped with a logged reason, a broken file means no rules | FR-DIA-002, VR-06, VR-07, FR-ERR-006 |
| D27 | WMI is queried through pywin32's COM support (`WbemScripting.SWbemLocator`) instead of the `wmi` wrapper package listed in SRS Table 6 | The wrapper kept COM objects alive until Python exited, which printed "Win32 exception occurred releasing IUnknown" on the first real scans. Talking to WMI directly lets the adapter release every COM object before `CoUninitialize`. Still WMI, still pywin32, one dependency fewer; Table 6 should read "pywin32" in SRS v1.1 |
| D28 | Event-log text is flattened to single spaces when read | Event 7026 lists failed drivers with Windows line breaks, which garbled the CLI output on the first admin scan |
| D29 | New action state `cancelled` (outcome "cancelled") for a fix stopped before any change: no restore point (BR-03) or no snapshot (BR-02). Allowed only from `confirmed`. Cancelled fixes do not count as failures for FR-LOG-002 | Figure 3 has no state for "stopped, nothing changed"; added to the v1.1 amendments |
| D30 | Network changes use Windows-supplied PowerShell cmdlets (`Set-DnsClientServerAddress`, `Enable/Disable-NetAdapter`) and `ipconfig`; devices use `pnputil`; driver rollback installs the previous package from the driver store with `UpdateDriverForPlugAndPlayDevicesW` (FORCE), the same mechanism as Device Manager's Roll Back | All Windows-supplied (CON-05); success judged by exit codes and by re-reading state, never by message text |
| D31 | Tools run only from %SystemRoot%\System32 by an allow-list (ipconfig, pnputil, powershell); arguments are lists, never a shell string; adapter names, device IDs and DNS addresses are validated first | Defence against PATH hijacking and argument injection |
| D32 | One fix or undo at a time through an OS file lock in the data folder, refused immediately when busy; the OS frees it if the program crashes | FR-REM-010, BR-07 without a permanently stuck lock |
| D33 | Execute, verify and undo each run under the 120 s limit in a worker thread; on timeout the invoker undoes from the snapshot | FR-ERR-002. Limitation: Python cannot kill the worker thread, so the underlying tool may still finish; the tools themselves have their own timeouts |
| D34 | A finding can be fixed only if it is in the latest scan | Table 13 precondition 1; stops fixing stale targets |
| D35 | Undo asks for confirmation too, and needs administrator rights whenever the fix did (stored in the snapshot) | FR-AUT-003, safety |
| D36 | FIX-DSK-01 moves only regular files older than 24 hours that are really inside a configured temp folder; symbolic links and junctions are never followed; files in use are skipped; undo never overwrites a newer file with the same name | FR-REM-009, NFR-SEC-003 |
| D37 | FIX-PRC-01 identifies the process by PID and start time; a standard user may end only their own programs | PID reuse safety; FR-AUT-004 |
| D38 | FIX-DRV-02 rolls back to the newest stored package of the same INF family that is older than the current one; when a rule names only a device class (R-001) and several such devices exist, it refuses to guess | OI-02 is still open: rollback without reboot must be confirmed in the VM |
| D39 | Exit codes for `fix`/`undo`: 0 for applied, dry run, declined and undone; 2 for refused, cancelled, rolled back and undo failed | FR-UI-005 defines codes for scans; this keeps "the command did what you asked" = 0 |
| D40 | Every command starts with maintenance: expired snapshots are deleted (actions become "expired"), expired quarantine folders are deleted, the newest 50 scans are kept, and interrupted actions are handled. Skipped when the audit log is read-only | Table 30 says "at the next start-up"; doing it on every start keeps the tool simple |
| D41 | When a FIX-DSK-01 quarantine folder expires (14 days) before its snapshot (30 days), the action is marked "expired" at the same moment | Table 30 gives the two periods without saying what happens to undo in between; after deletion the files cannot come back, so offering undo would be misleading |
| D42 | Crash recovery: an action left in "confirmed" or "snapshot saved" never started changing anything, so it is just marked "cancelled"; one left in "applying" or "verifying" is offered for undo from its snapshot. Declining leaves it, and the question comes back at the next start | FR-ERR-005 and the Table 33 criterion; avoids running an undo where nothing changed |
| D43 | `purge --before YYYY-MM-DD` (administrators, with confirmation) deletes action records, their snapshots and audit events older than the date, but keeps in-progress and "undo failed" actions. The purge is recorded as a new audit event (not an action record, because an action record needs a fix ID) | FR-LOG-005, Q3 |
| D44 | Scan output shows when a fix is not offered because it failed on the same item within 30 days, with the action ID and the `--force` command | FR-LOG-002 "warn the user and hide the fix" |
| D45 | Reports and the API share one dictionary built by `report_service.build_report` (SRS 6.1 fields plus a summary and a recommended action per finding) | FR-UI-002/003 can never disagree with each other or with the API |
| D46 | The HTML report is one file with inline CSS, no scripts, fonts, images or external links; every value is HTML-escaped; severity is written as a word and colours meet 4.5:1 | FR-UI-003, SRS 5.1, NFR-USA-004; event text is untrusted input |
| D47 | Reports are written to a temporary file and renamed into place | No half-written report after a crash |
| D48 | `update-kb` reads Microsoft's index table, then downloads every linked problem page concurrently (aiohttp, at most 6 at a time) and keeps the text under "Display Message". Only links on the same host are followed; each request has a timeout and a 2 MB limit; the system proxy settings are used | Matches the real page structure (checked 9 Dec 2026); polite and safe |
| D49 | Scraped messages are merged over the bundled descriptions and saved only if at least 20 codes were read; otherwise the old cache stays (FR-KB-003). The cache is validated before it is written | A changed page layout or a flaky connection can never empty the descriptions |
| D50 | The API uses `http.server.ThreadingHTTPServer`, GET only (405 for anything else), loopback address only, refuses requests whose Host header is not a loopback name, sends no CORS headers, and opens a fresh database connection per request | FR-API-002; blocks DNS-rebinding and cross-site reads; SQLite connections are not shared between threads |
| D51 | Two test hooks for the VM plan, set by environment variable: `SMART_PC_DIAG_TEST_FAIL_VERIFY=1` makes the check after a fix fail; `SMART_PC_DIAG_TEST_PAUSE_AFTER_EXECUTE=N` waits up to 60 s in "applying" so a crash can be simulated | Table 33 asks for "a test hook that makes verification fail"; the hooks can only make a fix roll back or wait, never do more |
| D52 | The exe is one console file built by PyInstaller, runs "as invoker" (not forced to admin), bundles the JSON data files, and is not UPX-compressed | FR-AUT-001 (standard users scan), NFR-SEC-004, fewer antivirus false alarms |
| D53 | A GitHub Actions workflow on `windows-latest` runs flake8, all tests with coverage (fails below 70 %), a read-only scan, and builds the exe as a downloadable artifact | NFR-MNT-003/004 on real Windows for every push; produces the exe without needing a team member's PC |
| D54 | `packaging/build_exe.ps1` builds in a clean virtual environment and records exact dependency versions in `packaging/requirements-lock.txt` | Reproducible builds (dependency management) |
| D55 | GUI toolkit is PySide6 (OI-01), an optional `gui` extra; the console exe is built without Qt and a second, windowed `SmartPCDiagGUI.exe` holds the GUI | Keeps the CLI small and installable without Qt; LGPL-3.0 allows dynamic use |
| D56 | The GUI calls only the application layer (through `gui/services.py`); every helper it needed (finding status, health score, scan summaries, cancellable scan) was added to the application layer so the CLI and API can use it too | NFR-MNT-001, "no backend logic in GUI classes" |
| D57 | Each GUI worker thread opens its own `AppContext`, because a SQLite connection belongs to the thread that opened it | Thread safety without a shared connection lock |
| D58 | Repairs from the GUI run the unchanged `FixInvoker`; its yes/no question is forwarded to a dialog and the worker waits for the answer (no answer in 15 minutes, or closing the window, counts as "no") | FR-REM-001/BR-01: the order preview, ask, snapshot, apply, verify stays exactly the same as in the CLI |
| D59 | Health score = 100 - 25 per open Critical - 10 per open Warning - 2 per open Info, floored at 0; bands Good >= 85, Fair >= 60. Not in the SRS; the formula is shown next to the number | A transparent summary; never an estimate |
| D60 | Severity stays Info/Warning/Critical (VR-01) and the scan stays the four SRS categories; the GUI brief's five levels and extra categories (start-up apps, services, hardware inventory) were not added. Hardware details appear on the dashboard for reference only | Scope control; no invented results |
| D61 | Temperature comes only from WMI `MSAcpi_ThermalZoneTemperature`; when missing or implausible the GUI says "Not available" | "Never fabricate diagnostic results" |
| D62 | Risk level per fix (Low/Medium/High) is stored in the fix catalogue with a one-line reason; High-risk fixes (driver rollback) need a tick box and, by default, the typed fix ID | Extra caution; confirmation can never be switched off |
| D63 | Charts are drawn with QPainter, not PyQtGraph | Avoids numpy and about 30 MB in the GUI exe for four small charts |
| D26 | Finding IDs are assigned when the scan is saved; if the audit log is unavailable the findings are still shown, without IDs | FR-ERR-004 |

## 9. Open ambiguities that need a team decision

| ID | Question | Needed by |
|---|---|---|
| Q2 | FR-AUT-004 (standard user cleans own temp folder) vs admin-only quarantine (D10). The code works for both; the folder permissions set by the installer must let users write their own quarantine sub-folder | Phase 7 |
| Q3 | Table 28 says one ActionRecord per "fix attempt, undo or purge", but Figure 3 shows undo as a state of the fix's record. Implemented as Figure 3 (undo = state change + audit events); confirm with the team | Before v1.0 |
| Q4 | Table 30 mentions "marks the action resolved" for undo-failed actions, but Figure 3 has no "resolved" state. Not implemented: such snapshots are simply kept, and an administrator purge never removes them | Team decision |
| Q6 | OI-02 (driver rollback without reboot) and OI-03 (CPU/memory thresholds, currently 80% / 25% in config) are still open | Phase 4 / VM tests |

## 10. Requirement checklist

Status: ✅ done and tested, 🟡 partly done (the foundation exists), ⬜ not started.

| Requirement | Status | Where / note |
|---|---|---|
| FR-SCN-001 full scan with one command | ✅ | `scan`; `application/scan_coordinator.py` |
| FR-SCN-002 limit to categories | ✅ | `scan --category network,disk` |
| FR-SCN-003 volume size / free space, 15% / 5% | ✅ | `collection/disk.py`, `diagnosis/finding_builder.py` |
| FR-SCN-004 SMART predict-failure | ✅ | Critical, report-only (needs an admin terminal) |
| FR-SCN-005 disk/NTFS events, 7 days | ✅ | collected and turned into findings |
| FR-SCN-006 problem devices, code meaning, driver version | ✅ | collected and turned into findings |
| FR-SCN-007 driver events, 7 days | ✅ | collected and turned into findings |
| FR-SCN-008 not-responding processes | ✅ | collected and turned into findings |
| FR-SCN-009 CPU > 80% / memory > 25% over 10 s | ✅ | collected and turned into findings |
| FR-SCN-010 adapters, IP, subnet, gateway, APIPA | ✅ | collected and turned into findings |
| FR-SCN-011 gateway echo within 2 s | ✅ | collected and turned into findings |
| FR-SCN-012 each DNS server within 3 s | ✅ | collected and turned into findings |
| FR-SCN-013 progress and cancel | ✅ | progress lines; Ctrl+C keeps finished categories, scan recorded "cancelled" |
| FR-SCN-014 scans change nothing | 🟡 | read-only adapters, SELECT-only WMI, source check in tests; VM diff test in Phase 7 |
| FR-ERR-001 failed collector → category incomplete | ✅ | coordinator + collectors, tested |
| NFR-REL-004 offline reported, not failed | ✅ | `NetworkData.offline` |
| NFR-POR-003 language-independent | 🟡 | event IDs, numeric codes, IcmpSendEcho; confirm on a non-English VM |
| FR-UI-001 CLI with five commands | ✅ | `scan`, `fix`, `undo`, `history`, `report` (plus `purge`, `update-kb`, `serve`) |
| FR-UI-005 exit codes 0/1/2 | ✅ | `scan` returns 1 when a Warning or Critical finding exists |
| FR-DIA-001 finding fields | ✅ | `common/models.py`, `diagnosis/finding_builder.py` |
| FR-DIA-002 cross-category correlation in a time window | ✅ | `diagnosis/rule_engine.py`, rules R-001 to R-003 |
| FR-DIA-003 rules from JSON, no code change | ✅ | `data/rules.json`, `diagnosis/rules.py` |
| FR-DIA-004 sort by severity, then evidence count | ✅ | `rule_engine.rank` |
| FR-ERR-006 invalid rule skipped, others load | ✅ | tested for 9 kinds of bad rule |
| NFR-USA-001 explanations ≤ 2 sentences, codes explained | ✅ | checked by a test over every kind of finding |
| NFR-SCL-001 200 rules × 1,000 findings < 2 s | ✅ | 0.03 s in the test |
| FR-DIA-005 report-only when no fix | ✅ | `Finding.report_only` |
| FR-LOG-001 record events with user/elevation | 🟡 | journal and records ready; scan/fix events written from Phases 2/4 |
| FR-LOG-002 failed-fix lookup | 🟡 | `ActionRepository.failed_since`; hiding in Phase 4/5 |
| FR-LOG-003 history filters | ✅ | `history_service.py`, `ActionRepository.history` |
| FR-LOG-004 no edit/delete of entries | ✅ | triggers + no methods; tested |
| FR-ERR-004 unwritable log | ✅ | scans still run; fixes and undos are refused |
| FR-ERR-005 offer undo after a crash | ✅ | `FixInvoker.recover`, prompt at start-up (Table 33 criterion tested with fakes) |
| VR-01 to VR-06 | ✅ | models + config, tested |
| VR-07 rules name real fixes | ✅ | rule loader + `common/catalogue.py` |
| VR-08 | ⬜ | Phase 4 |
| NFR-REL-003 WAL + transactions | 🟡 | done; power-off trials are VM tests (Phase 7) |
| NFR-SEC-004 config from install folder | ✅ | `config.DEFAULT_CONFIG_PATH` |
| NFR-LEG-002 as-is notice | 🟡 | first-run message done; README line added |
| NFR-MNT-001 layer imports | ✅ | `test_architecture.py` |
| NFR-MNT-003 coverage ≥ 70% | ✅ | `audit` 91–100%, `diagnosis` 94–100%, `remediation` 87–100%, invoker 91% |
| NFR-MNT-004 flake8 zero errors | ✅ | for `smart_pc_diag` and new tests |
| NFR-POR-002 single pip install | ✅ | `pip install .` tested in a clean venv |
| FR-REM-001 confirm each fix | ✅ | `fix_invoker.py`; declining tested (Table 33) |
| FR-REM-002 dry run for every fix | ✅ | `--dry-run`; nothing changed or recorded; < 3 s (NFR-PER-005) |
| FR-REM-003 snapshot first | ✅ | stored with the action; failure cancels (BR-02) |
| FR-REM-004 verify after the fix | ✅ | every command's `verify` |
| FR-REM-005 failed check → rolled back | ✅ | tested (Table 33) |
| FR-REM-006 undo applied fixes | ✅ | `undo A-NNNN` |
| FR-REM-007 class shown before confirmation | ✅ | preview text; best-effort warning (BR-06) |
| FR-REM-008 restore point before driver fixes | ✅ | failure cancels (Table 33); real creation needs the VM |
| FR-REM-009 temp files to quarantine | ✅ | FIX-DSK-01, tested with real files |
| FR-REM-010 one change at a time | ✅ | `operation_lock.py` |
| FR-REM-011 fix catalogue | 🟡 | all eight implemented and unit-tested with fakes; demonstration on the VM pending |
| FR-ERR-002 error/timeout → undo | ✅ | tested |
| FR-ERR-003 undo failed → manual steps, snapshot kept | ✅ | every fix has manual steps |
| FR-AUT-001 scan/history/report without admin | ✅ | only fixes check rights |
| FR-AUT-002 refuse admin fix for standard user | ✅ | names the missing right; nothing changes (Table 33) |
| FR-AUT-003 undo needs the same rights | ✅ | stored in the snapshot |
| FR-AUT-004 standard user: own processes and temp | ✅ | FIX-PRC-01 / FIX-DSK-01 need admin only for other users' items |
| FR-LOG-002 failed fix hidden 30 days unless --force | ✅ | enforced when fixing and explained in scan output |
| NFR-USA-003 prompt states class and undo | ✅ | tested |
| NFR-MNT-002 new fix = one class + register | ✅ | registry test checks every catalogue ID |
| VR-08 applied action has a snapshot | ✅ | every fix saves one (empty for FIX-NET-01) |
| FR-LOG-005 administrator purge | ✅ | `purge --before`; logged; guard restored even on error |
| Table 30 retention | ✅ | snapshots 30 d, quarantine 14 d (1–90), latest 50 scans, undo-failed kept |
| FR-UI-002 JSON report | ✅ | `report --format json` |
| FR-UI-003 offline HTML report | ✅ | `report --format html`; checked for external references and escaping |
| FR-KB-001..003 (v1.1) error-code update | 🟡 | `update-kb`; tested against a local fake site; real run pending |
| FR-API-001/002 (v1.1) local read-only API | ✅ | `serve`; tested with real HTTP requests |
| FR-UI-004 GUI, remaining NFRs | 🟦 | Phase 8 done; Windows demonstration pending |
