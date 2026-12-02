"""Text in the PDF report: display order, visible markers, and the font (Milestone 6.3)."""

import io
import re
import shutil
from pathlib import Path

import pytest
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import SimpleDocTemplate

from core.exporting import report_text
from core.exporting.report_text import (
    MISSING_GLYPH,
    UNSHAPED,
    Printable,
    ReportFont,
    bidi_paragraph,
    has_rtl,
    levels,
    report_font,
    visual,
)

ASCII = ReportFont("R", "RB", "Test", frozenset(range(32, 127)))
HEBREW = frozenset(range(0x05D0, 0x05EB)) | frozenset(range(0x05B0, 0x05C8))
WIDE = ReportFont("R", "RB", "Test", frozenset(range(32, 127)) | HEBREW)
SHALOM = "שָׁלוֹם"  # with points: shin, qamats, shin dot, lamed, vav, holam, final mem


# --- Display order -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("logical", "shown"),
    [
        ("plain text", "plain text"),
        ("שלום עולם", "םלוע םולש"),  # a right-to-left run is reversed as a whole
        ("מחיר 100", "100 ריחמ"),  # a number keeps its digit order
        ("מחיר 1,250.50", "1,250.50 ריחמ"),  # separators inside a number stay in it
        ("city עיר", "city ריע"),  # left-to-right text keeps its place
        ("עיר city", "ריע city"),
        ("2024 לקוחות", "2024 תוחוקל"),  # a leading number stays on the left
        ("price (מחיר)", "price (ריחמ)"),  # the closing bracket after RTL: level 0
        ("(מחיר חדש)", "(שדח ריחמ)"),
        ("א (ב) ג", "ג (ב) א"),  # brackets inside a right-to-left run are mirrored
        ("א [ב", "ב] א"),
        ("city עיר [2]", "city [2] ריע"),  # bracket pairs (UAX #9 N0) by python-bidi
        ("Customer שם לקוח (ID 42)", "Customer חוקל םש (ID 42)"),
        ("עיר: תל אביב-יפו, 2024!", "2024 ,ופי-ביבא לת :ריע!"),
        ("מחיר (₪) 2024", "2024 (₪) ריחמ"),
    ],
)
def test_visual_order(logical: str, shown: str) -> None:
    assert visual(logical) == shown


def test_points_are_drawn_just_before_their_letter() -> None:
    # ReportLab does not position marks; Hebrew fonts draw a zero-width point onto the
    # letter that follows it, so in display order each point precedes its letter.
    assert visual(SHALOM) == SHALOM[::-1]
    shown = visual(SHALOM)
    assert shown.index("ֹ") == shown.index("ו") - 1  # holam, then vav
    assert visual("é אב") == "é בא"  # a left-to-right mark stays after


def test_direction_controls_resolve_levels_and_are_not_drawn() -> None:
    assert visual("a‫בג‬d") == "aגבd"  # an embedding, then left out
    assert visual("x ⁧abc⁩ עיר") == "x abc ריע"  # an isolate, left out
    assert visual("‏abc") == "‏abc"  # no right-to-left letter: untouched


def test_trailing_spaces_stay_at_the_end() -> None:  # UAX #9 L1
    assert visual("עיר  ") == "ריע  "


def test_levels_are_per_character_whatever_the_encoding() -> None:
    assert levels("city עיר [2]") == [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 2, 1]
    assert levels("a😀ב") == [0, 0, 1]  # a 4-byte character


def test_left_to_right_text_is_never_touched() -> None:
    for text in ("", "Zürich Ångström", "a (b) [c] 1,2.3", "数据"):
        assert not has_rtl(text)
        assert visual(text) == text


# --- Paragraphs: each wrapped line in display order -----------------------------------


def lines(markup: str, width_mm: float) -> tuple[list[str], list[str]]:
    font = report_font()
    style = ParagraphStyle("t", fontName=font.regular, fontSize=8.5, leading=11)
    paragraph = bidi_paragraph(markup, style)
    paragraph.wrap(width_mm * mm, 1000)
    logical = [" ".join(words) for _, words in paragraph.blPara.lines]
    shown = report_text._display_lines(paragraph, paragraph.blPara)
    return logical, [" ".join(words) for _, words in shown.lines]


def test_wrapped_lines_are_reordered_one_by_one() -> None:
    logical, shown = lines("שלום עולם " * 8 + "(2024)", 30)
    assert len(logical) > 2
    for before, after in zip(logical[:-1], shown[:-1], strict=True):  # Hebrew words only
        assert after == before[::-1]  # each line reversed on its own: first word rightmost
    assert shown[-1] == "(2024)"  # the last line: a number in brackets, kept as is


def test_long_names_split_inside_a_word_keep_their_order() -> None:
    name = "שם_עמודה_ארוך_מאוד_" * 6
    logical, shown = lines(name, 50)
    assert "".join(logical) == name  # nothing lost
    assert [line[::-1] for line in logical[:-1]] == shown[:-1]
    assert shown[-1] == logical[-1][:-1][::-1] + "_"  # the paragraph's last "_": level 0


def test_left_to_right_paragraphs_are_left_alone() -> None:
    font = report_font()
    paragraph = bidi_paragraph("plain words", ParagraphStyle("t", fontName=font.regular))
    paragraph.wrap(100, 100)
    assert report_text._display_lines(paragraph, paragraph.blPara) is None


def test_styled_lines_are_reordered_and_keep_their_styles() -> None:
    font = report_font()
    style = ParagraphStyle("t", fontName=font.regular, fontSize=9)
    paragraph = bidi_paragraph("<b>שלום</b> עולם <font color='red'>x</font>", style)
    paragraph.wrap(400, 100)
    assert paragraph.blPara.kind == 1
    (line,) = report_text._display_lines(paragraph, paragraph.blPara).lines
    assert "".join(fragment.text for fragment in line.words) == "םלוע םולש x"
    bold = [fragment.text for fragment in line.words if fragment.fontName == font.bold]
    assert bold == ["םולש"]


def test_paragraphs_that_split_across_pages_stay_in_logical_order() -> None:
    font = report_font()
    style = ParagraphStyle("t", fontName=font.regular, fontSize=12, leading=16)
    text = " ".join(f"שורה {n} עם מילים בעברית" for n in range(400))
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer).build([bidi_paragraph(text, style)])
    assert len(re.findall(rb"/Type /Page\b(?!s)", buffer.getvalue())) > 1

    paragraph = bidi_paragraph(text, style)
    paragraph.wrap(400, 10_000)
    first, rest = paragraph.split(400, 200)  # as at the bottom of a page
    for piece in (first, rest):  # as a frame does before drawing each part
        piece.wrap(400, 10_000)
    canvas = Canvas(io.BytesIO())
    for piece in (first, rest):  # the continuation is drawn in display order too
        logical = [" ".join(words) for _, words in piece.blPara.lines]
        shown = report_text._display_lines(piece, piece.blPara)
        displayed = [" ".join(words) for _, words in shown.lines]
        for before, after in zip(logical, displayed, strict=True):
            assert sorted(before) == sorted(after) and after != before
            if before[0].isdigit():  # a number continuing a Hebrew sentence: in its run
                number = before.split(" ")[0]
                assert after.endswith(" " + number) and not after.startswith(number)
        piece.drawOn(canvas, 0, 0)  # drawing leaves the lines in logical order
        assert [" ".join(words) for _, words in piece.blPara.lines] == logical
    assert first.blPara.lines[0][1][:2] == ["שורה", "0"]


def vera_font():
    """ReportLab's own Bitstream Vera, registered under a test name: other metrics, so
    lines break elsewhere than with the system font."""
    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "Test-Vera" not in pdfmetrics.getRegisteredFontNames():
        path = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
        pdfmetrics.registerFont(TTFont("Test-Vera", str(path)))
    return "Test-Vera"


def displayed(paragraph) -> list[str]:
    shown = report_text._display_lines(paragraph, paragraph.blPara)
    return [" ".join(words) for _, words in shown.lines]


@pytest.mark.parametrize("font_name", ["system", "vera"])
def test_a_page_break_does_not_change_the_display_order(font_name) -> None:
    # Regression (Milestone 6.8, found by CI on Linux): a part continued after a page
    # break was resolved without the text before it, so a number starting the part
    # ("33" continuing "...שורה 33") was drawn on the left instead of in its run.
    name = report_font().regular if font_name == "system" else vera_font()
    style = ParagraphStyle("t", fontName=name, fontSize=12, leading=16)
    text = " ".join(f"שורה {n} עם מילים בעברית" for n in range(150))
    # Break the page right before a line that starts with a number, whatever the
    # font's metrics, so that case is always exercised (ReportLab keeps at least two
    # lines on each side of a break).
    for width in range(300, 520, 20):
        whole = bidi_paragraph(text, style)
        whole.wrap(width, 10_000)
        logical = [" ".join(words) for _, words in whole.blPara.lines]
        starts = [i for i in range(2, len(logical) - 1) if logical[i][0].isdigit()]
        if starts:
            k = starts[0]
            break
    else:
        pytest.fail("no line starts with a number at any width tried")
    expected = displayed(whole)
    paragraph = bidi_paragraph(text, style)
    paragraph.wrap(width, 10_000)
    first, rest = paragraph.split(width, k * 16 + 1)
    for part in (first, rest):
        part.wrap(width, 10_000)
    assert [" ".join(w) for _, w in rest.blPara.lines] == logical[k:]
    assert displayed(first) + displayed(rest) == expected  # as if there were no break
    number = logical[k].split(" ")[0]
    assert displayed(rest)[0].endswith(" " + number)  # in its right-to-left run


def test_a_paragraph_over_three_pages_keeps_its_context() -> None:
    style = ParagraphStyle("t", fontName=report_font().regular, fontSize=12, leading=16)
    text = " ".join(f"שורה {n} עם מילים בעברית" for n in range(150))
    # Two page breaks, each before a line that starts with a number (at least two
    # lines on each side of every break), whatever the font's metrics.
    for width in range(300, 520, 20):
        whole = bidi_paragraph(text, style)
        whole.wrap(width, 10_000)
        logical = [" ".join(words) for _, words in whole.blPara.lines]
        starts = [i for i in range(2, len(logical) - 1) if logical[i][0].isdigit()]
        pairs = [(a, b) for a in starts for b in starts if b - a >= 2]
        if pairs:
            k1, k2 = pairs[0]
            break
    else:
        pytest.fail("no two lines start with a number at any width tried")
    expected = displayed(whole)
    paragraph = bidi_paragraph(text, style)
    paragraph.wrap(width, 10_000)
    first, rest = paragraph.split(width, k1 * 16 + 1)
    rest.wrap(width, 10_000)
    second, third = rest.split(width, (k2 - k1) * 16 + 1)  # the continuation splits again
    parts = (first, second, third)
    for part in parts:
        part.wrap(width, 10_000)
    assert [line for part in parts for line in displayed(part)] == expected


# --- Printable text -------------------------------------------------------------------


def test_printable_marks_and_counts_in_reading_order() -> None:
    printable = Printable()
    assert printable.text("city", ASCII) == "city"
    assert printable.text("עיר", WIDE) == "עיר"  # logical: paragraphs reorder it
    assert printable.text(SHALOM, WIDE) == SHALOM  # points kept
    assert printable.text("Zürich", ASCII) == f"Z{MISSING_GLYPH}rich"  # never dropped
    assert printable.text("数据", ASCII) == MISSING_GLYPH * 2
    assert printable.text("مدينة", WIDE) == UNSHAPED  # Arabic needs shaping: never garbled
    assert printable.text("city मुंबई", WIDE) == UNSHAPED
    assert (printable.reordered_texts, printable.missing_glyphs, printable.unshaped_texts) == (
        2,
        3,
        2,
    )


def test_printable_handles_none_controls_and_numbers() -> None:
    printable = Printable()
    assert printable.text(None, ASCII) == ""
    assert printable.text(12.5, ASCII) == "12.5"
    assert printable.text("a\tb\nc", ASCII) == "a b c"  # line breaks and tabs: spaces
    assert printable.text("a\x07b c", ASCII) == "a b c"  # one line, nothing drawn
    assert printable.text("a‫b‬", ASCII) == "a‫b‬"  # direction controls
    assert printable.missing_glyphs == 0


def test_hebrew_cantillation_the_font_lacks_is_marked() -> None:
    font = ReportFont("R", "RB", "Test", frozenset(range(32, 127)) | HEBREW)
    printable = Printable()
    assert printable.text("ב֑", font) == "ב" + MISSING_GLYPH  # etnahta: not in the font
    assert printable.missing_glyphs == 1


# --- The font -------------------------------------------------------------------------


def test_the_font_covers_hebrew_where_the_system_has_a_unicode_font() -> None:
    font = report_font()
    assert font.covers("A") and font.covers("é")
    if font.family != "Bitstream Vera":
        assert all(font.covers(c) for c in "שָׁלוֹם→")


def vera(folder: Path, regular: str, bold: str) -> None:
    import reportlab

    fonts = Path(reportlab.__file__).parent / "fonts"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(fonts / "Vera.ttf", folder / regular)
    shutil.copy(fonts / "VeraBd.ttf", folder / bold)


@pytest.fixture
def fonts(monkeypatch):
    """report_font() searching only the given folders (its cache cleared around it)."""

    def use(folders=(), trees=()):
        report_font.cache_clear()
        monkeypatch.setattr(report_text, "_FONT_DIRS", tuple(folders))
        monkeypatch.setattr(report_text, "_FONT_TREES", tuple(trees))
        return report_font()

    yield use
    report_font.cache_clear()


def test_dejavu_is_preferred_and_found_anywhere_under_the_font_tree(fonts, tmp_path) -> None:
    vera(tmp_path / "fonts" / "truetype" / "liberation", *_files("Liberation Sans"))
    vera(tmp_path / "fonts" / "dejavu-core" / "x", *_files("DejaVu Sans"))
    assert fonts(trees=[tmp_path / "fonts"]).family == "DejaVu Sans"
    assert fonts(folders=[tmp_path / "fonts" / "truetype" / "liberation"]).family == (
        "Liberation Sans"
    )


def _files(family: str) -> tuple[str, str]:
    return next(files for name, files in report_text._CANDIDATES if name == family)


def test_without_system_fonts_the_bundled_latin_font_is_used(fonts) -> None:
    font = fonts()
    assert font.family == "Bitstream Vera"
    assert font.covers("é") and not font.covers("ש")
    printable = Printable()
    assert printable.text("עיר", font) == MISSING_GLYPH * 3  # marked, and counted
    assert printable.missing_glyphs == 3


def test_a_damaged_font_file_is_skipped(fonts, tmp_path) -> None:
    (tmp_path / "DejaVuSans.ttf").write_bytes(b"not a font")
    (tmp_path / "DejaVuSans-Bold.ttf").write_bytes(b"not a font")
    assert fonts(folders=[tmp_path]).family == "Bitstream Vera"


def test_deployment_declares_the_font_and_the_bidi_library(project_root) -> None:
    packages = (project_root / "packages.txt").read_text(encoding="utf-8").split()
    assert {"chromium", "fonts-dejavu-core"} <= set(packages)  # PNG export and the report
    requirements = (project_root / "requirements.txt").read_text(encoding="utf-8")
    assert "python-bidi~=0.6.12" in requirements.splitlines()
