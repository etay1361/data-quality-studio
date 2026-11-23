"""Quality Impact section of the Cleaning page (PRODUCT_SPEC.md, section 7): Milestone 6C.

Compares Original with the current Cleaned data: four counts with their differences and
missing cells per column (``core.cleaning.impact``, shown by ``ui.impact``).

Caching: the counts of each dataset are kept under a dataset-scoped key, labelled with
the dataset ID and version they were computed from: one entry for Original and one for
the current Cleaned version (replaced when the version changes). Only the small counts
are kept, never data. Versions are never reused and change with every change of the
Cleaned data (Apply, Restore, and a Reset that changes it), so a kept entry is never
stale, and reruns that change nothing (paging, previewing, typing) count nothing again.
A new import clears the cache with the other dataset-scoped work.

Counting only reads isolated copies: the Cleaned copy the page already holds, and a copy
of Original that is made only when Original has not been counted yet.
"""

import logging
from typing import Any, Final

import streamlit as st

from core.cleaning.impact import compare, quality_counts
from core.common.cleaning_types import QualityCounts, QualityMetric
from core.common.data_types import DatasetSource
from state import dataset_manager, session_manager
from ui import impact as impact_ui

CACHE_KEY: Final = session_manager.dataset_scoped_key("cleaning.impact")

logger = logging.getLogger(__name__)


def render(store: Any, cleaned: dataset_manager.SourceData) -> None:
    st.subheader("Quality Impact")
    original = dataset_manager.get_source(store, DatasetSource.ORIGINAL)
    st.caption(
        f"{original.label} compared with {cleaned.label}, counted from the data itself. "
        "Missing cells are actual missing values (placeholder text such as N/A is not "
        "counted); duplicate rows repeat an earlier identical row. These are counts, not "
        "a quality score."
    )
    try:
        impact = compare(_counts(store, original), _counts(store, cleaned))
    except Exception:  # an unexpected failure must not break the Cleaning page
        logger.exception("Quality impact failed for %s", cleaned.label)
        st.error(
            "The quality impact could not be computed because of an unexpected error. "
            "The data was not changed.",
            icon=":material/error:",
        )
        return
    if all(impact.difference(metric) == 0 for metric in QualityMetric):
        st.info("These counts are the same in Original and Cleaned.", icon=":material/info:")
    impact_ui.metric_cards(impact)
    st.markdown("**Missing cells by column**")
    impact_ui.missing_by_column(impact)


def _counts(store: Any, selected: dataset_manager.SourceData) -> QualityCounts:
    """The counts of ``selected``, computed once per dataset, source, and version."""
    cache = store.setdefault(CACHE_KEY, {})
    label = (selected.dataset_id, selected.source, selected.version)
    entry = cache.get(selected.source)
    if entry is not None and entry[0] == label:
        return entry[1]
    counts = quality_counts(selected.data)
    cache[selected.source] = (label, counts)  # replaces the counts of an older version
    return counts
