"""Every call a page makes into project modules matches the callee's signature.

A page script and the helpers it calls must change together. This test reads each page
under views/, finds calls such as ``quality_ui.explorer_table(..., selected=...)`` on
modules imported from ``core``, ``state``, or ``ui``, and binds the call's positional
arguments and keyword names to the current signature. A renamed or missing parameter
fails here, before a page raises ``TypeError`` at runtime.
"""

import ast
import importlib
import inspect
from pathlib import Path

import pytest

PROJECT_PACKAGES = ("core", "state", "ui")
VIEWS = sorted(Path(__file__).resolve().parents[2].joinpath("views").glob("*_page.py"))


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except ImportError:
        return None  # a class or function imported from a module, not a module


def project_aliases(tree: ast.Module) -> dict[str, str]:
    """Local names bound to project modules: ``from ui import quality as quality_ui``."""
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in PROJECT_PACKAGES:
                package = importlib.import_module(node.module)
                for name in node.names:
                    module = f"{node.module}.{name.name}"
                    attribute = getattr(package, name.name, None)
                    if inspect.ismodule(attribute) or inspect.ismodule(_try_import(module)):
                        aliases[name.asname or name.name] = module
        elif isinstance(node, ast.Import):
            for name in node.names:
                if name.name.split(".")[0] in PROJECT_PACKAGES:
                    aliases[name.asname or name.name] = name.name
    return aliases


def project_calls(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases = project_aliases(tree)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in aliases
        ):
            yield aliases[node.func.value.id], node.func.attr, node


@pytest.mark.parametrize("path", VIEWS, ids=lambda path: path.stem)
def test_page_calls_match_the_current_signatures(path: Path) -> None:
    checked = 0
    for module_name, attribute, call in project_calls(path):
        target = getattr(importlib.import_module(module_name), attribute)
        if not callable(target) or inspect.isclass(target):
            continue
        if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
            keyword.arg is None for keyword in call.keywords
        ):
            continue  # *args or **kwargs: cannot be checked statically
        signature = inspect.signature(target)
        try:
            signature.bind(
                *([None] * len(call.args)), **{keyword.arg: None for keyword in call.keywords}
            )
        except TypeError as error:
            pytest.fail(
                f"{path.name}:{call.lineno} calls {module_name}.{attribute} with arguments "
                f"that do not match {attribute}{signature}: {error}"
            )
        checked += 1
    assert checked or path.stem != "quality_page"


def test_the_quality_page_explorer_call_is_checked() -> None:
    path = next(path for path in VIEWS if path.stem == "quality_page")
    calls = {(module, attribute) for module, attribute, _ in project_calls(path)}
    assert ("ui.quality", "explorer_table") in calls
