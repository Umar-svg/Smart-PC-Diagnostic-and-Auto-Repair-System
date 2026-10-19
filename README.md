# Smart PC Diagnostic & Auto-Repair System

A Python tool for Windows that scans a PC for problems in four areas (disk health, drivers, unresponsive processes and network configuration) and fixes the ones it safely can. Every fix saves the state it is about to change, checks that it worked, and can be undone later. A local audit log keeps track of what was changed and stops the tool from retrying fixes that already failed.

Semester project for **Software Construction and Development**, Institute of Management Sciences, Peshawar.
Instructor: Engr. Muhammad Umer Haroon

## Group members

| Name | Roll No. | GitHub | Main responsibility |
|------|----------|--------|---------------------|
| Umer Daraz (lead) | `<roll no.>` | [@Umar-svg](https://github.com/Umar-svg) | Core engine, audit log, network module, repo upkeep |
| `<Member 2>` | `<roll no.>` | `@<username>` | Disk and process modules, VM test cases |
| `<Member 3>` | `<roll no.>` | `@<username>` | Driver module, rule engine, report export |

## Current status

**Version:** `v0.1.0` (Milestone 1, in development)

- [x] Requirements document (first version)
- [x] Product backlog and task split
- [ ] Core fix contract and SQLite audit log (in progress)
- [ ] Network module: DNS detection and repair with undo (in progress)
- [ ] CLI with `scan`, `fix`, `history`, `undo` (in progress)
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
├── src/                     application code (added from Sprint 1)
├── tests/                   unit tests (added from Sprint 1)
├── docs/
│   ├── requirements/
│   │   ├── requirements.docx   editable source
│   │   └── requirements.pdf    submitted version
│   ├── diagrams/            architecture diagram (.dot source + .png)
│   └── backlog.md           product backlog / task list
├── CONTRIBUTING.md          naming, commit and versioning rules
├── CHANGELOG.md             what changed in each tagged version
└── README.md
```

## Running it

The code is not in the repository yet. Once the first modules are merged, it will run on Windows 10/11 with Python 3.11+, from an administrator terminal, with the commands `scan`, `fix`, `history` and `undo`.

> Test fixes inside a Windows virtual machine with a snapshot, not on your own PC.

## Versioning

We use tags in the form `vMAJOR.MINOR.PATCH`. `v0.x.y` versions are in development, and `v1.0.0` will be the first complete release. Older versions are reached through Git tags and history, not through copies of files. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for details.
