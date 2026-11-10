"""Module boundaries from ARCHITECTURE.md (section 5) and the page registry."""

import ast
import importlib
import re
import sys
from pathlib import Path

import pytest

FORBIDDEN_IMPORTS = {
    "core": {"streamlit", "pages", "ui", "state"},
    "ui": {"state", "pages"},
    "state": {"pages", "ui"},
}

# Import is the default page and is served at the root URL (empty url_path).
EXPECTED_PAGES = [
    ("import_page", "Import", ""),
    ("profiling_page", "Profiling", "profiling"),
    ("quality_page", "Quality", "quality"),
    ("cleaning_page", "Cleaning", "cleaning"),
    ("analysis_page", "Analysis", "analysis"),
    ("export_page", "Export", "export"),
]

MATERIAL_ICON = re.compile(r"^:material/[a-z_]+:$")


def imported_top_level_modules(source: Path) -> set[str]:
    """Return the top-level names of all absolute imports in a Python file."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_import_scanner_detects_imports(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import streamlit as st\nfrom state.session_manager import x\nfrom . import y\n",
        encoding="utf-8",
    )
    assert imported_top_level_modules(sample) == {"streamlit", "state"}


@pytest.mark.parametrize("package", sorted(FORBIDDEN_IMPORTS))
def test_package_respects_dependency_rules(project_root: Path, package: str) -> None:
    files = sorted((project_root / package).rglob("*.py"))
    assert files, f"{package}/ contains no Python files"
    violations = {
        str(path.relative_to(project_root)): sorted(
            imported_top_level_modules(path) & FORBIDDEN_IMPORTS[package]
        )
        for path in files
    }
    assert {path: names for path, names in violations.items() if names} == {}


def test_core_subpackages_exist(project_root: Path) -> None:
    for name in (
        "common",
        "ingestion",
        "profiling",
        "quality",
        "cleaning",
        "analysis",
        "exporting",
    ):
        assert (project_root / "core" / name / "__init__.py").is_file()


def test_pages_are_registered_in_approved_order() -> None:
    app = importlib.import_module("app")
    registered = [module.__name__ for module in app.PAGE_MODULES]
    assert registered == [f"pages.{module}" for module, _, _ in EXPECTED_PAGES]


def test_page_scripts_resolve_to_existing_files(project_root: Path) -> None:
    app = importlib.import_module("app")
    scripts = [app.page_script(module) for module in app.PAGE_MODULES]
    assert scripts == [f"pages/{module}.py" for module, _, _ in EXPECTED_PAGES]
    assert all((project_root / script).is_file() for script in scripts)


def test_importing_app_has_no_streamlit_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Importing app.py must not configure, navigate, or render anything."""
    import streamlit as st

    calls: list[str] = []
    for name in ("set_page_config", "navigation", "title", "markdown"):
        monkeypatch.setattr(st, name, lambda *args, _name=name, **kwargs: calls.append(_name))
    monkeypatch.delitem(sys.modules, "app", raising=False)
    importlib.import_module("app")
    assert calls == []


@pytest.mark.parametrize(("module_name", "title", "url_path"), EXPECTED_PAGES)
def test_page_module_metadata(module_name: str, title: str, url_path: str) -> None:
    module = importlib.import_module(f"pages.{module_name}")
    assert title == module.TITLE
    assert url_path == module.URL_PATH
    assert MATERIAL_ICON.match(module.ICON)
    assert module.DESCRIPTION.strip()
    assert callable(module.render)
    assert len(module.PLANNED_CAPABILITIES) >= 3


def test_page_icons_and_paths_are_unique() -> None:
    modules = [importlib.import_module(f"pages.{name}") for name, _, _ in EXPECTED_PAGES]
    assert len({module.ICON for module in modules}) == len(modules)
    assert len({module.URL_PATH for module in modules}) == len(modules)
