"""The inner layers (domain, ports, services) must not depend on adapters or the web framework.

See design spec §9.2: dependencies point inward, and only the composition root knows concrete classes.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "export_service"
INNER_LAYERS = ("domain", "ports", "services")
FORBIDDEN = (
    "export_service.adapters",
    "export_service.web",
    "export_service.worker",
    "export_service.container",
    "export_service.main",
    "fastapi",
    "starlette",
    "uvicorn",
)


def imported_modules(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def is_forbidden(module: str) -> bool:
    return any(module == banned or module.startswith(banned + ".") for banned in FORBIDDEN)


@pytest.mark.parametrize("layer", INNER_LAYERS)
def test_inner_layer_does_not_import_outer_layers(layer):
    sources = sorted((PACKAGE / layer).rglob("*.py"))
    assert sources, f"layer package '{layer}' is missing"

    violations = {
        str(source.relative_to(PACKAGE)): sorted(m for m in imported_modules(source) if is_forbidden(m))
        for source in sources
    }
    assert {path: mods for path, mods in violations.items() if mods} == {}
