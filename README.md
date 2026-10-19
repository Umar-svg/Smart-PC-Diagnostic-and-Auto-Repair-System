# Smart PC Diagnostic & Auto-Repair System

A Python tool for Windows that scans a PC for problems in four areas (disk health, drivers, unresponsive processes and network configuration) and fixes the ones it safely can. Every fix saves the state it is about to change, checks that it worked, and can be undone later. A local audit log keeps track of what was changed and stops the tool from retrying fixes that already failed.

Semester project for **Software Construction and Development**, Institute of Management Sciences, Peshawar.
Instructor: Engr. Muhammad Umer Haroon

## Group members

| Name | GitHub | Main responsibility |
|------|--------|---------------------|
| Umer Daraz (lead) | [@Umar-svg](https://github.com/Umar-svg) | Core engine, audit log, network and driver modules, rule engine, repo upkeep |
| Zuhaib Ahmed | (to be added) | Disk and process modules, history filters, report export, VM test cases |

## Current status

**Version:** `v0.1.0` (Milestone 1, in development)

- [x] Requirements document (first version)
- [x] Product backlog and task split
- [x] Core fix contract and SQLite audit log
- [x] Network module: DNS detection and repair with undo
- [x] CLI with `scan`, `fix`, `history`, `undo`
- [ ] Disk module
- [ ] Process module
- [ ] Driver module
- [ ] Rule engine for cross-category correlation
- [ ] GUI

The full task list lives in [`docs/backlog.md`](docs/backlog.md).

## How it works

The code is split into layers so each part can be built and tested on its own:

1. **Data collection** reads the system through PowerShell, CIM/WMI, `pnputil`, `netsh` and `psutil`.
2. **Diagnosis** turns raw data into findings and links related findings across categories.
3. **Remediation** runs fixes as command objects with `snapshot → apply → verify → undo`.
4. **Logging** stores every scan, fix and undo in a local SQLite database.

![Planned layers](docs/diagrams/architecture.png)

## Repository layout

```
Smart-PC-Diagnostic-and-Auto-Repair-System/
├── src/pcdoctor/
│   ├── core/                fix contract, journal, engine
│   ├── modules/             one file per area (network so far)
│   └── cli.py               command line interface
├── tests/                   engine tests
├── docs/
│   ├── PROPOSAL.md          original project proposal
│   ├── requirements/
│   │   ├── requirements.docx   editable source
│   │   └── requirements.pdf    submitted version
│   ├── diagrams/            architecture diagram (.dot source + .png)
│   └── backlog.md           product backlog / task list
├── CONTRIBUTING.md          naming, commit and versioning rules
├── CHANGELOG.md             what changed in each tagged version
├── pyproject.toml
├── LICENSE
└── README.md
```

## Running it

Requires Windows 10/11 and Python 3.10 or newer. Use an administrator terminal for anything that changes the system.

```
git clone https://github.com/Umar-svg/Smart-PC-Diagnostic-and-Auto-Repair-System.git
cd Smart-PC-Diagnostic-and-Auto-Repair-System
pip install -e .[dev]

pcdoctor scan                               # look only, change nothing
pcdoctor fix net.dns.unresolved --dry-run
pcdoctor fix net.dns.unresolved
pcdoctor history
pcdoctor undo 1
```

Run the tests (they use a fake fix, so they work on any OS): `pytest`

> Test fixes inside a Windows virtual machine with a snapshot, not on your own PC.

## Versioning

We use tags in the form `vMAJOR.MINOR.PATCH`. `v0.x.y` versions are in development, and `v1.0.0` will be the first complete release. Older versions are reached through Git tags and history, not through copies of files. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for details.
