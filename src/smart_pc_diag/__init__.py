"""Smart PC Diagnostic and Auto-Repair System.

Layers (top to bottom), see docs/implementation-plan.md:
    presentation  -> CLI, local read-only API, optional GUI
    application   -> scan coordinator, fix invoker, history service
    diagnosis     -> finding builder, ranking, JSON rule engine
    remediation   -> fix commands (Command pattern), snapshots
    collection    -> disk, driver, process and network collectors
    audit         -> SQLite audit log (the "logging layer")
Shared by all: common (domain model), config, windows (OS adapters),
knowledge (scraped device error-code cache).
"""
__version__ = "0.8.1"
