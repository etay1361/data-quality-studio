"""Text for the PDF report: a Unicode font, right-to-left display order, and markers.

Fonts. ReportLab's standard fonts cover Latin-1 only. ``report_font`` registers the
first TrueType family found on this computer, in this order: DejaVu Sans, Arial,
Liberation Sans, Segoe UI (each regular and bold), then ReportLab's own Bitstream Vera
(always available; basic Latin only). The fonts are read from the system at run time,
never bundled; the PDF embeds the glyphs it uses (each of these fonts allows embedding).
On Linux (Streamlit Community Cloud), ``packages.txt`` installs ``fonts-dejavu-core``.

Right-to-left text. ReportLab draws text in the order it is given, so text is put in
display order with the Unicode Bidirectional Algorithm (UAX #9) for a left-to-right
paragraph (the report's direction). The embedding levels (explicit controls, weak and
neutral types, bracket pairs; rules X1 to I2) are resolved by ``python-bidi``, which
wraps the Rust ``unicode-bidi`` crate, for the whole paragraph. The line rules L1 to L4
are applied here to each line after the paragraph is wrapped (``bidi_paragraph``), as
UAX #9 requires and as ``python-bidi`` does not do for wrapped text: trailing spaces
take the paragraph level (L1), levels are reversed (L2), and mirrored characters such
as brackets are mirrored at right-to-left levels (L4). Rule L3 (combining marks after
their letters) is for renderers that expect it: ReportLab does not position marks, and
Hebrew fonts draw a zero-width point onto the letter after it in drawing order, so the
points of a right-to-left letter stay just before it, where they are drawn on it.
Direction controls are used for the levels and are not drawn.

Nothing is replaced silently. A character the font cannot draw is printed as ``[?]``,
and text in a script that needs letter shaping (Arabic, Syriac, Thaana, N'Ko, and the
Indic and Southeast Asian scripts), which this build cannot shape, is printed as
``[text in an unsupported script]``; ``Printable`` counts both, and the report and the
Export page say how many.
"""

import functools
import os
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

MISSING_GLYPH: Final = "[?]"
UNSHAPED: Final = "[text in an unsupported script]"
_RTL: Final = frozenset({"R", "AL"})
# Scripts that need letter shaping (contextual forms or reordering) to be readable.
_SHAPED_RANGES: Final = (
    (0x0600, 0x08FF),  # Arabic, Syriac, Thaana, N'Ko, Samaritan, Mandaic, Arabic Extended
    (0x0900, 0x0DFF),  # Indic scripts
    (0x0F00, 0x0FFF),  # Tibetan
    (0x1000, 0x109F),  # Myanmar
    (0x1780, 0x17FF),  # Khmer
    (0xFB50, 0xFDFF),  # Arabic Presentation Forms-A
    (0xFE70, 0xFEFF),  # Arabic Presentation Forms-B
)
_CANDIDATES: Final = (
    ("DejaVu Sans", ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")),
    ("Arial", ("arial.ttf", "arialbd.ttf")),
    ("Arial", ("Arial.ttf", "Arial Bold.ttf")),
    ("Liberation Sans", ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf")),
    ("Segoe UI", ("segoeui.ttf", "segoeuib.ttf")),
)
_FONT_DIRS: Final = (
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts/truetype/liberation2"),
    Path("/usr/share/fonts/TTF"),
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts/Supplemental"),
)
_FONT_TREES: Final = (Path("/usr/share/fonts"),)  # searched when no folder above has one


@dataclass(frozen=True)
class ReportFont:
    """The registered font family: ReportLab names, the family's name, and its glyphs."""

    regular: str
    bold: str
    family: str
    codepoints: frozenset[int]

    def covers(self, character: str) -> bool:
        return character.isspace() or ord(character) in self.codepoints


@functools.cache
def report_font() -> ReportFont:
    """Register the first available family (once per process) and return it."""
    from reportlab.pdfbase import pdfmetrics  # noqa: PLC0415
    from reportlab.pdfbase.ttfonts import TTFont  # noqa: PLC0415

    for family, paths in _font_files():
        try:
            return _register(family, *paths, pdfmetrics=pdfmetrics, ttfont=TTFont)
        except Exception:  # noqa: BLE001, S112 a damaged font file: try the next one
            continue
    import reportlab  # noqa: PLC0415

    folder = Path(reportlab.__file__).parent / "fonts"
    return _register(
        "Bitstream Vera",
        folder / "Vera.ttf",
        folder / "VeraBd.ttf",
        pdfmetrics=pdfmetrics,
        ttfont=TTFont,
    )


def _font_files():
    """(family, (regular, bold)) for each candidate found, in order of preference."""
    for family, (regular, bold) in _CANDIDATES:
        for folder in _FONT_DIRS:
            paths = (folder / regular, folder / bold)
            if all(path.is_file() for path in paths):
                yield family, paths
    for family, (regular, bold) in _CANDIDATES:
        for tree in _FONT_TREES:
            if not tree.is_dir():
                continue
            for path in sorted(tree.rglob(regular)):
                if (path.parent / bold).is_file():
                    yield family, (path, path.parent / bold)


def _register(family: str, regular: Path, bold: Path, *, pdfmetrics, ttfont) -> ReportFont:
    from reportlab.lib.fonts import addMapping  # noqa: PLC0415

    names = (f"Report-{family}", f"Report-{family}-Bold")
    regular_font = ttfont(names[0], str(regular))
    pdfmetrics.registerFont(regular_font)
    pdfmetrics.registerFont(ttfont(names[1], str(bold)))
    for italic in (0, 1):
        addMapping(names[0], 0, italic, names[0])
        addMapping(names[0], 1, italic, names[1])
    return ReportFont(names[0], names[1], family, frozenset(regular_font.face.charWidths))


# --- Printable text ------------------------------------------------------------------


@dataclass
class Printable:
    """Counts what could not be printed as is, across a whole report."""

    missing_glyphs: int = 0
    unshaped_texts: int = 0
    reordered_texts: int = 0

    def text(self, value: object, font: ReportFont) -> str:
        """The value as text the font can print, still in logical order (paragraphs and
        ``visual`` put it in display order). Nothing is changed silently."""
        text = "" if value is None else str(value)
        if any(_needs_shaping(character) for character in text):
            self.unshaped_texts += 1
            return UNSHAPED
        if has_rtl(text):
            self.reordered_texts += 1
        out = []
        for character in text:
            category = unicodedata.category(character)
            if category in ("Cc", "Zl", "Zp"):  # line and paragraph breaks: one line
                out.append(" ")
            elif font.covers(character) or category == "Cf":  # Cf: direction controls
                out.append(character)
            else:
                self.missing_glyphs += 1
                out.append(MISSING_GLYPH)
        return "".join(out)


def _needs_shaping(character: str) -> bool:
    code = ord(character)
    return any(low <= code <= high for low, high in _SHAPED_RANGES)


def has_rtl(text: str) -> bool:
    return any(unicodedata.bidirectional(character) in _RTL for character in text)


# --- Display order (UAX #9, left-to-right paragraph) ---------------------------------

_NOT_DRAWN: Final = frozenset({"RLE", "LRE", "RLO", "LRO", "PDF", "BN", "LRI", "RLI", "FSI", "PDI"})
_TRAILING: Final = frozenset({"WS"}) | _NOT_DRAWN
_LEVEL: Final = re.compile(r"Level\(\s*(\d+)")


def levels(text: str) -> list[int]:
    """The resolved embedding level of each character of a left-to-right paragraph
    (rules X1 to I2, by python-bidi, whose debug output lists one level per UTF-8 byte)."""
    from bidi import get_display  # noqa: PLC0415

    info = get_display(text, base_dir="L", debug=True)
    resolved = info.partition("levels:")[2].partition("paragraphs:")[0]
    per_byte = [int(level) for level in _LEVEL.findall(resolved)]
    if len(per_byte) != len(text.encode("utf-8")):
        raise RuntimeError("python-bidi did not report the level of every character.")
    result, position = [], 0
    for character in text:
        result.append(per_byte[position])
        position += len(character.encode("utf-8"))
    return result


def display_order(text: str, line_levels: Sequence[int]) -> list[int]:
    """The positions of one line of ``text`` in display order (rules L1 and L2).
    Direction controls are left out: they are not drawn."""
    classes = [unicodedata.bidirectional(character) for character in text]
    resolved = list(line_levels)
    for index in range(len(text) - 1, -1, -1):  # L1: trailing spaces: paragraph level
        if classes[index] not in _TRAILING:
            break
        resolved[index] = 0
    for index, cls in enumerate(classes):  # L1: a tab, and the spaces before it
        if cls in ("S", "B"):
            resolved[index] = 0
            before = index - 1
            while before >= 0 and classes[before] in _TRAILING:
                resolved[before] = 0
                before -= 1
    # No L3: ReportLab does not position marks, and Hebrew fonts draw a combining mark
    # (zero width) onto the letter that follows it in drawing order. Reversing
    # character by character puts each mark of a right-to-left letter just before it.
    order = list(range(len(text)))
    highest = max(resolved, default=0)
    lowest_odd = min((level for level in resolved if level % 2), default=highest + 1)
    for level in range(highest, lowest_odd - 1, -1):  # L2: reverse, highest level first
        start = 0
        while start < len(order):
            if resolved[order[start]] < level:
                start += 1
                continue
            end = start
            while end < len(order) and resolved[order[end]] >= level:
                end += 1
            order[start:end] = order[start:end][::-1]
            start = end
    return [index for index in order if classes[index] not in _NOT_DRAWN]


def _shown(text: str, index: int, line_levels: Sequence[int]) -> str:
    """L4: a mirrored character (a bracket) at a right-to-left level is mirrored."""
    from bidi.mirror import MIRRORED  # noqa: PLC0415

    character = text[index]
    return MIRRORED.get(character, character) if line_levels[index] % 2 else character


def display(text: str, line_levels: Sequence[int]) -> str:
    """One line in display order (L1, L2, L4), given its paragraph's levels."""
    return "".join(_shown(text, i, line_levels) for i in display_order(text, line_levels))


def visual(text: str) -> str:
    """``text`` as a single line in left-to-right display order."""
    return display(text, levels(text)) if has_rtl(text) else text


# --- Paragraphs ----------------------------------------------------------------------


@functools.cache
def _paragraph_class() -> type:
    from reportlab.platypus import Paragraph  # noqa: PLC0415

    class BidiParagraph(Paragraph):
        """A Paragraph drawn in display order: the levels of the whole paragraph, the
        line rules for each wrapped line. Its lines stay in logical order for wrapping
        and for splitting across pages; only drawing sees them in display order."""

        def split(self, availWidth, availHeight):  # noqa: N803 (ReportLab's names)
            """Each part keeps the whole paragraph's text and where it starts in it, so
            a part continued on the next page is drawn with the paragraph's levels
            (UAX #9 resolves a paragraph as a whole; a page break does not end it)."""
            context = _paragraph_context(self)
            parts = super().split(availWidth, availHeight)
            if context is not None and len(parts) == 2:
                text, start = context
                first, rest = parts
                first._bidi_context = (text, start)
                end = _after_lines(text, start, first.blPara.lines)
                if end is not None:
                    rest._bidi_context = (text, end)
            return parts

        def drawPara(self, debug=0):  # noqa: N802 (ReportLab's name)
            logical = self.blPara
            shown = _display_lines(self, logical)
            if shown is None:
                return super().drawPara(debug)
            self.blPara = shown
            try:
                return super().drawPara(debug)
            finally:
                self.blPara = logical

    return BidiParagraph


def bidi_paragraph(markup: str, style) -> Any:
    """A ReportLab Paragraph whose right-to-left text is drawn in display order."""
    return _paragraph_class()(markup, style)


def _display_lines(paragraph, lines_of):
    if all(isinstance(line, tuple) for line in lines_of.lines):  # (space, words): one style
        joined = " ".join(" ".join(words) for _, words in lines_of.lines)
        if not has_rtl(joined):
            return None
        context = getattr(paragraph, "_bidi_context", None)
        if context is not None:  # a part of a paragraph split across pages
            text, start = context
            return lines_of.clone(lines=_simple_lines(text, lines_of.lines, start))
        text = paragraph.getPlainText()
        # Without its context (it could not be matched), a part is resolved on its own.
        source = text if "".join(joined.split()) == "".join(text.split()) else joined
        return lines_of.clone(lines=_simple_lines(source, lines_of.lines))
    shown = [_styled_line(line) for line in lines_of.lines]  # each line checked for RTL
    if all(after is before for after, before in zip(shown, lines_of.lines, strict=True)):
        return None
    return lines_of.clone(lines=shown)


def _paragraph_context(paragraph) -> tuple[str, int] | None:
    """The whole paragraph's text and where this part starts in it, for right-to-left
    text in one style (styled lines are resolved one by one)."""
    context = getattr(paragraph, "_bidi_context", None)
    if context is not None:
        return context
    text = paragraph.getPlainText()
    return (text, 0) if text and has_rtl(text) else None


def _after_lines(text: str, start: int, lines) -> int | None:
    """Where the text after these lines begins, or None when they cannot be matched."""
    cursor = start
    for line in lines:
        if not isinstance(line, tuple):
            return None
        for word in line[1]:
            at = text.find(word, cursor)
            if at < 0:
                return None
            cursor = at + len(word)
    return cursor


def _simple_lines(text: str, lines, start: int = 0) -> list:
    """Lines of words in one style: the paragraph's levels, each line reordered.
    ``start`` is where these lines begin in ``text`` (a part after a page break)."""
    paragraph_levels = levels(text)
    cursor, result = start, []
    for extra, words in lines:
        line_levels: list[int] = []
        for number, word in enumerate(words):
            at = text.find(word, cursor)
            if at < 0:  # not found as written: this line is resolved on its own
                line_levels = []
                break
            if number:  # the space between two words: the level of the original gap
                line_levels.append(paragraph_levels[cursor] if cursor < at else line_levels[-1])
            line_levels += paragraph_levels[at : at + len(word)]
            cursor = at + len(word)
        line = " ".join(words)
        if not has_rtl(line):
            result.append((extra, list(words)))
            continue
        shown = display(line, line_levels or levels(line)).split(" ")
        result.append((extra, shown if len(shown) == len(words) else list(words)))
    return result


def _styled_line(line):
    """A line of styled fragments: reordered character by character, then regrouped
    into fragments of the same style. The line is resolved on its own."""
    fragments = line.words
    if any(
        not isinstance(getattr(fragment, "text", None), str) or hasattr(fragment, "cbDefn")
        for fragment in fragments
    ):
        return line
    text = "".join(fragment.text for fragment in fragments)
    if not has_rtl(text):
        return line
    owner = [number for number, fragment in enumerate(fragments) for _ in fragment.text]
    line_levels = levels(text)
    regrouped: list[tuple[Any, list[str]]] = []
    for index in display_order(text, line_levels):
        source = fragments[owner[index]]
        if regrouped and regrouped[-1][0] is source:
            regrouped[-1][1].append(_shown(text, index, line_levels))
        else:
            regrouped.append((source, [_shown(text, index, line_levels)]))
    return line.clone(words=[source.clone(text="".join(chars)) for source, chars in regrouped])
