"""Architectural fitness tests for the layer boundaries.

S1.1.3's acceptance criterion is "no `services/` module imports a DB driver
directly". That is an architectural property, and architectural properties rot
silently — one convenient import during a late-night fix and the boundary is
gone, with nothing failing. These assert it the same way the provider seam is
asserted in `CLAUDE.md`: in the suite, where a violation is visible.
"""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

#: Packages that mean "this module is doing its own SQL".
DB_MODULES = {"sqlalchemy", "asyncpg", "psycopg", "psycopg2", "alembic"}


def _imported_roots(path: Path) -> set[str]:
    """Return the top-level package names a module imports.

    Args:
        path: Python file to inspect.

    Returns:
        Root package names, e.g. `{"sqlalchemy", "src"}`.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def _modules_under(package: str) -> list[Path]:
    return sorted(p for p in (SRC / package).rglob("*.py") if "__pycache__" not in p.parts)


def test_there_are_services_to_check() -> None:
    """Guard against the suite passing because the glob found nothing."""
    assert len(_modules_under("services")) > 10


@pytest.mark.parametrize("module", _modules_under("services"), ids=lambda p: p.name)
def test_no_service_imports_a_db_driver(module: Path) -> None:
    """The S1.1.3 acceptance criterion.

    Services go through `repositories/`. Reaching for SQLAlchemy here would put
    query construction next to business logic and make the service untestable
    without a database.
    """
    offenders = _imported_roots(module) & DB_MODULES

    assert not offenders, (
        f"{module.relative_to(SRC)} imports {sorted(offenders)} directly. "
        "Use a repository from src/repositories/ instead."
    )


@pytest.mark.parametrize("module", _modules_under("api"), ids=lambda p: p.name)
def test_no_route_imports_a_db_driver(module: Path) -> None:
    """Same boundary one layer up: routes orchestrate, they do not query."""
    offenders = _imported_roots(module) & DB_MODULES

    assert not offenders, f"{module.relative_to(SRC)} imports {sorted(offenders)} directly"


def test_repositories_do_not_import_services() -> None:
    """Dependencies point one way. A repository reaching back into a service
    would make the layering circular and the import order fragile."""
    offenders = [
        module.relative_to(SRC)
        for module in _modules_under("repositories")
        if any(
            line.startswith("from src.services") or line.startswith("import src.services")
            for line in module.read_text(encoding="utf-8").splitlines()
        )
    ]

    assert not offenders, f"repositories importing services: {offenders}"
