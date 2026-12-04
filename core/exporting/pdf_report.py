"""The PDF quality report (PRODUCT_SPEC.md, section 10; Milestone 6.3).

``build_report`` turns a ``ReportInputs`` snapshot into a PDF with the chosen sections,
in their fixed order. It is pure: the snapshot holds immutable data (the stored Original
and Cleaned frames, the latest quality and rule runs with their freshness, and the
cleaning history), read and never changed, so it may run on Streamlit's server thread.

Content rules:
- Every figure is one the application computes, with its definitions: the profile
  (``profile_dataset``), the quality runs and their Quality Score, the custom rules'
  results, the cleaning history, and the Original/Cleaned counts (``core.cleaning.impact``).
  Nothing is estimated, and results of different versions are never combined: each run
  is labelled with the version it describes and whether it is Current or Outdated.
- Missing information is said, never invented ("No quality checks have been run on
  Cleaned.").
- No data rows or cell values: names (dataset, columns, rules), counts, and rates only.
  Finding titles can quote values, so findings are described by check, kind, columns,
  severity, and size.
- Text is printed with ``report_text`` (a Unicode font, right-to-left display order,
  visible markers for what cannot be printed); the report says how many.

Layout: A4 portrait, a title block, numbered sections, KPI cards, tables whose header
row repeats on every page, simple bar summaries, and a header and "Page n of N" footer
on every page.
"""

import datetime as dt
import io
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final
from xml.sax.saxutils import escape

import pandas as pd

from core.cleaning import impact
from core.common.cleaning_types import HistoryEntry
from core.common.quality_types import QualityRun
from core.common.report_types import ReportSection
from core.common.rule_types import QualityRule, RuleResult, RuleValidity
from core.common.version import APP_NAME, APP_VERSION
from core.exporting.report_text import (
    Printable,
    ReportFont,
    bidi_paragraph,
    report_font,
    visual,
)

INK: Final = "#1E293B"
MUTED: Final = "#64748B"
ACCENT: Final = "#3987E5"  # chart palette slot 1
SECOND: Final = "#D95926"  # chart palette slot 2
HEADER_FILL: Final = "#E8EEF6"
ROW_FILL: Final = "#F7F9FC"
RULE: Final = "#CBD5E1"
WARN: Final = "#B45309"
GOOD: Final = "#15803D"
PDF_MIME: Final = "application/pdf"


@dataclass(frozen=True)
class RunInput:
    """The latest quality run of one source, its freshness, and its review statuses."""

    run: QualityRun
    current: bool
    source_version: int  # the source's version when the report was taken
    review: Mapping[str, tuple[str, bool]] = field(default_factory=dict)  # id -> (status, changed)


@dataclass(frozen=True)
class RuleRunInput:
    source_label: str
    result: RuleResult
    run_at: dt.datetime
    current: bool
    outdated_reason: str | None = None


@dataclass(frozen=True)
class RuleInput:
    rule: QualityRule
    validity: RuleValidity  # on Cleaned, as it is now
    runs: tuple[RuleRunInput, ...] = ()


@dataclass(frozen=True, eq=False)
class ReportInputs:
    """One consistent snapshot of everything the report describes."""

    dataset_name: str
    file_type: str
    file_size: int
    dataset_id: str
    original: pd.DataFrame  # stored, immutable: only read
    cleaned: pd.DataFrame
    original_version: int
    cleaned_version: int
    quality: tuple[RunInput, ...]
    rules: tuple[RuleInput, ...]
    history: tuple[HistoryEntry, ...]
    snapshot_at: dt.datetime


def report_texts(inputs: ReportInputs) -> list[str]:
    """User-provided text the report prints (names), to check before building it."""
    texts = [inputs.dataset_name, *(str(c) for c in inputs.original.columns)]
    texts += [str(c) for c in inputs.cleaned.columns]
    texts += [rule.rule.label for rule in inputs.rules]
    texts += [entry.description for entry in inputs.history]
    for run in inputs.quality:
        texts += [", ".join(f.finding.columns) for f in run.run.findings]
    return texts


def text_preflight(inputs: ReportInputs) -> Printable:
    """What printing the report's names would mark or reorder (counts only)."""
    printable = Printable()
    font = report_font()
    for text in report_texts(inputs):
        printable.text(text, font)
    return printable


# --- Building ------------------------------------------------------------------------


def build_report(
    inputs: ReportInputs,
    sections: Sequence[ReportSection],
    *,
    generated_at: dt.datetime | None = None,
) -> bytes:
    """The report as PDF bytes (``ValueError`` when no section is chosen)."""
    return _compose(inputs, sections, generated_at).render()


def _compose(
    inputs: ReportInputs, sections: Sequence[ReportSection], generated_at: dt.datetime | None
) -> "_Writer":
    """The report's content (its story of flowables), in the fixed section order."""
    chosen = [s for s in ReportSection if s in set(sections)]
    if not chosen:
        raise ValueError("Choose at least one report section.")
    generated = generated_at or dt.datetime.now(dt.UTC)
    writer = _Writer(inputs, report_font(), generated)
    writer.title_block(chosen)
    for section in chosen:
        writer.heading(section)
        getattr(writer, f"section_{section.value}")()
    writer.text_disclosure(in_notes=False)  # when Notes is not chosen: its own heading
    return writer


class _Writer:
    """Collects flowables for the report (one per call; not shared between threads)."""

    def __init__(self, inputs: ReportInputs, font: ReportFont, generated: dt.datetime) -> None:
        from reportlab.lib import colors  # noqa: PLC0415
        from reportlab.lib.styles import ParagraphStyle  # noqa: PLC0415

        self.inputs = inputs
        self.font = font
        self.generated = generated
        self.printable = Printable()
        self.story: list[Any] = []
        self.colors = colors
        self._counts: dict[str, Any] = {}
        base = {"fontName": font.regular, "textColor": colors.HexColor(INK), "splitLongWords": 1}

        def style(name: str, **options) -> ParagraphStyle:
            return ParagraphStyle(name, **{**base, **options})

        bold, muted = font.bold, colors.HexColor(MUTED)
        self.styles = {
            "title": style("title", fontName=bold, fontSize=22, leading=27, spaceAfter=4),
            "subtitle": style("subtitle", fontSize=11, leading=15, textColor=muted),
            "h1": style(
                "h1",
                fontName=bold,
                fontSize=15,
                leading=19,
                spaceBefore=14,
                spaceAfter=6,
                textColor=colors.HexColor(ACCENT),
                keepWithNext=1,
            ),
            "h2": style(
                "h2",
                fontName=bold,
                fontSize=11.5,
                leading=15,
                spaceBefore=10,
                spaceAfter=4,
                keepWithNext=1,
            ),
            "body": style("body", fontSize=9.5, leading=13, spaceAfter=4),
            "small": style("small", fontSize=8, leading=10.5, textColor=muted),
            "cell": style("cell", fontSize=8.5, leading=11),
            "cell_bold": style("cell_bold", fontName=bold, fontSize=8.5, leading=11),
            "cell_right": style("cell_right", fontSize=8.5, leading=11, alignment=2),
            "cell_bold_right": style(
                "cell_bold_right", fontName=bold, fontSize=8.5, leading=11, alignment=2
            ),
            "kpi_value": style("kpi_value", fontName=bold, fontSize=15, leading=18),
            "kpi_label": style("kpi_label", fontSize=7.5, leading=9.5, textColor=muted),
            "bullet": style(
                "bullet", fontSize=9.5, leading=13, leftIndent=12, bulletIndent=2, spaceAfter=2
            ),
        }

    # --- text ---------------------------------------------------------------------

    def t(self, value: object) -> str:
        """User or data text: printable and escaped, in reading order (its paragraph
        draws it in display order, line by line)."""
        return escape(self.printable.text(value, self.font))

    def p(self, markup: str, style: str = "body"):
        return bidi_paragraph(markup, self.styles[style])  # right-to-left text: display order

    def add(self, *flowables) -> None:
        self.story.extend(flowables)

    def para(self, markup: str, style: str = "body") -> None:
        self.add(self.p(markup, style))

    def bullets(self, items: Iterable[str]) -> None:
        for item in items:
            self.add(self.p(item, "bullet"))
            self.story[-1].bulletText = "•" if self.font.covers("•") else "-"

    def state(self, current: bool) -> str:
        colour = GOOD if current else WARN
        return f'<font color="{colour}">{"Current" if current else "Outdated"}</font>'

    # --- blocks -------------------------------------------------------------------

    def title_block(self, chosen: Sequence[ReportSection]) -> None:
        from reportlab.platypus import Spacer  # noqa: PLC0415

        inputs = self.inputs
        self.para("Data Quality Report", "title")
        self.para(f"{self.t(inputs.dataset_name)}", "subtitle")
        self.add(Spacer(1, 6))
        rows = [
            ("Dataset", self.t(inputs.dataset_name)),
            ("File", f"{escape(inputs.file_type.upper())} · {_size(inputs.file_size)}"),
            ("Original", f"Version {inputs.original_version} · {_rc(inputs.original)}"),
            ("Cleaned", f"Version {inputs.cleaned_version} · {_rc(inputs.cleaned)}"),
            ("Data as of", _when(inputs.snapshot_at)),
            ("Generated", _when(self.generated)),
            ("Sections", ", ".join(f"{s.number}. {s.label}" for s in chosen)),
        ]
        self.table(["Report", ""], rows, [32, 138], show_header=False)

    def heading(self, section: ReportSection) -> None:
        from reportlab.platypus import CondPageBreak  # noqa: PLC0415

        self.add(CondPageBreak(90))
        self.para(f"{section.number}. {escape(section.label)}", "h1")

    def table(
        self,
        columns: Sequence[str],
        rows: Sequence[Sequence[str]],
        widths_mm: Sequence[float],
        *,
        show_header: bool = True,
        align_right: Sequence[int] = (),
    ) -> None:
        """A table of paragraphs (cells wrap), its header repeated on every page."""
        from reportlab.lib.units import mm  # noqa: PLC0415
        from reportlab.platypus import Table, TableStyle  # noqa: PLC0415

        right = set(align_right)  # paragraphs align by their style, not the table's

        def cell(index: int, markup: str, style: str):
            return self.p(markup, f"{style}_right" if index in right else style)

        body = [[cell(i, str(value), "cell") for i, value in enumerate(row)] for row in rows]
        heading = (
            [[cell(i, escape(h), "cell_bold") for i, h in enumerate(columns)]]
            if show_header
            else []
        )
        data = heading + body
        if not data:
            return
        table = Table(
            data,
            colWidths=[w * mm for w in widths_mm],
            repeatRows=1 if show_header else 0,
            hAlign="LEFT",
        )
        commands = [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, self.colors.HexColor(RULE)),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]
        if show_header:
            commands.append(("BACKGROUND", (0, 0), (-1, 0), self.colors.HexColor(HEADER_FILL)))
        first = 1 if show_header else 0
        for index in range(first, len(data)):
            if (index - first) % 2:
                commands.append(
                    ("BACKGROUND", (0, index), (-1, index), self.colors.HexColor(ROW_FILL))
                )
        table.setStyle(TableStyle(commands))
        self.add(table)

    def kpis(self, cards: Sequence[tuple[str, str]]) -> None:
        """A row of KPI cards: (value, label)."""
        from reportlab.lib.units import mm  # noqa: PLC0415
        from reportlab.platypus import Spacer, Table, TableStyle  # noqa: PLC0415

        cells = [
            [self.p(value, "kpi_value"), self.p(label, "kpi_label")]  # fixed markup
            for value, label in cards
        ]
        width = 170 / len(cards)
        table = Table(
            [[_stack(cell) for cell in cells]], colWidths=[width * mm] * len(cards), hAlign="LEFT"
        )
        table.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.5, self.colors.HexColor(RULE)),
                    ("INNERGRID", (0, 0), (-1, -1), 0.5, self.colors.HexColor(RULE)),
                    ("BACKGROUND", (0, 0), (-1, -1), self.colors.HexColor(ROW_FILL)),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        self.add(table, Spacer(1, 6))

    def bars(
        self, items: Sequence[tuple[str, float, str]], *, maximum: float, colour: str = ACCENT
    ) -> None:
        """Horizontal bars: (label, value, value text), scaled to ``maximum``."""
        from reportlab.graphics.shapes import Drawing, Rect, String  # noqa: PLC0415
        from reportlab.lib.units import mm  # noqa: PLC0415

        if not items:
            return
        row, label_w, bar_w = 14, 60 * mm, 85 * mm
        drawing = Drawing(170 * mm, row * len(items) + 4)
        for index, (label, value, text) in enumerate(items):
            y = row * (len(items) - index - 1) + 2
            shown = self.printable.text(label, self.font)
            if len(shown) > 38:
                shown = shown[:37] + "…" if self.font.covers("…") else shown[:35] + "..."
            shown = visual(shown)  # cut in reading order, then put in display order
            drawing.add(
                String(
                    0,
                    y + 3,
                    shown,
                    fontName=self.font.regular,
                    fontSize=8,
                    fillColor=self.colors.HexColor(INK),
                )
            )
            width = 0 if maximum <= 0 else max(0.0, min(1.0, value / maximum)) * bar_w
            drawing.add(
                Rect(
                    label_w,
                    y + 1,
                    bar_w,
                    9,
                    fillColor=self.colors.HexColor(ROW_FILL),
                    strokeColor=None,
                )
            )
            drawing.add(
                Rect(
                    label_w,
                    y + 1,
                    width,
                    9,
                    fillColor=self.colors.HexColor(colour),
                    strokeColor=None,
                )
            )
            drawing.add(
                String(
                    label_w + bar_w + 4,
                    y + 3,
                    text,
                    fontName=self.font.regular,
                    fontSize=8,
                    fillColor=self.colors.HexColor(INK),
                )
            )
        self.add(drawing)

    # --- shared facts --------------------------------------------------------------

    def counts(self, which: str):
        if which not in self._counts:
            frame = self.inputs.original if which == "original" else self.inputs.cleaned
            self._counts[which] = impact.quality_counts(frame)
        return self._counts[which]

    def duplicates(self, which: str):
        key = f"duplicates.{which}"
        if key not in self._counts:
            frame = self.inputs.original if which == "original" else self.inputs.cleaned
            self._counts[key] = impact.duplicate_counts(frame)
        return self._counts[key]

    def run_for(self, source: str) -> RunInput | None:
        return next((r for r in self.inputs.quality if r.run.identity.source.value == source), None)

    def kpi_source(self, run: RunInput | None, source: str) -> str:
        """A KPI's source: the version its run describes and, if Outdated, that."""
        if run is None:
            return source
        version = f"{source} v{run.run.identity.version}"
        return version if run.current else f"{version} · {self.state(False)}"

    def run_label(self, run: RunInput) -> str:
        identity = run.run.identity
        text = f"{identity.source.label} · v{identity.version} · {self.state(run.current)}"
        if not run.current:
            text += f" ({identity.source.label} is now v{run.source_version})"
        return text

    # --- sections -----------------------------------------------------------------

    def section_executive_summary(self) -> None:
        inputs = self.inputs
        cleaned = self.run_for("cleaned")
        original = self.run_for("original")
        counts = self.counts("cleaned")
        steps = sum(1 for e in inputs.history if e.operation_type != "original")

        def score(run: RunInput | None) -> str:
            if run is None:
                return "Not run"
            shown = run.run.score.display or "None"
            return shown

        open_findings = "Not run"
        if cleaned is not None:
            statuses = Counter(status for status, _ in cleaned.review.values())
            open_findings = f"{statuses.get('Open', 0):,}"
        self.kpis(
            [
                (escape(score(cleaned)), "Quality Score · " + self.kpi_source(cleaned, "Cleaned")),
                (
                    escape(score(original)),
                    "Quality Score · " + self.kpi_source(original, "Original"),
                ),
                (f"{counts.rows:,}", "Rows · Cleaned"),
                (f"{counts.missing_cells:,}", "Missing cells · Cleaned"),
                (open_findings, "Open findings · " + self.kpi_source(cleaned, "Cleaned")),
            ]
        )
        before = self.counts("original")
        dup_before, dup_after = self.duplicates("original"), self.duplicates("cleaned")
        highlights = [
            f"Cleaned (version {inputs.cleaned_version}) has {counts.rows:,} rows and "
            f"{counts.columns:,} columns; Original had {before.rows:,} rows and "
            f"{before.columns:,} columns. {steps:,} cleaning "
            f"{'step' if steps == 1 else 'steps'} applied.",
            f"Missing cells: {before.missing_cells:,} in Original, {counts.missing_cells:,} in "
            f"Cleaned. Redundant duplicate rows (repeats of an earlier identical row): "
            f"{dup_before.repeated_rows:,} in Original, {dup_after.repeated_rows:,} in Cleaned; "
            f"duplicate groups: {dup_before.groups:,} ({_count(dup_before.rows_in_groups, 'row')})"
            f" in Original, {dup_after.groups:,} ({_count(dup_after.rows_in_groups, 'row')}) "
            "in Cleaned.",
        ]
        for run in (cleaned, original):
            if run is None:
                continue
            quality = run.run.score
            line = (
                f"Quality Score of {run.run.identity.source.label} v{run.run.identity.version}: "
                f"{escape(quality.display or 'not available')} ({escape(quality.coverage)}) "
                f"with {len(run.run.findings):,} "
                f"{'finding' if len(run.run.findings) == 1 else 'findings'}."
            )
            if not run.current:
                line += (
                    f" This run is Outdated: {run.run.identity.source.label} is now version "
                    f"{run.source_version}."
                )
            highlights.append(line)
        if cleaned is None:
            highlights.append("No quality checks have been run on Cleaned.")
        if inputs.rules:
            outcomes = Counter(_rule_outcome(rule, "Cleaned") for rule in inputs.rules)
            highlights.append(
                "Custom rules on Cleaned: "
                + ", ".join(f"{count:,} {escape(name)}" for name, count in sorted(outcomes.items()))
                + "."
            )
        self.bullets(highlights)

    def section_dataset_profile(self) -> None:
        from core.profiling.profiler import profile_dataset  # noqa: PLC0415

        inputs = self.inputs
        self.para(
            f"The current Cleaned data, version {inputs.cleaned_version}, profiled as on the "
            "Profiling page. Values are not shown, only their counts and types.",
            "small",
        )
        try:
            profile = profile_dataset(inputs.cleaned)
        except Exception as error:  # noqa: BLE001 the profile is unavailable: said so
            self.para(f"The profile could not be computed: {escape(str(error))}")
            return
        cells = profile.row_count * profile.column_count
        share = f" ({profile.missing_cells / cells:.1%} of cells)" if cells else ""
        self.kpis(
            [
                (f"{profile.row_count:,}", "Rows"),
                (f"{profile.column_count:,}", "Columns"),
                (f"{profile.missing_cells:,}", "Missing cells"),
                (f"{profile.duplicate_rows:,}", "Duplicate rows (repeats)"),
            ]
        )
        self.para(
            "Missing cells: "
            + f"{profile.missing_cells:,}{share}. Stored types: "
            + ", ".join(f"{escape(t.label)} {t.count:,}" for t in profile.stored_types)
            + ". Likely types: "
            + ", ".join(f"{escape(t.label)} {t.count:,}" for t in profile.semantic_types)
            + "."
        )
        if not profile.columns:
            self.para("The dataset has no columns.")
            return
        rows = []
        for column in profile.columns:
            missing = f"{column.missing:,}" + (
                f" ({column.missing / column.row_count:.1%})" if column.row_count else ""
            )
            rows.append(
                (
                    f"{column.position}",
                    self.t(column.name),
                    escape(column.semantic.stored_kind.value),
                    escape(column.semantic.semantic_type.value),
                    missing,
                    f"{column.distinct:,}",
                )
            )
        self.table(
            ["#", "Column", "Stored type", "Likely type", "Missing", "Distinct"],
            rows,
            [9, 61, 24, 24, 30, 22],
            align_right=(0, 4, 5),
        )

    def section_quality_findings(self) -> None:
        runs = [r for r in (self.run_for("cleaned"), self.run_for("original")) if r is not None]
        if not runs:
            self.para("No quality checks have been run on Original or Cleaned.")
            return
        for source in ("cleaned", "original"):
            run = self.run_for(source)
            if run is None:
                self.para(f"No quality checks have been run on {source.capitalize()}.", "small")
                continue
            self._quality_run(run)

    def _quality_run(self, run: RunInput) -> None:
        quality = run.run
        score = quality.score
        from reportlab.platypus import CondPageBreak  # noqa: PLC0415

        self.add(CondPageBreak(110))  # a run's label, score, and table header stay together
        self.para(self.run_label(run), "h2")
        self.para(
            f"Run {_when(quality.started_at)} on {quality.row_count:,} rows and "
            f"{quality.column_count:,} columns. Quality Score: "
            f"<b>{escape(score.display or 'not available')}</b> ({escape(score.coverage)})"
            + (" Shown as 100.0 by rounding; it is below 100." if score.rounded_to_100 else "")
        )
        scored = {s.check: s for s in score.checks}
        excluded = {e.check: e.reason for e in score.excluded}
        rows = []
        for result in quality.results:
            check_score = scored.get(result.check)
            note = excluded.get(result.check) or result.not_scored_reason or result.error or ""
            rows.append(
                (
                    escape(result.check.label),
                    escape(result.outcome.value),
                    f"{result.relevant_units:,} {escape(result.unit.value)}s",
                    f"{result.affected_units:,}",
                    escape(check_score.display) if check_score else "Not scored",
                    escape(note),
                )
            )
        self.table(
            ["Check", "Outcome", "Relevant", "Affected", "Score", "Note"],
            rows,
            [30, 26, 26, 20, 16, 52],
            align_right=(3, 4),
        )
        self.bars([(s.check.label, s.score, s.display) for s in score.checks], maximum=100)
        if not quality.findings:
            self.para("No findings.")
            return
        statuses = Counter(
            (f.finding.severity.value, run.review.get(f.finding_id, ("Open", False))[0])
            for f in quality.findings
        )
        summary = ", ".join(
            f"{count:,} {escape(severity)} {escape(status.lower())}"
            for (severity, status), count in sorted(statuses.items())
        )
        self.para(f"{len(quality.findings):,} findings: {summary}.")
        groups = _finding_groups(quality.findings, run.review)
        self.table(
            ["Check", "Finding", "Columns", "Severity", "Review", "Findings", "Affected"],
            [
                (
                    escape(g.check),
                    escape(g.kind),
                    self.t(", ".join(g.columns)) or "All columns",
                    escape(g.severity),
                    escape(g.status) + (" (changed since review)" if g.changed else ""),
                    f"{g.count:,}",
                    g.affected,
                )
                for g in groups
            ],
            [25, 28, 33, 15, 21, 16, 32],
            align_right=(5,),
        )
        overlapping = any(g.may_overlap for g in groups)
        self.para(
            "Findings with the same check, kind, columns, severity, and review status are "
            "grouped. Affected is the total over a group's findings in their own unit"
            + (
                ": findings can overlap (one row or cell may be part of several), so these "
                "totals are not counts of distinct rows or cells."
                if overlapping
                else "."
            )
            + (
                " Duplicate rows are counted as groups of identical rows, the rows in those "
                "groups (first occurrences included), and the redundant rows that removing "
                "duplicates would delete; groups never share a row."
                if any(g.duplicates for g in groups)
                else ""
            ),
            "small",
        )

    def section_custom_rules(self) -> None:
        rules = self.inputs.rules
        if not rules:
            self.para("No custom rules are defined.")
            return
        self.para(
            "Each rule's latest run on each source, as on the Quality page. Custom rules never "
            "change the Quality Score.",
            "small",
        )
        rows = []
        for item in rules:
            rule = item.rule
            validity = (
                "Valid"
                if item.validity.is_valid
                else f"Invalid: {item.validity.message or item.validity.reason}"
            )
            name = self.t(rule.label) + ("" if rule.enabled else " (disabled)")
            if not item.runs:
                rows.append(
                    (
                        name,
                        escape(rule.rule_type.label),
                        self.t(rule.column),
                        self.t(validity),
                        "Not run",
                        "",
                        "",
                        "",
                    )
                )
            for run in item.runs:
                result = run.result
                where = f"{run.source_label} v{result.identity.version} · {self.state(run.current)}"
                rows.append(
                    (
                        name,
                        escape(rule.rule_type.label),
                        self.t(rule.column),
                        self.t(validity),
                        f"{escape(result.outcome.value)} · {where}",
                        f"{result.checked:,}",
                        f"{result.failed:,}",
                        f"{result.not_evaluated:,}",
                    )
                )
        self.table(
            [
                "Rule",
                "Type",
                "Column",
                "Validity",
                "Latest result",
                "Checked",
                "Failed",
                "Not eval.",
            ],
            rows,
            [26, 18, 24, 17, 33, 19, 17, 16],
            align_right=(5, 6, 7),
        )
        outdated = [(item.rule, run) for item in rules for run in item.runs if not run.current]
        if outdated:
            self.para(
                "Outdated results: "
                + "; ".join(
                    f"{self.t(rule.label)} on {run.source_label}: "
                    f"{escape((run.outdated_reason or 'Outdated').rstrip('.'))}"
                    for rule, run in outdated
                )
                + ".",
                "small",
            )

    def section_cleaning_history(self) -> None:
        steps = [e for e in self.inputs.history if e.operation_type != "original"]
        if not steps:
            self.para("No cleaning steps have been applied: Cleaned is the same as Original.")
            return
        rows = []
        for entry in steps:
            summary = entry.summary
            change = (
                ""
                if summary is None
                else f"{summary.rows_before:,} → {summary.rows_after:,}"
                if self.font.covers("→")
                else f"{summary.rows_before:,} to {summary.rows_after:,}"
            )
            rows.append(
                (
                    f"{entry.index}",
                    self.t(entry.description),
                    self.t(", ".join(entry.columns)) or "All columns",
                    f"v{entry.version}",
                    escape(change),
                    "" if summary is None else f"{summary.cells_changed:,}",
                    _when(entry.applied_at) + (" · current" if entry.is_current else ""),
                )
            )
        self.table(
            ["Step", "Action", "Columns", "Version", "Rows", "Cells changed", "Applied"],
            rows,
            [11, 46, 28, 16, 24, 19, 26],
            align_right=(0, 5),
        )

    def section_comparison(self) -> None:
        inputs = self.inputs
        before, after = self.counts("original"), self.counts("cleaned")
        self.para(
            f"Original (version {inputs.original_version}) and the current Cleaned data "
            f"(version {inputs.cleaned_version}), counted from the data itself as in "
            "Quality Impact.",
            "small",
        )
        dup_before, dup_after = self.duplicates("original"), self.duplicates("cleaned")
        rows = [
            ("Rows", before.rows, after.rows),
            ("Columns", before.columns, after.columns),
            ("Missing cells", before.missing_cells, after.missing_cells),
            ("Duplicate rows (repeats)", dup_before.repeated_rows, dup_after.repeated_rows),
            ("Duplicate groups", dup_before.groups, dup_after.groups),
            ("Rows in duplicate groups", dup_before.rows_in_groups, dup_after.rows_in_groups),
        ]
        self.table(
            ["Measure", "Original", "Cleaned", "Difference"],
            [(escape(n), f"{a:,}", f"{b:,}", f"{b - a:+,}") for n, a, b in rows],
            [70, 32, 32, 32],
            align_right=(1, 2, 3),
        )
        changes = impact.structure_changes(
            impact.column_types(inputs.original), impact.column_types(inputs.cleaned)
        )
        changed = [c for c in changes if c.original_type != c.cleaned_type]
        self.para("Structure", "h2")
        if not changed:
            self.para("Every column kept its name and stored type.")
        else:
            self.table(
                ["Column", "Original type", "Cleaned type", "Change"],
                [
                    (
                        self.t(c.name),
                        escape(c.original_type or "not present"),
                        escape(c.cleaned_type or "not present"),
                        "Removed"
                        if c.cleaned_type is None
                        else "Added"
                        if c.original_type is None
                        else "Type changed",
                    )
                    for c in changed
                ],
                [70, 32, 32, 32],
            )
        compared = impact.compare(before, after)
        moved = [c for c in compared.columns if c.original != c.cleaned]
        self.para("Missing cells by column", "h2")
        if not moved:
            self.para("No column's number of missing cells changed.")
        else:
            self.table(
                ["Column", "Original", "Cleaned", "Difference"],
                [
                    (
                        self.t(c.name),
                        "not present" if c.original is None else f"{c.original:,}",
                        "not present" if c.cleaned is None else f"{c.cleaned:,}",
                        ""
                        if c.original is None or c.cleaned is None
                        else f"{c.cleaned - c.original:+,}",
                    )
                    for c in moved
                ],
                [70, 32, 32, 32],
                align_right=(1, 2, 3),
            )
            top = sorted(moved, key=lambda c: -max(c.original or 0, c.cleaned or 0))[:12]
            peak = max(max(c.original or 0, c.cleaned or 0) for c in top) or 1
            self.para("Original (blue) and Cleaned (orange), largest first.", "small")
            for c in top:
                self.bars([(c.name, c.original or 0, f"{c.original or 0:,}")], maximum=peak)
                self.bars(
                    [("", c.cleaned or 0, f"{c.cleaned or 0:,}")], maximum=peak, colour=SECOND
                )
        cleaned, original = self.run_for("cleaned"), self.run_for("original")
        self.para("Quality Score", "h2")
        if cleaned is None or original is None:
            self.para(
                "A Quality Score comparison needs a quality run on both Original and Cleaned."
            )
        else:
            self.para(
                f"Original v{original.run.identity.version}: "
                f"{escape(original.run.score.display or 'not available')} "
                f"({self.state(original.current)}). Cleaned v{cleaned.run.identity.version}: "
                f"{escape(cleaned.run.score.display or 'not available')} "
                f"({self.state(cleaned.current)}). "
                "Scores are comparable only between runs that score the same checks."
            )

    def section_notes(self) -> None:
        inputs = self.inputs
        notes = [
            "This report describes the data as it was when the report was requested "
            f"({_when(inputs.snapshot_at)}); it is not updated afterwards.",
            "It contains names, counts, and rates only: no data rows or cell values. Findings "
            "are described by check, kind, columns, severity, and size.",
            "Quality Score: for each check that was selected, completed, applies, and has "
            "something to measure, check score = 100 × (1 − affected units / relevant units); "
            "the Quality Score is their arithmetic mean, every check weighing the same. It "
            "summarizes detected irregularities and does not certify that the data is correct "
            "for a purpose.",
            "Missing cells in the summary, the profile, and the comparison count every missing "
            "cell, as Profiling and Quality Impact do; the Missing Values check counts only "
            "columns that are not completely empty (an empty column is reported by Empty "
            "Columns), so its figure can be lower.",
        ]
        for run in (self.run_for("cleaned"), self.run_for("original")):
            if run is not None and not run.current:
                notes.append(
                    f"The latest quality run on {run.run.identity.source.label} describes version "
                    f"{run.run.identity.version}; {run.run.identity.source.label} is now version "
                    f"{run.source_version}. Run the checks again for current figures."
                )
            if run is not None:
                for result in run.run.results:
                    notes += [
                        f"{escape(result.check.label)}: {escape(limit)}"
                        for limit in result.limitations
                    ]
        missing = [s for s in ("cleaned", "original") if self.run_for(s) is None]
        if missing:
            notes.append("No quality run on: " + ", ".join(s.capitalize() for s in missing) + ".")
        self.bullets(notes)
        self.text_disclosure(in_notes=True)

    def text_disclosure(self, *, in_notes: bool) -> None:
        """What was reordered or marked, once: in Notes, or after the last section."""
        printable = self.printable
        if self._counts.get("disclosed"):
            return
        lines = []
        if printable.reordered_texts:
            lines.append(
                f"{_count(printable.reordered_texts, 'text')} with right-to-left writing (such "
                "as Hebrew) shown in display order with the Unicode Bidirectional Algorithm, "
                "within this left-to-right report."
            )
        if printable.missing_glyphs:
            lines.append(
                f"{_count(printable.missing_glyphs, 'character')} cannot be drawn with the font "
                f"available ({escape(self.font.family)}) and "
                f"{'is' if printable.missing_glyphs == 1 else 'are'} printed as [?]."
            )
        if printable.unshaped_texts:
            lines.append(
                f"{_count(printable.unshaped_texts, 'text')} in a script that needs letter "
                "shaping, which this build cannot do, printed as [text in an unsupported "
                "script]."
            )
        if not lines and not in_notes:
            return
        lines.append(f"Font: {escape(self.font.family)}.")
        self._counts["disclosed"] = True
        if not in_notes:
            self.para("About the text in this report", "h2")
        self.bullets(lines)

    # --- output -------------------------------------------------------------------

    def render(self) -> bytes:
        from reportlab.lib.pagesizes import A4  # noqa: PLC0415
        from reportlab.lib.units import mm  # noqa: PLC0415
        from reportlab.platypus import SimpleDocTemplate  # noqa: PLC0415

        buffer = io.BytesIO()
        dataset = self.printable.text(self.inputs.dataset_name, self.font)
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            leftMargin=20 * mm,
            rightMargin=20 * mm,
            topMargin=22 * mm,
            bottomMargin=20 * mm,
            title=f"Data Quality Report: {dataset}",
            author=f"{APP_NAME} {APP_VERSION}",
            subject="Data quality report",
        )
        font, generated, colors = self.font, _when(self.generated), self.colors

        def frame(canvas, document) -> None:
            canvas.saveState()
            width, height = A4
            canvas.setStrokeColor(colors.HexColor(RULE))
            canvas.setLineWidth(0.5)
            canvas.line(20 * mm, height - 15 * mm, width - 20 * mm, height - 15 * mm)
            canvas.setFont(font.bold, 8)
            canvas.setFillColor(colors.HexColor(ACCENT))
            canvas.drawString(20 * mm, height - 13 * mm, "Data Quality Report")
            canvas.setFont(font.regular, 8)
            canvas.setFillColor(colors.HexColor(MUTED))
            label = visual(dataset if len(dataset) <= 70 else dataset[:67] + "...")
            canvas.drawRightString(width - 20 * mm, height - 13 * mm, label)
            canvas.line(20 * mm, 14 * mm, width - 20 * mm, 14 * mm)
            canvas.drawString(20 * mm, 10 * mm, f"Generated {generated} · {APP_NAME} {APP_VERSION}")
            canvas.restoreState()

        doc.build(
            self.story, onFirstPage=frame, onLaterPages=frame, canvasmaker=_numbered_canvas(font)
        )
        return buffer.getvalue()


def _numbered_canvas(font: ReportFont):
    """A canvas that writes "Page n of N" once the page count is known."""
    from reportlab.lib.pagesizes import A4  # noqa: PLC0415
    from reportlab.lib.units import mm  # noqa: PLC0415
    from reportlab.pdfgen import canvas  # noqa: PLC0415

    class NumberedCanvas(canvas.Canvas):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self) -> None:  # noqa: N802 (ReportLab's name)
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._pages)
            for page in self._pages:
                self.__dict__.update(page)
                self.setFont(font.regular, 8)
                self.setFillColorRGB(0.39, 0.45, 0.55)
                self.drawRightString(
                    A4[0] - 20 * mm, 10 * mm, f"Page {self._pageNumber} of {total}"
                )
                super().showPage()
            super().save()

    return NumberedCanvas


def _stack(cell):
    from reportlab.platypus import Table  # noqa: PLC0415

    return Table(
        [[item] for item in cell],
        style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0)],
    )


_KINDS: Final = {
    "iqr_outliers": "IQR outliers",
    "suspected_marker": "Suspected missing marker",
    "blank_text": "Blank text",
    "no_dominant_type": "No dominant type",
    "mixed_value_kinds": "Mixed value kinds",
    "possible_spelling_variant": "Possible spelling variant",
    "ambiguous_date_order": "Ambiguous date order",
    "repeated_key": "Repeated key",
    "missing_key": "Missing key",
}


@dataclass(frozen=True)
class _FindingGroup:
    """Findings with the same check, kind, columns, severity, and review status."""

    check: str
    kind: str
    columns: tuple[str, ...]
    severity: str
    status: str
    changed: bool
    count: int
    affected: str
    may_overlap: bool
    duplicates: bool


def _finding_groups(findings, review) -> list[_FindingGroup]:
    """The findings grouped (in order of first appearance), each with its total size.

    Duplicate-row findings are disjoint groups of identical rows: their totals are exact
    (groups, rows in groups, redundant rows). Other totals add each finding's size, which
    may count a row or cell more than once; ``may_overlap`` says so.
    """
    grouped: dict[tuple, list] = {}
    for tracked in findings:
        finding = tracked.finding
        status, changed = review.get(tracked.finding_id, ("Open", False))
        key = (
            finding.check.label,
            _KINDS.get(finding.kind, finding.kind.replace("_", " ").capitalize()),
            tuple(finding.columns),
            finding.severity.value,
            status,
            bool(changed),
        )
        grouped.setdefault(key, []).append(finding)
    groups = []
    for (check, kind, columns, severity, status, changed), members in grouped.items():
        duplicates = all(f.kind == "duplicate_rows" for f in members)
        if duplicates:
            in_groups = sum(len(f.row_positions) for f in members)
            redundant = sum(len(f.details.get("repeated_rows", ())) for f in members)
            affected = (
                f"{_count(len(members), 'group')} · {_count(in_groups, 'row')} in groups · "
                f"{_count(redundant, 'redundant row')}"
            )
            overlap = False
        else:
            affected = _total_size(members)
            overlap = len(members) > 1 and not affected.startswith("the column")
        groups.append(
            _FindingGroup(
                check,
                kind,
                columns,
                severity,
                status,
                changed,
                len(members),
                affected,
                overlap,
                duplicates,
            )
        )
    return groups


def _total_size(findings) -> str:
    """The total of the findings' sizes, in their units (cells, rows, or a column)."""
    rows = cells = columns = 0
    for finding in findings:
        scope = getattr(finding.scope, "value", finding.scope)
        if scope == "rows":
            rows += len(finding.row_positions)
        elif scope == "column":
            columns += 1
        else:
            cells += finding.cell_count
    parts = []
    if cells or (not rows and not columns):
        parts.append(_count(cells, "cell"))
    if rows:
        parts.append(_count(rows, "row"))
    if columns:
        parts.append("the column" if columns == 1 else f"the column ({columns:,} findings)")
    return " · ".join(parts)


def _count(number: int, word: str, plural: str | None = None) -> str:
    return f"{number:,} {word if number == 1 else (plural or word + 's')}"


def _rule_outcome(rule: RuleInput, source: str) -> str:
    run = next((r for r in rule.runs if r.source_label == source), None)
    if run is None:
        return "not run"
    outcome = run.result.outcome.value.lower()
    return outcome if run.current else f"{outcome} (Outdated)"


def _rc(frame: pd.DataFrame) -> str:
    return f"{_count(len(frame), 'row')} × {_count(frame.shape[1], 'column')}"


def _size(size: int) -> str:
    if size < 1024:
        return f"{size:,} bytes"
    if size < 1024 * 1024:
        return f"{size / 1024:,.1f} KB"
    return f"{size / (1024 * 1024):,.1f} MB"


def _when(moment: Any) -> str:
    if not isinstance(moment, dt.datetime):
        return str(moment)
    if moment.tzinfo is not None:
        moment = moment.astimezone(dt.UTC)
    return f"{moment:%Y-%m-%d %H:%M} UTC"
