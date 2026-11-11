"""Presentation helpers that do not need a running app (ui/components.py)."""

import numpy as np
import pandas as pd
import pytest

from ui.components import display_frame, format_file_size, inline_code


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("orders.csv", "` orders.csv `"),
        (
            "**bold** _it_ <b>x</b> $x$ :red[y] :smile:",
            "` **bold** _it_ <b>x</b> $x$ :red[y] :smile: `",
        ),
        ("a`b", "`` a`b ``"),
        ("``x```", "```` ``x``` ````"),
        (" padded ", "`  padded  `"),
        ("line one\nline two", "` line one line two `"),
        ("", "`  `"),
    ],
)
def test_inline_code_renders_untrusted_text_literally(text: str, expected: str) -> None:
    assert inline_code(text) == expected


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 bytes"),
        (1023, "1,023 bytes"),
        (1024, "1.0 KB"),
        (124_928, "122.0 KB"),
        (20 * 1024 * 1024, "20.0 MB"),
    ],
)
def test_format_file_size(size: int, expected: str) -> None:
    assert format_file_size(size) == expected


def test_display_frame_shows_mixed_columns_as_text_without_changing_the_source() -> None:
    source = pd.DataFrame(
        {
            "mixed": pd.Series([1, "A7", None, 2.5], dtype=object),
            "number": [1.0, 2.0, np.nan, 4.0],
        }
    )
    shown = display_frame(source)
    assert shown["mixed"].tolist()[:2] == ["1", "A7"]
    assert pd.isna(shown["mixed"].iloc[2])
    assert shown["mixed"].iloc[3] == "2.5"
    assert shown["number"].dtype == np.float64
    assert source["mixed"].tolist()[:2] == [1, "A7"]
