"""Fix registry: maps a fix ID to its command class (NFR-MNT-002).

A new fix is added by writing one class and decorating it with ``@register``.
The decorator refuses IDs that are not in the catalogue and duplicates, so a
typo shows up as soon as the module is imported, not in the middle of a fix.
"""
from __future__ import annotations

from ..common.catalogue import FIX_CATALOGUE
from ..common.errors import SmartPcDiagError
from .base import FixCommand, FixContext

_COMMANDS: dict[str, type[FixCommand]] = {}


def register(command_class: type[FixCommand]) -> type[FixCommand]:
    fix_id = getattr(command_class, "fix_id", None)
    if fix_id not in FIX_CATALOGUE:
        raise SmartPcDiagError(f"{command_class.__name__} uses unknown fix ID {fix_id!r}.")
    if fix_id in _COMMANDS and _COMMANDS[fix_id] is not command_class:
        raise SmartPcDiagError(f"Fix {fix_id} is registered twice.")
    _COMMANDS[fix_id] = command_class
    return command_class


def registered_fix_ids() -> list[str]:
    _load_builtin_fixes()
    return sorted(_COMMANDS)


def create_command(fix_id: str, context: FixContext) -> FixCommand:
    _load_builtin_fixes()
    command_class = _COMMANDS.get(fix_id)
    if command_class is None:
        raise SmartPcDiagError(f"No command is registered for {fix_id}.")
    return command_class(context)


def _load_builtin_fixes() -> None:
    from . import fixes  # noqa: F401  importing the package registers every fix
