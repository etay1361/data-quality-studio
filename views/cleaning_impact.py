"""Quality Impact section of the Cleaning page (PRODUCT_SPEC.md, section 7).

Compares Original with the current Cleaned data, one quality dimension at a time:
Overview (the default: four counts), Missing values, Duplicates, Validity (the enabled
custom rules of the Quality page, evaluated on both), Consistency (the Inconsistent Text
and Mixed Types checks' issues per column), and Structure. The
dimension and its filters are widgets whose keys include the dataset ID, so they start
afresh for another dataset. Calculations are in ``core.cleaning.impact`` and
``core.cleaning.impact_checks``; presentation in ``ui.impact``, ``ui.impact_structure``,
``ui.impact_validity``, and ``ui.impact_consistency``.

Caching: each source has one entry under a dataset-scoped key, labelled with the dataset
ID, source, and version it was computed from, holding compact results only (counts,
never data). Each part (counts, duplicates, column types, consistency) is computed the
first time a dimension needs it; rule results are kept per rule ID and revision, so only rules not
yet evaluated on that version are evaluated, and an edited rule (a new revision) is
evaluated again while results of edited or deleted rules are dropped. Versions are
never reused and change with every change of the Cleaned data (Apply, Restore, and a
Reset that changes it), so an entry is replaced when the version changes and is never
stale; reruns that change nothing (switching dimensions, filtering, paging) compute
nothing again. A new import clears the cache
with the other dataset-scoped work.

Computing only reads isolated copies: the Cleaned copy the page already holds, and a
copy of Original that is made only when a part of Original is not cached yet.
"""

import logging
from collections.abc import Callable
from typing import Any, Final

import pandas as pd
import streamlit as st

from core.cleaning.impact import (
    column_types,
    compare,
    duplicate_counts,
    quality_counts,
    structure_changes,
)
from core.cleaning.impact_checks import (
    compare_consistency,
    compare_rules,
    consistency_counts,
    rule_check,
    rule_key,
)
from core.common.data_types import DatasetSource
from core.common.diagnostics import log_failure
from core.common.impact_types import QualityDimension, RuleCheck
from core.common.quality_types import SourceIdentity
from core.common.rule_types import QualityRule
from state import dataset_manager, quality_manager, session_manager
from ui import impact as impact_ui
from ui import impact_consistency, impact_structure, impact_validity

CACHE_KEY: Final = session_manager.dataset_scoped_key("cleaning.impact")
WIDGET_PREFIX: Final = "cleaning.impact"
PARTS: Final[dict[str, Callable[[pd.DataFrame], Any]]] = {
    "counts": quality_counts,
    "duplicates": duplicate_counts,
    "types": column_types,
    "consistency": consistency_counts,
}

logger = logging.getLogger(__name__)


def render(store: Any, cleaned: dataset_manager.SourceData) -> None:
    st.subheader("Quality Impact")
    original = dataset_manager.get_source(store, DatasetSource.ORIGINAL)
    st.caption(
        f"{original.label} compared with {cleaned.label}, counted from the data itself. "
        "These are counts, not a quality score."
    )
    key = f"{WIDGET_PREFIX}.{cleaned.dataset_id}"
    dimension = st.segmented_control(
        "Quality dimension",
        tuple(QualityDimension),
        format_func=lambda option: QualityDimension(option).label,
        default=QualityDimension.OVERVIEW,
        required=True,
        key=f"{key}.dimension",
    )
    dimension = QualityDimension(dimension or QualityDimension.OVERVIEW)
    try:
        _render_dimension(store, dimension, original, cleaned, key)
    except Exception as error:  # an unexpected failure must not break the Cleaning page
        log_failure(
            logger, "Quality impact (%s) failed for %s", dimension, cleaned.label, error=error
        )
        st.error(
            "The quality impact could not be computed because of an unexpected error. "
            "The data was not changed.",
            icon=":material/error:",
        )


def _render_dimension(
    store: Any,
    dimension: QualityDimension,
    original: dataset_manager.SourceData,
    cleaned: dataset_manager.SourceData,
    key: str,
) -> None:
    def both(part: str) -> tuple[Any, Any]:
        return _part(store, original, part), _part(store, cleaned, part)

    if dimension in (QualityDimension.OVERVIEW, QualityDimension.MISSING_VALUES):
        impact = compare(*both("counts"))
        if dimension is QualityDimension.OVERVIEW:
            impact_ui.overview(impact)
        else:
            impact_ui.missing_values(impact, key=f"{key}.missing")
    elif dimension is QualityDimension.DUPLICATES:
        impact_structure.duplicates(*both("duplicates"))
    elif dimension is QualityDimension.VALIDITY:
        rules = quality_manager.list_rules(store)
        enabled = [rule for rule in rules if rule.enabled]
        comparisons = compare_rules(
            enabled, _rule_checks(store, original, enabled), _rule_checks(store, cleaned, enabled)
        )
        impact_validity.validity(comparisons, disabled=len(rules) - len(enabled))
    elif dimension is QualityDimension.CONSISTENCY:
        with st.spinner("Checking consistency…"):
            changes = compare_consistency(*both("consistency"))
        impact_consistency.consistency(changes, key=f"{key}.consistency")
    else:
        before, after = both("counts")
        impact_structure.structure(
            structure_changes(*both("types")),
            rows=(before.rows, after.rows),
            columns=(before.columns, after.columns),
        )


def _parts(store: Any, selected: dataset_manager.SourceData) -> dict[str, Any]:
    """The cached parts of ``selected``'s current version (a new version starts empty)."""
    cache = store.setdefault(CACHE_KEY, {})
    label = (selected.dataset_id, selected.source, selected.version)
    entry = cache.get(selected.source)
    if entry is None or entry[0] != label:
        entry = (label, {})  # an older version's results are dropped
        cache[selected.source] = entry
    return entry[1]


def _rule_checks(
    store: Any, selected: dataset_manager.SourceData, rules: list[QualityRule]
) -> dict[tuple[str, int], RuleCheck]:
    """Each rule's compact result on ``selected``, evaluating only rules not cached yet."""
    parts = _parts(store, selected)
    cached = parts.get("rules", {})
    wanted = {rule_key(rule): rule for rule in rules}
    checks = {key: check for key, check in cached.items() if key in wanted}  # drop stale
    missing = [rule for key, rule in wanted.items() if key not in checks]
    if missing:
        identity = SourceIdentity(selected.dataset_id, selected.source, selected.version)
        for rule in missing:
            checks[rule_key(rule)] = rule_check(rule, selected.data, identity)
    parts["rules"] = checks
    return checks


def _part(store: Any, selected: dataset_manager.SourceData, part: str) -> Any:
    """One compact result of ``selected``, computed once per dataset, source, and version."""
    parts = _parts(store, selected)
    if part not in parts:
        parts[part] = PARTS[part](selected.data)
    return parts[part]
