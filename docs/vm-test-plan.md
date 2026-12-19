# VM Test Plan

How to verify the requirements that unit tests cannot prove on their own: real fixes on real Windows (SRS section 7.1 method T, "scripted tests in a Windows VM", and the acceptance criteria in Table 33). Unit tests already check every one of these paths with fakes; this plan checks that the real Windows calls behave the same way.

**Never run steps marked VM ONLY on a personal PC** (AS-05). Read-only steps are marked "safe anywhere".

## 1. Set-up (once)

1. Create a Windows 11 23H2 (or Windows 10 22H2) 64-bit VM in Hyper-V or VirtualBox: 4 virtual CPUs, 8 GB RAM, SSD storage (SRS Table 6 reference machine).
2. Turn System Restore on for C: (Control Panel > System > System Protection > Configure). Needed for driver fixes (AS-02).
3. Create two accounts: `admin` (administrator) and `student` (standard user).
4. Install Python 3.11 or newer for all users, then copy the project folder into the VM and run, in an administrator terminal:
   ```
   pip install -e .[dev]
   python -m pytest
   ```
   All tests must pass (2 are skipped on Windows; they only run on other systems).
5. Take a VM snapshot called **clean**. Before each test below, revert to **clean**.

For every test, record: date, tester, Windows build, PASS/FAIL, and the action ID or scan ID shown.

## 2. Read-only checks (safe anywhere)

| Test | Requirement | Steps | Pass when |
|---|---|---|---|
| R1 | FR-SCN-014 | `python tests\vm\state_snapshot.py save before.json`, then `python -m smart_pc_diag scan`, then `python tests\vm\state_snapshot.py save after.json` and `... compare before.json after.json` | `IDENTICAL` |
| R2 | NFR-PER-001/002/003 | `python tests\vm\measure_performance.py` | all three lines say PASS |
| R3 | FR-AUT-001 | log in as `student`; run `scan`, `history`, `report --format html --out r.html` | all three work; scan says SMART "needs administrator rights" |
| R4 | FR-SCN-008 | `python tests\vm\make_hung_window.py`, wait 10 s, then `scan --category processes` | a WARNING "pythonw.exe/python.exe is not responding" finding with FIX-PRC-01 |
| R5 | NFR-REL-004 | disconnect the VM's network adapter, run `scan --category network` | an INFO "not connected to a network" finding; no crash |
| R6 | FR-UI-003 | `report --format html --out r.html`, disconnect the network, open r.html | page shows completely |
| R7 | NFR-POR-003 | repeat R1 and R4 on a VM whose display language is not English | same results |
| R8 | FR-KB-001..003 | `update-kb` with internet; then again with the network disconnected | first: about 41 messages saved; second: error, old cache kept |

## 3. Fix tests (VM ONLY, administrator terminal unless stated)

### F1 FR-REM-001: declining changes nothing
1. `python tests\vm\vm_break_dns.ps1 -Adapter "Ethernet"` (sets a dead DNS server).
2. `scan`; note the DNS finding ID; `fix F-NNNN`; answer **n**.
3. Pass: `Get-DnsClientServerAddress -InterfaceAlias Ethernet` still shows 10.255.255.1, and `history` shows one entry with outcome **declined**.

### F2 FR-REM-002 / NFR-PER-005: dry run
1. After F1 step 1, `fix F-NNNN --dry-run`.
2. Pass: the preview appears within 3 s, lists "10.255.255.1 -> automatic", and `history` shows no new entry.

### F3 FR-REM-004 / FR-REM-006 / NFR-REL-001: apply and undo FIX-NET-02
1. After F1 step 1: `python tests\vm\state_snapshot.py save before.json`.
2. `scan`, `fix F-NNNN`, answer **y**. Pass: result "applied", DNS is automatic again.
3. `undo A-NNNN`, answer **y**. Pass: result "undone".
4. `python tests\vm\state_snapshot.py save after.json` and `compare before.json after.json`. Pass: `IDENTICAL`.

### F4 FR-REM-005: failed verification rolls back
1. Give the VM a network with no router: connect its adapter to a Hyper-V **Private** switch (VirtualBox: **Internal network**) and set a static address in an administrator PowerShell:
   `New-NetIPAddress -InterfaceAlias Ethernet -IPAddress 192.168.200.10 -PrefixLength 24 -DefaultGateway 192.168.200.1`
   Nothing answers at 192.168.200.1.
2. `scan`: a WARNING "The router (192.168.200.1) is not answering" finding with FIX-NET-03 appears. `fix F-NNNN`, answer **y**.
3. Pass: the adapter is turned off and on, the check finds the router still silent, the result is "rolled back", the adapter is enabled, and `history` shows **rolled back**.
4. Second variant (exactly the Table 33 wording): after F1 step 1, `set SMART_PC_DIAG_TEST_FAIL_VERIFY=1`, then `fix` the DNS finding. Pass: result "rolled back" and DNS is back to 10.255.255.1.

### F5 FR-ERR-005: crash in the middle of a fix
1. After F1 step 1, in the administrator terminal: `set SMART_PC_DIAG_TEST_PAUSE_AFTER_EXECUTE=30` (test hook: the fix waits 30 s in the "applying" state after changing DNS).
2. `scan`, `fix F-NNNN`, answer **y**. When "TEST HOOK: pausing" appears, end the Python process in Task Manager (or power off the VM).
3. Open a new terminal (the hook is not set there) and run `python -m smart_pc_diag history`.
4. Pass: it asks to undo action A-NNNN because it was interrupted; answering **y** puts 10.255.255.1 back, and the action becomes **rolled back**.

### F6 FR-LOG-002: failed fix not offered again for the same adapter
1. Make F4 fail on adapter `Ethernet0` (rolled back).
2. `scan` again. Pass: the finding says "FIX-NET-03 not offered ... Use --force".
3. If the VM has a second adapter with the same problem, its finding still offers FIX-NET-03.

### F7 FR-AUT-002: standard user cannot apply an administrator fix
1. As `student`, after F1 step 1 (run by `admin`): `scan`, `fix F-NNNN` (FIX-NET-02).
2. Pass: "This fix needs administrator rights ... Nothing was changed"; DNS unchanged.

### F8 FR-REM-008: no restore point, no driver fix
Needs a driver finding that offers FIX-DRV-01 or FIX-DRV-02 (see F11 for how to get one).
1. Turn System Restore off for C:.
2. `fix F-NNNN` on the driver finding, answer **y**.
3. Pass: result "cancelled", the message says a restore point could not be created, and the device and its driver are unchanged.
4. Note: Windows creates at most one restore point per 24 hours by default. The tool treats a skipped restore point as a failure on purpose, so a second driver fix on the same day is also cancelled.
If no driver finding can be produced, this criterion stays verified by the unit test `test_driver_fix_cancelled_without_restore_point` only; record that in the results table.

### F9 FR-REM-009 / FIX-DSK-01: temp files to quarantine and back
1. `python tests\vm\make_old_temp_files.py`, then `state_snapshot.py save before.json`.
2. `scan`; if C: is not below 15 % free, fill it with a large file first (`fsutil file createnew C:\fill.bin <bytes>`).
3. `fix F-NNNN` (FIX-DSK-01), **y**. Pass: `%TEMP%\spd-test` is gone and the files are under `%ProgramData%\SmartPCDiag\quarantine\...`.
4. `undo A-NNNN`, **y**; `state_snapshot.py save after.json`, `compare`. Pass: `IDENTICAL`.

### F10 FIX-PRC-01: end and restart a hung program (best-effort)
1. R4 step 1; `scan`; `fix F-NNNN`. Pass: the warning about unsaved work is shown before the question; after **y** the window closes.
2. `undo A-NNNN`. Pass: the test window opens again.

### F11 FIX-NET-04 and FIX-DRV-01/02 (demonstration, D)
* FIX-NET-04: connect the VM to a virtual switch with no DHCP server, so the adapter gets 169.254.x.x; scan, fix, then attach a DHCP-enabled switch before verification.
* FIX-DRV-01: requires a device with code 10, 31 or 43; a USB device passed through and then removed while in use can produce one.
* FIX-DRV-02: requires two versions of a driver in the driver store (install an older vendor driver, then a newer one). Record whether the rollback needed a restart (open issue OI-02).

### F12 NFR-REL-003: power loss during a write
1. Run `measure_performance.py 3` and power off the VM in the middle of it. Repeat 20 times.
2. After each restart: `python -c "import sqlite3; print(sqlite3.connect(r'C:\ProgramData\SmartPCDiag\audit.db').execute('PRAGMA integrity_check').fetchone())"`.
3. Pass: `('ok',)` in 20 of 20 trials.

## 4. Results table

| Test | Date | Windows build | Result | IDs / notes |
|---|---|---|---|---|
| R1 | | | | |
| R2 | | | | |
| R3 | | | | |
| R4 | | | | |
| R5 | | | | |
| R6 | | | | |
| R7 | | | | |
| R8 | | | | |
| F1 | | | | |
| F2 | | | | |
| F3 | | | | |
| F4 | | | | |
| F5 | | | | |
| F6 | | | | |
| F7 | | | | |
| F8 | | | | |
| F9 | | | | |
| F10 | | | | |
| F11 | | | | |
| F12 | | | | |
