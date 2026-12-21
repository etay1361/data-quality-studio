"""Module boundaries from ARCHITECTURE.md (section 5) and the page registry."""

import ast
import importlib
import re
import sys
import tomllib
from pathlib import Path

import pytest

from core.ingestion.file_reader import MAX_FILE_SIZE_MB

FORBIDDEN_IMPORTS = {
    "core": {"streamlit", "views", "ui", "state"},
    "ui": {"state", "views"},
    "state": {"views", "ui"},
}

# Home is the default page and is served at the root URL (empty url_path); the six
# workflow stages follow it in order (Version 1.1.0).
EXPECTED_PAGES = [
    ("home_page", "Home", ""),
    ("import_page", "Import", "import"),
    ("profiling_page", "Profiling", "profiling"),
    ("quality_page", "Quality", "quality"),
    ("cleaning_page", "Cleaning", "cleaning"),
    ("analysis_page", "Analysis", "analysis"),
    ("export_page", "Export", "export"),
]

# Pages that are still placeholders for future phases list their planned capabilities.
PLACEHOLDER_PAGES = {name for name, _, _ in EXPECTED_PAGES} - {
    "home_page",
    "import_page",
    "profiling_page",
    "quality_page",
    "cleaning_page",
    "analysis_page",
    "export_page",
}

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


def imported_modules(source: Path) -> set[str]:
    """Return the full dotted names of all absolute imports in a Python file."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module)
    return names


def test_ui_uses_only_core_common_contracts(project_root: Path) -> None:
    """ARCHITECTURE.md, section 5: ui/ may import Streamlit and core/common/ only."""
    violations = {
        str(path.relative_to(project_root)): sorted(
            name
            for name in imported_modules(path)
            if name.startswith("core") and not name.startswith("core.common")
        )
        for path in sorted((project_root / "ui").rglob("*.py"))
    }
    assert {path: names for path, names in violations.items() if names} == {}


def test_application_never_imports_the_sample_generator(project_root: Path) -> None:
    """ARCHITECTURE.md, section 3: the generator is a development tool only."""
    sources = [project_root / "app.py"]
    for package in ("core", "state", "ui", "views"):
        sources.extend(sorted((project_root / package).rglob("*.py")))
    importers = [
        str(path.relative_to(project_root))
        for path in sources
        if "scripts" in imported_top_level_modules(path)
    ]
    assert importers == []


def test_streamlit_upload_limit_matches_the_server_side_limit(project_root: Path) -> None:
    config = tomllib.loads((project_root / ".streamlit" / "config.toml").read_text("utf-8"))
    assert config["server"]["maxUploadSize"] == MAX_FILE_SIZE_MB == 20


def test_no_streamlit_pages_directory(project_root: Path) -> None:
    """A ``pages/`` folder next to app.py would enable Streamlit's legacy multipage mode.

    In that mode a fresh server runs page scripts directly (for example at
    ``/import_page``), bypassing app.py's navigation, sidebar, and session setup.
    Page modules therefore live in ``views/`` (ARCHITECTURE.md, section 3).
    """
    assert not (project_root / "pages").exists()
    assert (project_root / "views" / "__init__.py").is_file()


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
    assert registered == [f"views.{module}" for module, _, _ in EXPECTED_PAGES]


def test_home_is_the_only_default_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """build_pages registers the seven pages in order, with Home (served at the root URL)
    as the default page for a new session and every other page at its own path."""
    import streamlit as st

    app = importlib.import_module("app")
    calls: list[dict] = []
    monkeypatch.setattr(st, "Page", lambda script, **kwargs: calls.append(kwargs) or script)
    scripts = app.build_pages()
    assert scripts == [f"views/{module}.py" for module, _, _ in EXPECTED_PAGES]
    assert [call["title"] for call in calls] == [title for _, title, _ in EXPECTED_PAGES]
    assert [call["default"] for call in calls] == [True] + [False] * (len(EXPECTED_PAGES) - 1)
    assert [call["url_path"] for call in calls] == [None] + [
        path for _, _, path in EXPECTED_PAGES[1:]
    ]


def test_page_scripts_resolve_to_existing_files(project_root: Path) -> None:
    app = importlib.import_module("app")
    scripts = [app.page_script(module) for module in app.PAGE_MODULES]
    assert scripts == [f"views/{module}.py" for module, _, _ in EXPECTED_PAGES]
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
    module = importlib.import_module(f"views.{module_name}")
    assert title == module.TITLE
    assert url_path == module.URL_PATH
    assert MATERIAL_ICON.match(module.ICON)
    assert module.DESCRIPTION.strip()
    assert callable(module.render)
    if module_name in PLACEHOLDER_PAGES:
        assert len(module.PLANNED_CAPABILITIES) >= 3


def test_page_icons_and_paths_are_unique() -> None:
    modules = [importlib.import_module(f"views.{name}") for name, _, _ in EXPECTED_PAGES]
    assert len({module.ICON for module in modules}) == len(modules)
    assert len({module.URL_PATH for module in modules}) == len(modules)
