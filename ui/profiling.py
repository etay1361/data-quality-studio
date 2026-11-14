"""Profiling presentation (PRODUCT_SPEC.md, section 5; DESIGN_SYSTEM.md, section 12).

Functions receive profile results as arguments and never read session state. Column
names and values are user data: they appear in tables and charts (rendered as plain
text) or through ``components.inline_code``.
"""

import math
from collections.abc import Sequence
from numbers import Integral

import pandas as pd
import streamlit as st

from core.common.data_types import (
    ColumnProfile,
    ConversionAction,
    DatasetProfile,
    DateSummary,
    Histogram,
    IdentifierSummary,
    MismatchCount,
    MismatchExample,
    MismatchReason,
    NumericSummary,
    SemanticInference,
    SemanticType,
    TopValues,
    ValueCount,
)
from ui import charts, components
from ui.styles import STATUS_BADGE_COLORS

OVERVIEW_ROW_PX = 35
PREVIEW_ROWS = 5
MISMATCH_PAGE_SIZE = 100  # full mismatch lists are shown one page at a time
FULL_RANGE = "Full Range"
FOCUSED_RANGE = "Focused Range (P1–P99)"
RANGE_OPTIONS = (FULL_RANGE, FOCUSED_RANGE)
IDENTIFIER_NOTE = (
    "Identifiers can legitimately repeat, for example one customer with several orders. "
    "A repeated identifier is not a duplicate row: rows that share an identifier can "
    "differ in every other column. Fully identical rows are counted under Duplicate rows "
    "in the overview."
)


# --- Dataset overview ----------------------------------------------------------------


def overview(profile: DatasetProfile) -> None:
    """KPI cards and the column type summary."""
    rows, columns, missing, duplicates = st.columns(4)
    rows.metric("Rows", f"{profile.row_count:,}", border=True)
    columns.metric("Columns", f"{profile.column_count:,}", border=True)
    missing.metric(
        "Missing cells",
        f"{profile.missing_cells:,}",
        border=True,
        help=f"{profile.missing_pct:.1f}% of all {profile.cell_count:,} cells.",
    )
    duplicates.metric(
        "Duplicate rows",
        f"{profile.duplicate_rows:,}",
        border=True,
        help=(
            "Rows identical to an earlier row. "
            f"{profile.duplicate_group_rows:,} rows belong to groups of identical rows."
        ),
    )
    st.caption(
        f"Missing cells: {profile.missing_pct:.1f}% of {profile.cell_count:,} cells. "
        f"Duplicate rows repeat an earlier row; {profile.duplicate_group_rows:,} rows are "
        "involved in duplicates."
    )

    stored, likely = st.columns(2)
    with stored:
        st.markdown("**Stored types**")
        st.dataframe(_type_frame(profile.stored_types), hide_index=True)
    with likely:
        st.markdown("**Likely types**")
        st.dataframe(_type_frame(profile.semantic_types), hide_index=True)


def _type_frame(counts) -> pd.DataFrame:
    return pd.DataFrame(
        {"Type": [item.label for item in counts], "Columns": [item.count for item in counts]}
    )


# --- Column overview -----------------------------------------------------------------


def filter_columns(columns: Sequence[ColumnProfile], query: str) -> list[ColumnProfile]:
    """Columns whose name contains ``query``, ignoring case and surrounding spaces."""
    needle = query.strip().casefold()
    return [column for column in columns if needle in column.name.casefold()]


def recognition_pct(semantic: SemanticInference) -> float | None:
    """The recognition percentage worth showing: only for inferred and Mixed types."""
    if semantic.inferred or semantic.semantic_type is SemanticType.MIXED:
        return semantic.recognition_pct
    return None


def column_overview_frame(columns: Sequence[ColumnProfile]) -> pd.DataFrame:
    """One row per column, for the searchable and sortable overview table."""
    return pd.DataFrame(
        {
            "#": [column.position for column in columns],
            "Column": [column.name for column in columns],
            "Stored type": [column.stored_kind.value for column in columns],
            "Likely type": [column.semantic.label for column in columns],
            "Recognized %": [recognition_pct(column.semantic) for column in columns],
            "Missing": [column.missing for column in columns],
            "Missing %": [column.missing_pct for column in columns],
            "Distinct": [column.distinct for column in columns],
            "Distinct %": [column.distinct_pct for column in columns],
        }
    )


def column_overview(columns: Sequence[ColumnProfile]) -> None:
    percent = "%.1f%%"
    st.dataframe(
        column_overview_frame(columns),
        hide_index=True,
        # Up to 20 columns without inner scrolling; larger datasets scroll in the table.
        height=OVERVIEW_ROW_PX * (min(len(columns), 20) + 1) + 3,
        placeholder="–",
        column_config={
            "#": st.column_config.NumberColumn(width="small"),
            "Recognized %": st.column_config.NumberColumn(
                format=percent,
                help="Share of non-missing values that match the likely type. "
                "Shown only when the type was inferred from the values (– otherwise).",
            ),
            "Missing": st.column_config.NumberColumn(format="localized"),
            "Missing %": st.column_config.NumberColumn(format=percent),
            "Distinct": st.column_config.NumberColumn(
                format="localized", help="Distinct non-missing values."
            ),
            "Distinct %": st.column_config.NumberColumn(
                format=percent, help="Distinct values as a share of non-missing values."
            ),
        },
    )


# --- Column details ------------------------------------------------------------------


def column_details(column: ColumnProfile, *, key: str) -> None:
    """Type, recognition, recommendation, and the statistics that fit the column.

    ``key`` prefixes the keys of the widgets inside (histogram range, mismatch page),
    so each column, source, and version keeps its own choices.
    """
    semantic = column.semantic
    with st.container(border=True):
        st.markdown(f"**{components.inline_code(column.name)}** · column {column.position}")
        _type_badges(semantic)
        values, missing, distinct = st.columns(3)
        values.metric("Values", f"{column.non_missing:,}", help="Non-missing values.")
        missing.metric("Missing", f"{column.missing:,}", help=f"{column.missing_pct:.1f}% of rows.")
        distinct.metric("Distinct", f"{column.distinct:,}", help="Distinct non-missing values.")

    _type_explanation(column, key=key)
    if column.recommendation is not None:
        st.info(recommendation_text(column), icon=":material/lightbulb:")

    if semantic.semantic_type is SemanticType.EMPTY:
        _empty_column()
    if column.identifier is not None:
        _identifier_panel(column.identifier)
    if column.numeric is not None:
        _numeric_panel(column, column.numeric, key=key)
    if column.dates is not None:
        _date_panel(column.dates, semantic)
    if column.top_values is not None:
        _top_values_panel(column.name, column.top_values)
    if column.value_classes:
        st.markdown("**Kinds of values**")
        st.caption("This column holds values of different kinds, as stored in the file.")
        st.dataframe(
            pd.DataFrame(
                {
                    "Kind": [item.value for item in column.value_classes],
                    "Count": [item.count for item in column.value_classes],
                    "Share %": [round(item.pct, 1) for item in column.value_classes],
                }
            ),
            hide_index=True,
        )


def _type_badges(semantic: SemanticInference) -> None:
    badges = st.container(horizontal=True, gap="small")
    badges.badge(
        f"Stored: {semantic.stored_kind.value}",
        icon=":material/storage:",
        color=STATUS_BADGE_COLORS["neutral"],
    )
    likely = semantic.label
    if semantic.ambiguous_date_order:
        likely += " (day/month order ambiguous)"
    if semantic.insufficient_data:
        likely += " (too few values to infer)"
    badges.badge(
        f"Likely: {likely}" if not semantic.inferred else likely,
        icon=":material/category:",
        color=STATUS_BADGE_COLORS["info" if semantic.inferred else "neutral"],
    )


def type_explanation_text(semantic: SemanticInference) -> list[str]:
    """Plain-language sentences explaining the likely type."""
    if semantic.insufficient_data:
        return [
            f"Only {semantic.evaluated:,} non-missing values: at least 5 are needed to "
            "infer a type from the values, so the column is treated as text."
        ]
    if semantic.semantic_type is SemanticType.IDENTIFIER:
        return [
            "The values look like identifiers or codes, so they are not treated as "
            "measurements or categories: " + "; ".join(semantic.identifier_signals) + "."
        ]
    if semantic.reference_type is None:
        return []
    what = (
        "numbers"
        if semantic.reference_type is SemanticType.NUMERIC
        else (
            f"dates in the format {semantic.date_format_label}"
            if semantic.date_format_label
            else "dates"
        )
    )
    sentences = [
        f"{semantic.recognized:,} of {semantic.evaluated:,} non-missing values "
        f"({semantic.recognition_pct:.1f}%) are {what}."
    ]
    if semantic.semantic_type is SemanticType.MIXED:
        sentences.append(
            "That is below the 90% needed for a likely type, so the column is reported as Mixed."
        )
    if semantic.ambiguous_date_order:
        sentences.append(
            "Every day value is 12 or less, so day/month order cannot be determined. "
            "Date statistics are not shown; the order must be chosen when converting."
        )
    return sentences


def _type_explanation(column: ColumnProfile, *, key: str) -> None:
    semantic = column.semantic
    sentences = type_explanation_text(semantic)
    if not sentences:
        return
    st.markdown(" ".join(sentences))
    if not semantic.mismatch_count:
        return
    st.markdown(mismatch_summary_text(semantic))
    st.caption(mismatch_scope_text(column))
    preview = column.mismatches[:PREVIEW_ROWS] or semantic.mismatch_examples
    _mismatch_table(preview)
    if len(column.mismatches) > len(preview):
        st.caption(
            f"Showing the first {len(preview)} of {semantic.mismatch_count:,} values that do "
            "not match. Open the full list below."
        )
        with st.expander(f"All {semantic.mismatch_count:,} values that do not match"):
            _mismatch_pages(column.mismatches, key=f"{key}.mismatch_page")


def mismatch_summary_text(semantic: SemanticInference) -> str:
    noun = "value does" if semantic.mismatch_count == 1 else "values do"
    reasons = ", ".join(f"{reason.count:,} {reason.label}" for reason in semantic.mismatch_reasons)
    return f"**{semantic.mismatch_count:,} {noun} not match:** {reasons}."


def mismatch_scope_text(column: ColumnProfile) -> str:
    """Make clear that missing values are not mismatches, and blank text is not missing."""
    text = (
        f"Missing values are not mismatches: the {column.missing:,} missing values are "
        "counted separately under Missing."
    )
    if any(reason.reason is MismatchReason.BLANK for reason in column.semantic.mismatch_reasons):
        text += " Blank text (only spaces) is a value, not a missing value, so it is listed."
    return text


def _mismatch_pages(mismatches: Sequence[MismatchExample], *, key: str) -> None:
    pages = page_count(len(mismatches))
    page = 1
    if pages > 1:
        page = int(
            st.number_input(f"Page (of {pages:,})", min_value=1, max_value=pages, step=1, key=key)
        )
    start, end = page_bounds(len(mismatches), page)
    st.caption(f"Values {start + 1:,}–{end:,} of {len(mismatches):,}, in row order.")
    _mismatch_table(mismatches[start:end])


def page_count(total: int, size: int = MISMATCH_PAGE_SIZE) -> int:
    return max(1, math.ceil(total / size))


def page_bounds(total: int, page: int, size: int = MISMATCH_PAGE_SIZE) -> tuple[int, int]:
    """0-based start and end (exclusive) of a 1-based page, clamped to the valid pages."""
    page = min(max(1, page), page_count(total, size))
    start = (page - 1) * size
    return start, min(total, start + size)


def _mismatch_table(mismatches: Sequence[MismatchExample]) -> None:
    st.dataframe(
        mismatch_frame(mismatches),
        hide_index=True,
        column_config={
            "Row": st.column_config.NumberColumn(
                width="small", help="Position in the selected dataset, counting from 1."
            ),
            "Index label": st.column_config.TextColumn(
                width="small", help="The row's label in the dataset's index."
            ),
        },
    )


def mismatch_frame(mismatches: Sequence[MismatchExample]) -> pd.DataFrame:
    """Row (1-based position in the dataset), value, and reason of mismatching values.

    When a row's index label differs from its position (a dataset without a default
    index), the label is shown as well, so rows can be found either way.
    """
    data: dict[str, list] = {"Row": [item.position + 1 for item in mismatches]}
    if any(not _label_is_position(item.row, item.position) for item in mismatches):
        data["Index label"] = [str(item.row) for item in mismatches]
    data["Value"] = [quoted(item.value) for item in mismatches]
    data["Reason"] = [item.reason_label for item in mismatches]
    return pd.DataFrame(data)


def _label_is_position(label: object, position: int) -> bool:
    return isinstance(label, Integral) and not isinstance(label, bool) and label == position


def quoted(value: object) -> str:
    """Show text values in quotes so leading and trailing spaces stay visible."""
    return f'"{value}"' if isinstance(value, str) else str(value)


# --- Recommendation ------------------------------------------------------------------


def recommendation_text(column: ColumnProfile) -> str:
    """The informational Cleaning recommendation, with what would and would not convert."""
    recommendation = column.recommendation
    reasons = column.semantic.mismatch_reasons
    lines: list[str] = []
    if recommendation.action is ConversionAction.TO_NUMERIC:
        head = f"**Recommendation for Cleaning: {recommendation.action.value}.**"
        lines.append(
            f"{_count(recommendation.convertible, 'value is', 'values are')} recognized as "
            "numbers and would convert."
        )
        if recommendation.not_convertible:
            lines.append(
                f"{_count(recommendation.not_convertible, 'value', 'values')} would not "
                f"convert ({_reason_list(reasons)}). They are not treated as zero or as "
                "missing; they stay unchanged until you decide how to handle them."
            )
    else:
        label = recommendation.date_format_label
        head = (
            f"**Recommendation for Cleaning: {recommendation.action.value}** "
            f"using the format {label}."
        )
        lines.append(
            f"{_count(recommendation.convertible, 'value is a date', 'values are dates')} "
            "in this format and would convert."
        )
        other = [item for item in reasons if item.reason is MismatchReason.OTHER_DATE_FORMAT]
        if other:
            formats = ", ".join(f"{item.detail}: {item.count:,}" for item in other)
            other_count = sum(item.count for item in other)
            lines.append(
                f"{_count(other_count, 'value is a date', 'values are dates')} "
                f"in another recognizable format ({formats}). They are not errors, but they "
                f"would not convert with {label}; their format has to be chosen separately."
            )
        ambiguous = sum(
            item.count for item in reasons if item.reason is MismatchReason.AMBIGUOUS_DATE
        )
        if ambiguous:
            example = next(
                (m.value for m in column.mismatches if m.reason is MismatchReason.AMBIGUOUS_DATE),
                None,
            )
            shown = f' (for example "{example}")' if isinstance(example, str) else ""
            lines.append(
                f"{_count(ambiguous, 'value has', 'values have')} an ambiguous day/month "
                f"order{shown}: each reads as a valid date both as DD/MM/YYYY and as "
                "MM/DD/YYYY. They need your interpretation and are never converted "
                "automatically."
            )
        invalid = [
            item
            for item in reasons
            if item.reason in (MismatchReason.NOT_A_DATE, MismatchReason.BLANK)
        ]
        if invalid:
            lines.append(
                f"{_count(sum(item.count for item in invalid), 'value is', 'values are')} not "
                f"a date in any recognized format ({_reason_list(invalid)}) and would not "
                "convert."
            )
    body = "\n".join(f"- {line}" for line in lines)
    return (
        f"{head}\n\n{body}\n\nConverting the column, and deciding how to handle values that "
        "would not convert, happens in Cleaning (Phase 4). Profiling never changes the data."
    )


def _reason_list(reasons: Sequence[MismatchCount]) -> str:
    return ", ".join(f"{item.count:,} {item.label}" for item in reasons)


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number:,} {singular if number == 1 else plural}"


# --- Panels --------------------------------------------------------------------------


def _empty_column() -> None:
    with st.container(border=True):
        st.badge("Empty column", icon=":material/block:", color=STATUS_BADGE_COLORS["neutral"])
        st.markdown(
            "Every value in this column is missing, so there are no statistics or "
            "distributions to show."
        )


def _identifier_panel(summary: IdentifierSummary) -> None:
    st.markdown("**Identifier summary**")
    st.caption(f"Based on {summary.non_missing:,} non-missing values.")
    distinct, uniqueness, repeated, occurrences = st.columns(4)
    distinct.metric(
        "Distinct identifiers",
        f"{summary.distinct:,}",
        help="Different identifier values among the non-missing values.",
    )
    uniqueness.metric(
        "Uniqueness",
        "–" if summary.uniqueness_pct is None else f"{summary.uniqueness_pct:.1f}%",
        help="Distinct identifiers as a share of non-missing values. "
        "100% means every identifier appears once.",
    )
    repeated.metric(
        "Repeated identifiers",
        f"{summary.repeated_identifiers:,}",
        help="Identifiers that appear more than once.",
    )
    occurrences.metric(
        "Repeat occurrences",
        f"{summary.repeat_occurrences:,}",
        help="Occurrences after the first one of each repeated identifier.",
    )
    st.caption(IDENTIFIER_NOTE)
    if not summary.top_repeated:
        st.markdown("Every identifier appears exactly once.")
        return
    st.markdown("**Most repeated identifiers**")
    st.caption(
        f"Top {len(summary.top_repeated)} of {summary.repeated_identifiers:,} repeated "
        "identifiers, most frequent first."
    )
    st.dataframe(
        pd.DataFrame(
            {
                "Identifier": [quoted(item.value) for item in summary.top_repeated],
                "Occurrences": [item.count for item in summary.top_repeated],
            }
        ),
        hide_index=True,
    )


def _numeric_panel(column: ColumnProfile, summary: NumericSummary, *, key: str) -> None:
    st.markdown("**Numeric statistics**")
    st.caption(numeric_basis_text(column, summary))
    if summary.count == 0:
        st.markdown("There are no finite numbers to summarize.")
        return
    st.dataframe(numeric_statistics_frame(summary), hide_index=True)
    st.markdown(f"**Distribution of** {components.inline_code(column.name)}")
    alt = f"Bar chart of the frequency of values in column {column.name}."
    if summary.discrete is not None:
        st.caption("Each distinct value has its own bar, so every value is shown.")
        charts.show(
            charts.value_bar_chart(
                [item.value for item in summary.discrete],
                [item.count for item in summary.discrete],
                x_title=column.name,
            ),
            alt=alt,
        )
        with st.expander("Frequencies as a table"):
            st.dataframe(discrete_frame(summary.discrete), hide_index=True)
        return

    focused = _range_control(summary, key=f"{key}.range")
    histogram = summary.focused.histogram if focused else summary.histogram
    st.caption(range_text(summary, focused=focused))
    charts.show(charts.histogram_chart(histogram, x_title=column.name), alt=alt)
    with st.expander("Histogram bins as a table"):
        st.caption("Each bin includes its lower bound; the last bin also includes its upper bound.")
        st.dataframe(histogram_frame(histogram), hide_index=True)


def _range_control(summary: NumericSummary, *, key: str) -> bool:
    """The Full/Focused Range choice; returns True when the focused view is shown."""
    available = summary.focused is not None
    choice = st.radio(
        "Histogram range",
        RANGE_OPTIONS,
        horizontal=True,
        key=key,
        disabled=not available,
        help="Changes only this chart. The statistics and the data are not changed.",
    )
    if not available:
        st.caption(f"Focused Range is not available: {summary.focus_unavailable}")
    return available and choice == FOCUSED_RANGE


def range_text(summary: NumericSummary, *, focused: bool) -> str:
    """What the histogram shows, and how many values lie outside a focused range."""
    if not focused:
        return (
            f"Full Range: all {summary.count:,} values, from "
            f"{charts.number_text(summary.minimum)} to {charts.number_text(summary.maximum)}."
        )
    focus = summary.focused
    return (
        f"Focused Range: values from {charts.number_text(focus.lower)} "
        f"(P{focus.lower_pct}) to {charts.number_text(focus.upper)} (P{focus.upper_pct}). "
        f"{focus.outside:,} of {summary.count:,} values fall outside this range and are not "
        f"drawn: {focus.below:,} below and {focus.above:,} above. The statistics use all "
        f"{summary.count:,} values, and the data is unchanged."
    )


def histogram_frame(histogram: Histogram) -> pd.DataFrame:
    edges = histogram.edges
    return pd.DataFrame(
        {
            "From": [round(edge, 4) for edge in edges[:-1]],
            "To": [round(edge, 4) for edge in edges[1:]],
            charts.FREQUENCY: list(histogram.counts),
        }
    )


def discrete_frame(values: Sequence[ValueCount]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Value": [item.value for item in values],
            charts.FREQUENCY: [item.count for item in values],
            "Share %": [round(item.pct, 1) for item in values],
        }
    )


def numeric_basis_text(column: ColumnProfile, summary: NumericSummary) -> str:
    """Which values the statistics include and which were left out."""
    if column.semantic.inferred and column.semantic.semantic_type is SemanticType.NUMERIC:
        text = (
            f"Based on {summary.count:,} of {column.non_missing:,} non-missing values "
            f"recognized as numbers; {summary.excluded:,} excluded because they are not "
            "numbers. The stored values are unchanged."
        )
    else:
        text = f"Based on {summary.count:,} non-missing values."
    if summary.infinite:
        text += f" {summary.infinite:,} infinite values are excluded."
    return text


def numeric_statistics_frame(summary: NumericSummary) -> pd.DataFrame:
    rows = [
        ("Count", summary.count),
        ("Mean", summary.mean),
        ("Standard deviation", summary.std),
        ("Minimum", summary.minimum),
        ("25th percentile", summary.q1),
        ("Median", summary.median),
        ("75th percentile", summary.q3),
        ("Maximum", summary.maximum),
    ]
    return pd.DataFrame(
        {
            "Statistic": [name for name, _ in rows],
            "Value": [components.format_number(value) for _, value in rows],
        }
    )


def _date_panel(summary: DateSummary, semantic: SemanticInference) -> None:
    st.markdown("**Date range**")
    st.caption(date_basis_text(summary, semantic))
    if summary.count == 0:
        st.markdown("There are no dates to summarize.")
        return
    earliest, latest, span = st.columns(3)
    earliest.metric("Earliest", _date_text(summary.earliest))
    latest.metric("Latest", _date_text(summary.latest))
    span.metric("Span", f"{summary.span_days:,} days")
    st.markdown(f"**Record count per {summary.granularity}**")
    charts.show(
        charts.period_chart(summary.distribution, granularity=summary.granularity),
        alt=f"Bar chart of the record count per {summary.granularity}.",
    )
    with st.expander(f"Record count per {summary.granularity} as a table"):
        st.dataframe(period_frame(summary), hide_index=True)


def period_frame(summary: DateSummary) -> pd.DataFrame:
    return pd.DataFrame(
        {
            charts.time_unit_title(summary.granularity): [p.label for p in summary.distribution],
            charts.RECORD_COUNT: [p.count for p in summary.distribution],
        }
    )


def date_basis_text(summary: DateSummary, semantic: SemanticInference) -> str:
    if semantic.inferred:
        return (
            f"Based on {summary.count:,} of {semantic.evaluated:,} non-missing values in the "
            f"format {semantic.date_format_label or 'of the column'}; {summary.excluded:,} "
            "excluded because they are not dates in that format. The stored values are "
            "unchanged."
        )
    return f"Based on {summary.count:,} non-missing dates."


def _date_text(value: object) -> str:
    text = str(value)
    return text[:10] if text.endswith("00:00:00") else text


def _top_values_panel(name: str, top: TopValues) -> None:
    st.markdown("**Most frequent values**")
    if not top.values:
        st.markdown("There are no values to count.")
        return
    st.caption(
        f"Top {len(top.values)} of {top.distinct:,} distinct values "
        f"({top.non_missing:,} non-missing values). Percentages are of non-missing values."
    )
    charts.show(
        charts.ranked_bar_chart(
            [quoted(item.value) for item in top.values],
            [item.count for item in top.values],
            [item.pct for item in top.values],
            category_title=name,
        ),
        alt=f"Bar chart of the count of the most frequent values in column {name}.",
    )
    st.dataframe(top_values_frame(top), hide_index=True)


def top_values_frame(top: TopValues) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Value": [quoted(item.value) for item in top.values],
            charts.COUNT: [item.count for item in top.values],
            "Share %": [round(item.pct, 1) for item in top.values],
        }
    )
