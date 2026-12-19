"""NFR-MNT-001: lower layers never import higher layers.

Reads every module's import statements with ``ast`` and checks them against
the layer order. Runs as a normal unit test, so a wrong import fails CI.
"""
import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "smart_pc_diag"

# Higher number = higher layer. Modules may import their own level or lower.
LEVEL = {
    "common": 0, "config": 0,
    "audit": 1, "windows": 1, "knowledge": 1,
    "collection": 2,
    "diagnosis": 3, "remediation": 3,
    "application": 4,
    "presentation": 5, "__main__": 5,
}

# Allowed same-level exceptions taken from SRS Figure 2.
FORBIDDEN_SIDEWAYS = {("diagnosis", "remediation"), ("remediation", "diagnosis"),
                      ("remediation", "collection")}


def _layer_of(path: Path) -> str | None:
    parts = path.relative_to(PACKAGE).with_suffix("").parts
    return parts[0] if parts[0] != "__init__" else None


def _imported_layers(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    own = path.relative_to(PACKAGE).parts
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: resolve against the module's package
                base = list(own[:-1])[: len(own) - node.level] if node.level > 1 else list(own[:-1])
                target = (base + (node.module.split(".") if node.module else []))
            elif node.module and node.module.startswith("smart_pc_diag"):
                target = node.module.split(".")[1:]
            else:
                continue
            if target:
                found.add(target[0])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("smart_pc_diag."):
                    found.add(alias.name.split(".")[1])
    return found


MODULES = sorted(p for p in PACKAGE.rglob("*.py") if _layer_of(p))


@pytest.mark.parametrize("path", MODULES, ids=lambda p: str(p.relative_to(PACKAGE)))
def test_no_upward_imports(path):
    layer = _layer_of(path)
    for imported in _imported_layers(path):
        if imported not in LEVEL or imported == layer:
            continue
        assert LEVEL[imported] <= LEVEL[layer], f"{layer} must not import {imported}"
        assert (layer, imported) not in FORBIDDEN_SIDEWAYS, f"{layer} must not import {imported}"
