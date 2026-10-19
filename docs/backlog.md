# Product Backlog

Last updated: 20 Oct 2026 (v0.1.0)

Priorities: **M** = Must, **S** = Should, **C** = Could. Sprints are two weeks long.
Status values: `To do`, `In progress`, `Review`, `Done`.
Requirement IDs (FR / NFR) refer to `docs/requirements/requirements.pdf`.

When you pick up an item, set its status to `In progress` and put your name on it in the same commit. Mark it `Done` only when the code is merged and its tests pass.

## Current sprint: Sprint 1 (20 Oct – 2 Nov)

| ID | Item | Req. | Pri. | Owner | Status |
|----|------|------|------|-------|--------|
| PB-05 | Disk scan: free space per volume, disk health, recent disk errors | FR-02 | M | Zuhaib | To do |
| PB-06 | Process scan: find not-responding / high-usage processes; end with relaunch option | FR-04, FR-13 | M | Zuhaib | To do |
| PB-07 | Driver scan: list devices with problem codes and related event-log errors | FR-03 | M | Umer | To do |
| PB-08 | Dry-run mode for every fix | FR-09 | M | Umer | To do |
| PB-17 | VM test set: deliberately broken states for each module | NFR-02 | M | All | In progress |

## Upcoming

| ID | Item | Req. | Pri. | Sprint | Owner | Status |
|----|------|------|------|--------|-------|--------|
| PB-09 | Automatic undo when verification fails | FR-11 | M | 2 | Umer | To do |
| PB-10 | Restore point before any driver fix | FR-14 | S | 2 | Umer | To do |
| PB-11 | Temp cleanup through a quarantine folder | FR-15 | S | 2 | Zuhaib | To do |
| PB-12 | Rule engine: combine related findings across categories | FR-07 | S | 3 | Umer | To do |
| PB-13 | Skip fixes that already failed on the same target | FR-17 | S | 3 | Umer | To do |
| PB-14 | Filter history by category and date | FR-18 | S | 3 | Zuhaib | To do |
| PB-15 | Export scan report as HTML / JSON | FR-20 | C | 4 | Zuhaib | To do |
| PB-16 | Desktop GUI (findings, fix button, history with undo) | FR-21 | C | 4–5 | All | To do |

## Done (Sprint 0)

| ID | Item | Req. | Owner | Status |
|----|------|------|-------|--------|
| PB-01 | Fix contract: snapshot, apply, verify, undo | FR-10 – FR-13 | Umer | Done |
| PB-02 | SQLite audit log | FR-16 | Umer | Done |
| PB-03 | Network module: detect and repair DNS, with undo | FR-05, FR-12 | Umer | Done |
| PB-04 | CLI commands: scan, fix, history, undo | FR-19 | Umer | Done |

## Milestone 1 setup tasks

| Task | Owner | Status |
|------|-------|--------|
| Create public repo and add collaborators | Umer | Done |
| Requirements document, README, CONTRIBUTING, CHANGELOG, tag v0.1.0 | Umer | Done |
| Review requirements and confirm own details in README | Zuhaib | To do |
