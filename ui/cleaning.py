"""Presentation pieces of the Cleaning page (PRODUCT_SPEC.md, section 7).

Everything here displays a ``CleaningPreview`` computed by the cleaning pipeline; nothing
transforms data. Column names and values come from user files, so text is shown with
``components.literal`` or in dataframes, never interpolated into Markdown.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC
from typing import Final

import numpy as np
import pandas as pd
import streamlit as st

from core.common.cleaning_types import (
    AppliedChanges,
    ChangeSummary,
    CleaningPreview,
    DateReading,
    HistoryEntry,
)
from ui import components
from ui.quality_rules import natural_text
from ui.styles import EMPHASIS_BACKGROUNDS, HIGHLIGHT_BACKGROUNDS

SAMPLE_HEIGHT: Final = 300  # pixels: about ten rows, the rest scrolls
COLUMN_SUMMARY_LIMIT: Final = 3  # column names in a step's title; the rest are counted
_HIDDEN_SETTINGS: Final = frozenset({"warnings", "approximation_examples", "examples"})
# Fill methods whose fill value is calculated (not entered, not an existing value), and
# the decimals such a value is shown with. The stored value keeps its full precision.
CALCULATED_FILL_METHODS: Final = frozenset({"mean", "median"})
STATISTIC_DECIMALS: Final = 2

# Affected columns and rows are shaded with the theme's blue (the info colour), at the
# same subtle opacity as every other table highlight; cells whose values change get a
# stronger tint of the same blue. The header cannot be shaded in ``st.dataframe``, so
# affected columns are also marked in their header (never colour alone).
AFFECTED_MARK: Final = "✎"
AFFECTED_BACKGROUND: Final = f"background-color: {HIGHLIGHT_BACKGROUNDS['info']}"
CHANGED_BACKGROUND: Final = f"background-color: {EMPHASIS_BACKGROUNDS['info']}"
# Actions that only remove whole rows: their columns are checked, never changed.
ROW_REMOVAL_TYPES: Final = frozenset({"drop_missing_rows", "remove_duplicate_rows"})


def change_lines(summary: ChangeSummary, changes_data: bool) -> list[str]:
    """Plain sentences saying what the action changes (rows, columns, values)."""
    if not changes_data:
        return ["Nothing changes: the current data already looks like this."]
    lines = []
    if summary.rows_removed:
        lines.append(
            f"Removes {summary.rows_removed:,} of {summary.rows_before:,} "
            f"{_plural(summary.rows_before, 'row')}; {summary.rows_after:,} remain."
        )
    removed, added = summary.columns_removed, summary.columns_added
    if removed and added and len(removed) == len(added):
        pairs = ", ".join(f"{old} → {new}" for old, new in zip(removed, added, strict=True))
        lines.append(f"Renames {_plural(len(removed), 'column')}: {pairs}.")
    else:
        if removed:
            lines.append(f"Removes {_plural(len(removed), 'column')}: {', '.join(removed)}.")
        if added:
            lines.append(f"Adds {_plural(len(added), 'column')}: {', '.join(added)}.")
    if summary.cells_changed:
        text = f"Changes {summary.cells_changed:,} {_plural(summary.cells_changed, 'value')}"
        if summary.cells_set_missing:
            text += f" ({summary.cells_set_missing:,} become missing)"
        lines.append(text + ".")
    if not lines:
        lines.append(
            "Changes how values are stored (for example their type), not which values there are."
        )
    return lines


def settings_frame(params: Mapping[str, object]) -> pd.DataFrame:
    """The resolved settings as a two-column table of text (one row per setting).

    Statistics the action calculated itself (a mean or median fill value) are shown
    with at most ``STATISTIC_DECIMALS`` decimals; everything else, including values the
    user entered, is shown exactly. Only the text changes, never the settings.
    """
    rows = [
        (str(name), _setting_text(_shown_setting(params, name, value)))
        for name, value in params.items()
        if name not in _HIDDEN_SETTINGS
    ]
    return pd.DataFrame(rows, columns=["Setting", "Value"])


def statistic_text(value: object) -> object:
    """A calculated float as concise text (``21.833333333333332`` -> ``21.83``).

    Other values (integers, Booleans, text, dates, decimals) are returned unchanged.
    """
    if isinstance(value, float | np.floating) and np.isfinite(value):
        return components.format_number(float(value), decimals=STATISTIC_DECIMALS)
    return value


def _shown_setting(params: Mapping[str, object], name: str, value: object) -> object:
    if name == "fill_values" and params.get("method") in CALCULATED_FILL_METHODS:
        return {column: statistic_text(fill) for column, fill in dict(value).items()}
    return value


def approximation_frame(params: Mapping[str, object]) -> pd.DataFrame | None:
    """Examples of values that cannot be stored exactly, or None when there are none."""
    rows = [
        (str(column), _setting_text(before), exact, _setting_text(stored))
        for column, examples in dict(params.get("approximation_examples", {})).items()
        for before, exact, stored in examples
    ]
    if not rows:
        return None
    return pd.DataFrame(rows, columns=["Column", "Before", "Exact result", "Stored as"])


def affected_columns(preview: CleaningPreview) -> tuple[frozenset[str], frozenset[str]]:
    """Names of the columns the action affects, in the Before and the After sample.

    Targeted columns that exist on each side, plus removed columns (Before) and added
    columns (After): a rename marks the old name before and the new name after, a
    deletion marks the deleted columns before. Actions that only remove rows mark no
    column, since none of their columns change.
    """
    if preview.operation.operation_type in ROW_REMOVAL_TYPES:
        return frozenset(), frozenset()
    summary, targeted = preview.summary, set(preview.operation.columns)
    before = (targeted & set(summary.columns_before)) | set(summary.columns_removed)
    after = (targeted & set(summary.columns_after)) | set(summary.columns_added)
    return frozenset(before), frozenset(after)


def removed_rows(before: pd.DataFrame | None, after: pd.DataFrame | None) -> pd.Index:
    """Row labels shown in ``before`` but no longer in ``after`` (empty when unclear)."""
    if before is None or after is None or not before.index.is_unique:
        return pd.Index([])
    return before.index[~before.index.isin(after.index)]


def sample_styles(
    sample: pd.DataFrame,
    columns: Collection[str],
    other: pd.DataFrame | None,
    rows: Collection[object] = (),
) -> np.ndarray:
    """CSS for each cell of ``sample``, by position.

    Cells of ``columns`` (matched by name) and of the row labels ``rows`` get the
    affected tint; cells of ``columns`` whose value differs from the same row and
    column of ``other`` (the sample on the other side) get the stronger tint.
    """
    styles = np.full(sample.shape, "", dtype=object)
    rows = set(rows)
    for row, label in enumerate(sample.index):
        if label in rows:
            styles[row, :] = AFFECTED_BACKGROUND
    for position, name in enumerate(sample.columns):
        if str(name) not in columns:
            continue
        styles[:, position] = AFFECTED_BACKGROUND
        if other is not None:
            styles[_changed(sample.iloc[:, position], other, name), position] = CHANGED_BACKGROUND
    return styles


def styled_sample(
    sample: pd.DataFrame,
    columns: Collection[str],
    other: pd.DataFrame | None,
    rows: Collection[object] = (),
):
    """``sample`` ready for ``st.dataframe``: shaded and marked, and its column settings.

    Only presentation changes; ``sample`` itself is not modified. Samples whose row or
    column labels repeat cannot be styled cell by cell and are shown unshaded.
    """
    shown = components.display_frame(sample)
    if not (sample.index.is_unique and sample.columns.is_unique):
        return shown, {}
    styles = sample_styles(sample, columns, other, rows)
    styled = shown.style.apply(
        lambda part: pd.DataFrame(styles, index=part.index, columns=part.columns), axis=None
    ).format(natural_text)
    config = {
        str(name): st.column_config.Column(
            label=f"{AFFECTED_MARK} {name}",
            help=f"Affected by this action ({name}). Its cells are shaded; cells whose "
            "value changes are shaded more strongly.",
        )
        for name in sample.columns
        if str(name) in columns
    }
    return styled, config


APPLIED_PAGE_SIZE: Final = 25
COLUMN_CHANGE_LABELS: Final = {
    "values": "Values changed",
    "type": "Type changed (values equal)",
    "values and type": "Values and type changed",
    "removed": "Removed",
    "added": "Added",
}


def applied_metrics(changes: AppliedChanges) -> None:
    """The committed change in numbers: rows before and after, rows changed or removed,
    cells changed, and columns affected."""
    rows, changed, removed, cells, columns = st.columns(5)
    rows.metric(
        "Rows",
        f"{changes.rows_after:,}",
        delta=f"{changes.rows_after - changes.rows_before:+,}"
        if changes.rows_after != changes.rows_before
        else None,
        delta_color="off",
        help=f"{changes.rows_before:,} before this action, {changes.rows_after:,} now.",
    )
    changed.metric("Rows changed", f"{changes.rows_changed:,}" if changes.matched else "–")
    removed.metric("Rows removed", f"{changes.rows_removed:,}")
    cells.metric("Cells changed", f"{changes.cells_changed:,}" if changes.matched else "–")
    columns.metric("Columns affected", f"{len(changes.columns):,}")


def _change_label(change) -> str:
    if change.change != "renamed":
        return COLUMN_CHANGE_LABELS[change.change]
    label = f"Renamed from “{change.previous_name}”"
    if change.cells_changed:
        label += ", values changed"
    if change.type_before:
        label += ", type changed"
    return label


def column_changes_frame(changes: AppliedChanges) -> pd.DataFrame:
    """One row per affected column: what changed, its cells, and its type before and after."""
    return pd.DataFrame(
        {
            "Column": [change.column for change in changes.columns],
            "Change": [_change_label(change) for change in changes.columns],
            "Cells changed": [
                change.cells_changed
                if change.change not in ("removed", "added", "renamed") or change.cells_changed
                else None
                for change in changes.columns
            ],
            "Type before": [change.type_before or "" for change in changes.columns],
            "Type now": [change.type_after or "" for change in changes.columns],
        }
    ).astype({"Cells changed": "Int64"})


ORDER_LABELS: Final = {"day_first": "day first", "month_first": "month first"}


def date_reading_panel(reading: DateReading) -> None:
    """How one column reads as dates before converting (BUG-005): formats with counts,
    values waiting for a day/month order, invalid and missing values, and examples.
    Each value is counted once."""
    status = (
        ":material/check_circle: Ready to convert"
        if reading.ready
        else ":material/help: Choose the day/month order"
        if reading.needs_order
        else ":material/block: Cannot convert yet"
    )
    st.markdown(f"**{components.literal(reading.column)}** · {status}")
    rows = [(label, count) for label, count in reading.formats]
    if reading.awaiting_order:
        rows.append(("Slash dates waiting for the day/month order", reading.awaiting_order))
    if reading.invalid:
        rows.append(("Invalid (not converted)", reading.invalid))
    rows.append(("Missing (stay missing)", reading.missing))
    st.dataframe(
        pd.DataFrame(rows, columns=["Read as", "Values"]), hide_index=True, width="stretch"
    )
    notes = [
        f"{reading.convertible:,} of {reading.values:,} values convert"
        + (f", slash dates read {ORDER_LABELS[reading.order]}." if reading.order else ".")
    ]
    if reading.ambiguous:
        examples = ", ".join(
            f"“{text}” (row {row})" for row, text in reading.ambiguous_examples[:3]
        )
        notes.append(
            f"{reading.ambiguous:,} slash "
            f"{'date reads' if reading.ambiguous == 1 else 'dates read'} as two different "
            f"dates, for example {examples}"
            + (
                f"; read {ORDER_LABELS[reading.order]} as chosen."
                if reading.order
                else "; they are never guessed."
            )
        )
    evidence = []
    if reading.month_first_only:
        evidence.append(f"{reading.month_first_only:,} can only be read month first")
    if reading.day_first_only:
        evidence.append(f"{reading.day_first_only:,} can only be read day first")
    if evidence and reading.needs_order:
        notes.append(f"Of the slash dates, {' and '.join(evidence)}.")
    st.caption(components.literal(" ".join(notes)))
    if reading.invalid_examples:
        st.dataframe(
            pd.DataFrame(reading.invalid_examples, columns=["Row", "Value", "Why it is invalid"]),
            hide_index=True,
            width="stretch",
        )
    if reading.examples:
        st.dataframe(
            pd.DataFrame(reading.examples, columns=["Format", "Example value", "Date read"]),
            hide_index=True,
            width="stretch",
        )


def preview_panel(preview: CleaningPreview, *, applied: bool = False) -> None:
    """Show what the action does: a pending preview, or (``applied``) a committed one.

    Read-only either way: nothing here changes data or offers to apply anything.
    """
    title = "Applied" if applied else "Preview"
    st.markdown(f"**{title}:** {components.literal(preview.operation.describe())}")
    for line in change_lines(preview.summary, preview.changes_data):
        st.markdown(f"- {components.literal(line)}")
    if not preview.changes_data and not applied:
        st.info(
            "Applying this action would change nothing, so it adds no step and the Cleaned "
            "version stays the same.",
            icon=":material/info:",
        )
    for warning in preview.resolved_params.get("warnings", ()):
        st.warning(components.literal(warning), icon=":material/warning:")
    approximations = approximation_frame(preview.resolved_params)
    if approximations is not None:
        st.caption("Examples of values stored as the nearest value the column can hold")
        st.dataframe(approximations, hide_index=True, width="stretch")
    if preview.sample_before is not None or preview.sample_after is not None:
        _samples(preview)
    with st.expander("Settings used"):
        st.dataframe(settings_frame(preview.resolved_params), hide_index=True, width="stretch")


def _samples(preview: CleaningPreview) -> None:
    sample_before, sample_after = preview.sample_before, preview.sample_after
    columns_before, columns_after = affected_columns(preview)
    removed = pd.Index([])
    if preview.operation.operation_type in ROW_REMOVAL_TYPES:
        removed = removed_rows(sample_before, sample_after)
    before, after = st.columns(2)
    _sample(before, "Before", sample_before, columns_before, sample_after, removed)
    _sample(after, "After", sample_after, columns_after, sample_before)
    notes = [
        "At most 25 rows are shown, with their row labels: rows the action changes or "
        "removes first. Removed rows appear only before."
    ]
    if columns_before or columns_after:
        notes.append(
            f"Columns the action affects are marked {AFFECTED_MARK} and shaded blue; "
            "cells whose value changes are shaded more strongly."
        )
    if len(removed):
        notes.append("Shaded rows are the ones removed.")
    st.caption(" ".join(notes))


def _sample(
    container,
    title: str,
    sample: pd.DataFrame | None,
    columns: Collection[str],
    other: pd.DataFrame | None,
    rows: Collection[object] = (),
) -> None:
    container.markdown(f"**{title}**")
    if sample is None or sample.empty:
        container.caption("No rows.")
        return
    styled, config = styled_sample(sample, columns, other, rows)
    container.dataframe(styled, column_config=config, height=SAMPLE_HEIGHT, width="stretch")


def _changed(column: pd.Series, other: pd.DataFrame, name: object) -> np.ndarray:
    """Positions in ``column`` whose value differs from ``other``'s same row and column."""
    changed = np.zeros(len(column), dtype=bool)
    if name not in other.columns or not other.index.is_unique or not other.columns.is_unique:
        return changed
    matched = other.index.get_indexer(column.index)
    present = matched >= 0
    left = column[present].astype(object).reset_index(drop=True)
    right = other[name].iloc[matched[present]].astype(object).reset_index(drop=True)
    both_missing = np.asarray(left.isna() & right.isna(), dtype=bool)
    try:
        equal = np.asarray(left.eq(right).fillna(False), dtype=bool)
    except (TypeError, ValueError):
        equal = np.zeros(len(left), dtype=bool)
    changed[present] = ~(equal | both_missing)
    return changed


# --- Applied steps (read-only history) -------------------------------------------------


def column_summary(columns: Sequence[str]) -> str:
    """A short list of column names: the first few, then how many more."""
    shown = ", ".join(columns[:COLUMN_SUMMARY_LIMIT])
    more = len(columns) - COLUMN_SUMMARY_LIMIT
    return f"{shown} +{more:,} more" if more > 0 else shown


def step_title(entry: HistoryEntry, label: str) -> str:
    """An expander title such as ``#2 · Fill missing values · city · Current``.

    ``label`` is the action's display name. Column names come from user files, so the
    title is escaped for Markdown.
    """
    parts = [step_name(entry, label)]
    if not entry.is_initial and not entry.is_restorable:
        parts.append("restore point released")
    if entry.is_current:
        parts.append("Current")
    return components.literal(" · ".join(parts))


def step_name(entry: HistoryEntry, label: str) -> str:
    """A step as plain text, such as ``#2 · Fill missing values · city``."""
    if entry.is_initial:
        return "#0 · Original data"
    parts = [f"#{entry.index}", label]
    if entry.columns:
        parts.append(column_summary(entry.columns))
    return " · ".join(parts)


def restore_confirmation(target: str, discarded: Sequence[str], next_version: int) -> str:
    """What restoring to the step named ``target`` does, listing every step it discards."""
    count = len(discarded)
    return _confirmation(
        f"Restore the Cleaned data to step {components.literal(target)}?",
        f"This discards the {count:,} later {_plural(count, 'step')}:",
        discarded,
        "The Cleaned data becomes the data as it was right after that step, as version "
        f"{next_version:,}. You can apply new actions from there. Original is not changed.",
    )


def reset_confirmation(discarded: Sequence[str], next_version: int) -> str:
    """What resetting to Original does, listing every applied step it discards."""
    count = len(discarded)
    return _confirmation(
        "Reset the Cleaned data to Original?",
        f"This discards all {count:,} applied {_plural(count, 'step')}:",
        discarded,
        "The Cleaned data becomes equal to Original again, as version "
        f"{next_version:,} (the version stays the same if it already equals Original). "
        "Original is not changed.",
    )


def _confirmation(question: str, intro: str, discarded: Sequence[str], outcome: str) -> str:
    steps = "\n".join(f"- {components.literal(name)}" for name in discarded)
    return (
        f"**{question}**\n\n{intro}\n\n{steps}\n\n{outcome} Discarded steps cannot be brought back."
    )


def step_facts(entry: HistoryEntry, current_version: int) -> list[str]:
    """When the step was made, the version it created, and whether it is current.

    A step records the Cleaned version its data received when it was created. When the
    step became current again later (after a Restore or Reset), the current Cleaned
    version is newer, and both are stated.
    """
    stamp = f"{entry.applied_at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC"
    if entry.is_initial:
        facts = [f"The data as imported: Cleaned version {entry.version:,}, recorded {stamp}."]
    else:
        facts = [f"Created Cleaned version {entry.version:,} · applied {stamp}."]
    if entry.is_current:
        if current_version == entry.version:
            facts.append("This is the current Cleaned data.")
        else:
            facts.append(
                f"This is the current Cleaned data, now version {current_version:,}: it got a "
                f"new version when it became current again after version {entry.version:,}."
            )
    return facts


def step_details(entry: HistoryEntry, current_version: int) -> None:
    """The read-only details of one history step (inside its expander)."""
    st.markdown(components.literal(entry.description))
    for fact in step_facts(entry, current_version):
        st.caption(fact)
    if entry.is_initial:
        return
    if not entry.is_restorable:
        st.info(
            "This step's restore point was released to free memory, so its data can no "
            "longer be restored. The step stays listed with what it changed.",
            icon=":material/history_toggle_off:",
        )
    if entry.columns:
        st.markdown(f"**Columns:** {components.literal(', '.join(entry.columns))}")
    if entry.summary is not None:
        for line in change_lines(entry.summary, True):
            st.markdown(f"- {components.literal(line)}")
    for warning in entry.resolved_params.get("warnings", ()):
        st.warning(components.literal(warning), icon=":material/warning:")
    approximations = approximation_frame(entry.resolved_params)
    if approximations is not None:
        st.caption("Examples of values stored as the nearest value the column can hold")
        st.dataframe(approximations, hide_index=True, width="stretch")
    st.caption("Settings used")
    st.dataframe(settings_frame(entry.resolved_params), hide_index=True, width="stretch")


def _setting_text(value: object) -> str:
    if isinstance(value, Mapping):
        return "; ".join(f"{key}: {_setting_text(item)}" for key, item in value.items()) or "–"
    if isinstance(value, tuple | list):
        return ", ".join(_setting_text(item) for item in value) or "–"
    if value is None:
        return "–"
    return str(value)


def _plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"
