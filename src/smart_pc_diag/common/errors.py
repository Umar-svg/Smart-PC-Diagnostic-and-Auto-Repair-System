"""Exception types used across the application.

Each layer raises one of these instead of a bare ``Exception`` so the CLI
can show a clear message and choose the right exit code, without catching
programming errors by accident.
"""


class SmartPcDiagError(Exception):
    """Base class for every error this application raises on purpose."""


class ValidationError(SmartPcDiagError):
    """Input or data that breaks a rule in the SRS (IDs, ranges, states)."""


class ConfigError(SmartPcDiagError):
    """The configuration file is missing, unreadable or has invalid values."""


class AuditLogUnavailable(SmartPcDiagError):
    """The audit database cannot be opened or written (FR-ERR-004)."""


class NotFoundError(SmartPcDiagError):
    """A requested scan, finding or action does not exist."""


class WindowsApiError(SmartPcDiagError):
    """A Windows API, WMI query or system tool failed or is unavailable."""


class AccessDeniedError(WindowsApiError):
    """Windows refused the request because the process lacks rights."""
