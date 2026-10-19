# Project Proposal: Smart PC Diagnostic and Auto Repair System

**Author:** Umer, Software Engineering, Institute of Management Sciences, Peshawar
**Language:** Python
**Platform:** Windows 10 and 11

## 1. Problem

When a Windows machine misbehaves, most people end up in one of two places. The built-in troubleshooters run a fixed set of checks and often finish with "Windows couldn't identify the problem." Third-party "PC cleaner" tools are worse in a different way: they change registry entries and delete files in bulk, give the user no clear record of what happened, and offer no reliable way back if something breaks.

What is missing is a tool that finds a problem, fixes it, explains what it did, and can take the change back.

## 2. Aim and objectives

The aim is to build a Python tool that diagnoses common Windows faults across four areas and repairs them automatically, with every repair reversible.

Concretely, the project sets out to scan disk health, drivers, unresponsive processes, and network configuration; to apply fixes instead of only listing problems; to guarantee that each fix has a tested undo; to keep a persistent history of every change; and to be honest, in the tool itself, about the fixes that cannot be fully undone.

## 3. What makes it different

Windows troubleshooters report and sometimes repair, but they keep no undo trail. This project treats reversibility as the central design rule rather than a feature added later. A repair is not allowed into the codebase unless it can snapshot the state before touching anything, verify its own result, and restore the original state on request. If verification fails, the tool restores the original state by itself.

## 4. Scope

In scope are the four scanning areas above, a command line interface first and a simple desktop interface afterwards, a change journal with undo, and packaging as a single Windows executable.

Out of scope are malware removal, registry cleaning, performance "boosting," and support for macOS or Linux. These are excluded on purpose: they are the kind of changes that are hard to reverse and hard to verify.

## 5. Design

Everything is built around one contract. A scanner returns findings. A fix attached to a finding implements four methods: `snapshot()` captures what undo will need, `apply()` makes the change, `verify()` checks that the problem is actually gone, and `undo()` restores the snapshot. The engine runs these in that order, writes the snapshot and outcome to a SQLite journal, and calls `undo()` automatically if applying or verifying fails. A new module for any area only has to supply scanners and fixes; reversibility, logging, and rollback come from the engine.

Each fix carries one of three labels. *Fully reversible* fixes restore the previous state exactly, such as restoring DNS settings. *Best-effort* fixes approximate it, such as relaunching a process that had to be terminated, which cannot bring back unsaved work. *Report-only* findings change nothing and only advise, such as a drive whose SMART data points to failure, where the correct response is a warning to back up.

## 6. Modules

**Network** reads the adapter configuration and tests name resolution and raw connectivity. Fixes include resetting DNS servers, flushing the DNS cache, and resetting the Winsock catalog. Before any change the current settings are saved, so undo restores them exactly. This module is already implemented for the DNS case.

**Processes** finds applications that are not responding using process and window state. The fix records the executable path and command line, ends the process, and can relaunch it on undo.

**Drivers** lists devices reporting problem codes through `pnputil`. Before a driver is replaced or rolled back, the current one is exported, and a system restore point is created, so undo reinstalls the saved copy.

**Disk** checks free space, the storage reliability counters, and disk errors in the event log. Safe fixes are limited to cleanup that moves files to a quarantine folder instead of deleting them. Hardware failure findings are report-only.

## 7. Testing

Core logic is tested with a fake fix, so the engine's guarantees (undo restores state, failed verification rolls back, a dry run changes nothing, undo works after the journal is reopened) are checked on any machine. The Windows-specific fixes are tested inside a virtual machine with a snapshot to return to. Each fault is created on purpose: a wrong DNS server, a disabled adapter, a hung test application, a broken driver. Each one becomes a repeatable test that proves both the repair and its undo.

## 8. Timeline

| Week | Work |
|------|------|
| 1 | Fix contract, journal, engine, tests (done in the initial commit) |
| 2 | Read-only scanners for all four areas |
| 3 | Network fixes, then process fixes |
| 4 | Driver fixes with export and restore point |
| 5 | Disk checks and quarantine cleanup, desktop interface |
| 6 | VM test pass, packaging, documentation, demo |

## 9. Risks

The main risk is a fix that damages a system. This is reduced by snapshots, automatic rollback, dry-run mode, report-only handling for anything hardware related, and by testing only in a VM. A second risk is that some Windows commands behave differently across versions, which is why each fix verifies its result instead of assuming success. A third is scope: four areas in six weeks is tight, so the order is chosen so that a working, demonstrable tool exists after the first module.

## 10. Deliverables

A GitHub repository with the source, tests, and documentation; a command line tool and a simple desktop interface; a packaged Windows executable; and a short report with before-and-after evidence for each module.
