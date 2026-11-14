"""Semantic type inference (core/profiling/semantic_types.py)."""

from datetime import date, datetime, time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.common.data_types import (
    ColumnKind,
    ImportOptions,
    MismatchCount,
    MismatchReason,
    SemanticInference,
    SemanticType,
)
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling.semantic_types import (
    DATE_FORMATS,
    LIKELY_SHARE,
    MIN_VALUES,
    MIXED_SHARE,
    infer_semantic_type,
    infer_with_mismatches,
    mismatch_mask,
    recognized_values,
    significant_digits,
)


def text(*values: object, name: str = "column") -> pd.Series:
    """A column as a CSV import stores text: pandas' string dtype, missing as NaN."""
    return pd.Series(list(values), name=name, dtype="str")


def objects(*values: object, name: str = "column") -> pd.Series:
    """A worksheet column that mixes Python value types."""
    return pd.Series(list(values), name=name, dtype=object)


def infer(series: pd.Series) -> SemanticInference:
    return infer_semantic_type(series)


def reasons(inference: SemanticInference) -> dict[str, int]:
    return {reason.label: reason.count for reason in inference.mismatch_reasons}


@pytest.fixture(scope="module")
def sample(project_root: Path) -> pd.DataFrame:
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    return read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions()).data


def test_documented_thresholds() -> None:
    assert (MIN_VALUES, LIKELY_SHARE, MIXED_SHARE) == (5, 0.90, 0.50)
    assert [fmt.label for fmt in DATE_FORMATS] == [
        "YYYY-MM-DD",
        "YYYY-MM-DD HH:MM:SS",
        "YYYY-MM-DD HH:MM",
        "YYYY-MM-DDTHH:MM:SS",
        "YYYY/MM/DD",
        "DD/MM/YYYY",
        "MM/DD/YYYY",
        "DD.MM.YYYY",
    ]


# --- Stored types map directly -------------------------------------------------------


@pytest.mark.parametrize(
    ("series", "stored", "semantic", "label"),
    [
        (pd.Series([1, 2, 3, 4, 5]), ColumnKind.INTEGER, SemanticType.NUMERIC, "Numeric"),
        (pd.Series([1.5, np.nan, 2.0]), ColumnKind.DECIMAL, SemanticType.NUMERIC, "Numeric"),
        (pd.Series([True, False, True]), ColumnKind.BOOLEAN, SemanticType.BOOLEAN, "Boolean"),
        (
            pd.Series(pd.to_datetime(["2025-01-01", None])),
            ColumnKind.DATETIME,
            SemanticType.DATE,
            "Date",
        ),
        (pd.Series([np.nan, np.nan]), ColumnKind.EMPTY, SemanticType.EMPTY, "Empty"),
    ],
)
def test_stored_types_keep_their_meaning(series, stored, semantic, label) -> None:
    inference = infer(series)
    assert inference.stored_kind is stored
    assert inference.semantic_type is semantic
    assert inference.inferred is False
    assert inference.label == label
    assert inference.mismatch_count == 0
    assert inference.reference_type is None
    expected_evaluated = int(series.notna().sum())
    assert inference.evaluated == inference.recognized == expected_evaluated


def test_empty_column_has_no_recognition_percentage() -> None:
    assert infer(pd.Series([None, None], dtype=object)).recognition_pct is None


# --- Integer identifiers -------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["id", "customer_id", "customerId", "Order ID", "zip", "Postal Code", "SKU", "phone"]
)
def test_unique_integers_with_identifier_names_are_likely_identifiers(name: str) -> None:
    inference = infer_semantic_type(pd.Series(range(1000, 1010)), name=name)
    assert inference.semantic_type is SemanticType.IDENTIFIER
    assert inference.inferred is True
    assert inference.label == "Likely Identifier"
    assert any("column name contains" in signal for signal in inference.identifier_signals)
    assert "100% of values are distinct" in inference.identifier_signals


@pytest.mark.parametrize("name", ["paid", "valid", "idea", "video", "quantity", "price", "zipper"])
def test_identifier_hints_must_be_whole_words(name: str) -> None:
    assert infer_semantic_type(pd.Series(range(10)), name=name).semantic_type is (
        SemanticType.NUMERIC
    )


def test_integer_identifier_needs_mostly_distinct_values() -> None:
    repeated = pd.Series([1, 1, 2, 2, 3, 3, 4, 4, 5, 5], name="store_id")
    assert infer(repeated).semantic_type is SemanticType.NUMERIC
    few = pd.Series([1, 2, 3, 4], name="store_id")
    assert infer(few).semantic_type is SemanticType.NUMERIC


def test_decimal_columns_are_never_identifiers() -> None:
    assert infer(pd.Series([1.5, 2.5, 3.5, 4.5, 5.5], name="id")).semantic_type is (
        SemanticType.NUMERIC
    )


# --- Insufficient data ---------------------------------------------------------------


def test_too_few_values_are_text_with_insufficient_data() -> None:
    inference = infer(text("1", "2", "3", "4", None, None))
    assert inference.semantic_type is SemanticType.TEXT
    assert inference.insufficient_data is True
    assert inference.evaluated == 4
    assert inference.mismatch_count == 0


def test_five_values_are_enough() -> None:
    inference = infer(text("1", "2", "3", "4", "5"))
    assert inference.semantic_type is SemanticType.NUMERIC
    assert inference.insufficient_data is False


# --- Likely Numeric ------------------------------------------------------------------


@pytest.mark.parametrize("value", ["7", "+1", "-2.5", ".5", "1e3", "4.0E-2", " 7 ", "0", "0.25"])
def test_number_like_values(value: str) -> None:
    inference = infer(text(value, "1", "2", "3", "4", "5", "6", "8", "9", "10"))
    assert inference.semantic_type is SemanticType.NUMERIC
    assert inference.recognized == 10


@pytest.mark.parametrize(
    "value", ["1,234", "$5", "5%", "1.2.3", "inf", "nan", "0x10", "12 kg", "two", "1 000", "--1"]
)
def test_values_that_are_not_numbers(value: str) -> None:
    inference = infer(text(value, "1", "2", "3", "4", "5", "6", "8", "9", "10"))
    assert inference.semantic_type is SemanticType.NUMERIC
    assert inference.recognized == 9
    assert reasons(inference) == {"not a number": 1}


def test_likely_numeric_reports_recognition_and_mismatches() -> None:
    values = ["4", "two", "7", None, "1", "3", "   "] + [str(n) for n in range(10, 30)]
    series = pd.Series(values, index=[f"r{i}" for i in range(len(values))], dtype="str")
    inference = infer(series)
    assert inference.label == "Likely Numeric"
    assert inference.stored_kind is ColumnKind.TEXT
    assert inference.reference_type is SemanticType.NUMERIC
    assert inference.evaluated == 26
    assert inference.recognized == 24
    assert inference.recognition_pct == pytest.approx(100 * 24 / 26)
    assert inference.mismatch_count == 2
    assert reasons(inference) == {"not a number": 1, "blank text": 1}
    assert [(e.row, e.value, e.reason) for e in inference.mismatch_examples] == [
        ("r1", "two", MismatchReason.NOT_A_NUMBER),
        ("r6", "   ", MismatchReason.BLANK),
    ]


def test_ninety_percent_is_the_likely_threshold() -> None:
    at_threshold = infer(text(*[str(i) for i in range(9)], "x"))
    assert at_threshold.semantic_type is SemanticType.NUMERIC
    below = infer(text(*[str(i) for i in range(8)], "x", "y"))
    assert below.semantic_type is SemanticType.MIXED


def test_examples_are_limited_to_five_but_counts_are_complete() -> None:
    inference = infer(text(*[str(i) for i in range(95)], *[f"w{i}" for i in range(9)]))
    assert inference.mismatch_count == 9
    assert len(inference.mismatch_examples) == 5
    assert inference.mismatch_reasons == (MismatchCount(MismatchReason.NOT_A_NUMBER, 9),)


def test_full_mismatch_list_is_complete_in_row_order_with_positions() -> None:
    values = [str(i) for i in range(95)] + [f"w{i}" for i in range(9)]
    series = pd.Series(values, index=range(1000, 1000 + len(values)), dtype="str")
    inference, mismatches = infer_with_mismatches(series)
    assert len(mismatches) == inference.mismatch_count == 9
    assert [m.value for m in mismatches] == [f"w{i}" for i in range(9)]
    assert [m.position for m in mismatches] == list(range(95, 104))
    assert [m.row for m in mismatches] == list(range(1095, 1104))  # labels kept apart
    assert mismatches[:5] == inference.mismatch_examples


def test_positions_skip_missing_values_correctly() -> None:
    series = text(None, "1", None, "2", "x", "3", "4", "5", "6", "7", "8", "9", "10")
    _, mismatches = infer_with_mismatches(series)
    assert [(m.position, m.value) for m in mismatches] == [(4, "x")]
    assert infer_semantic_type(series).mismatch_count == 1  # missing values never count


def test_infer_semantic_type_matches_the_full_variant() -> None:
    series = text(*[f"2025-01-{d:02d}" for d in range(1, 20)], "03/04/2025", "bad")
    inference, mismatches = infer_with_mismatches(series)
    assert inference == infer_semantic_type(series)
    assert [m.reason for m in mismatches] == [
        MismatchReason.AMBIGUOUS_DATE,
        MismatchReason.NOT_A_DATE,
    ]


# --- Identifiers stored as text ------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("order_id", [f"ORD-{100000 + i}" for i in range(20)]),
        ("customerId", ["CUST-1", "CUST-2", "CUST-1", "CUST-3", "CUST-1", "CUST-2"]),
        ("SKU", ["A1B2", "X9", "QZ-7/2", "K#4", "M_55", "P.12"]),
        ("Order ID", [*(f"OR{i}" for i in range(9)), "no code"]),  # exactly 90%
    ],
)
def test_text_codes_with_identifier_names_are_likely_identifiers(name, values) -> None:
    inference = infer(text(*values, name=name))
    assert inference.label == "Likely Identifier"
    assert inference.mismatch_count == 0
    assert inference.reference_type is None
    assert any("look like codes" in signal for signal in inference.identifier_signals)


def test_text_identifiers_need_an_identifier_name() -> None:
    assert infer(text(*(f"ORD-{i}" for i in range(10)), name="reference")).label == "Text"


@pytest.mark.parametrize(
    "values",
    [
        ["US", "GB", "DE", "FR", "US"],  # codes without digits stay categories
        ["Order 1", "Order 2", "Order 3", "Order 4", "Order 5"],  # spaces: not a code
        [*(f"OR{i}" for i in range(8)), "no code", "none"],  # 80% code-like
    ],
)
def test_uncertain_text_identifiers_stay_text(values) -> None:
    assert infer(text(*values, name="order_id")).semantic_type is SemanticType.TEXT


def test_numeric_and_date_rules_take_precedence_over_identifier_names() -> None:
    assert infer(text("1", "2", "3", "4", "x", *map(str, range(5, 20)), name="id")).label == (
        "Likely Numeric"
    )
    dates = text(*(f"2025-01-{d:02d}" for d in range(1, 11)), name="batch_id")
    assert infer(dates).label == "Likely Date"


def test_mixed_object_identifiers_count_integer_numbers_as_codes() -> None:
    series = objects(1001, 1002, "C-17", 1004.0, "C-22", name="client_id")
    assert infer(series).label == "Likely Identifier"


@pytest.mark.parametrize(
    "values",
    [
        ("02134", "10001", "90210", "60601", "73301"),
        ("007", "123", "456", "789", "321"),
        ("-007", "1", "2", "3", "4"),
    ],
)
def test_leading_zero_codes_are_identifiers_not_numbers(values) -> None:
    inference = infer(text(*values))
    assert inference.semantic_type is SemanticType.IDENTIFIER
    assert inference.label == "Likely Identifier"
    assert "leading zeros" in inference.identifier_signals[0]
    assert inference.mismatch_count == 0
    assert inference.reference_type is None
    assert recognized_values(text(*values), inference) is None


@pytest.mark.parametrize("values", [("0", "1", "2", "3", "4"), ("0.5", "1.5", "2", "3", "4")])
def test_zero_and_decimals_below_one_are_not_leading_zeros(values) -> None:
    assert infer(text(*values)).semantic_type is SemanticType.NUMERIC


def test_alphanumeric_codes_are_text() -> None:
    inference = infer(text("ORD-1", "ORD-2", "ORD-3", "ORD-4", "ORD-5"))
    assert inference.semantic_type is SemanticType.TEXT
    assert inference.mismatch_count == 0


# --- Likely Date ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "label"),
    [
        (("2025-01-31", "2025-02-01", "2024-12-25", "2025-03-15", "2025-07-04"), "YYYY-MM-DD"),
        (("2025-01-31 08:30:00",) * 5, "YYYY-MM-DD HH:MM:SS"),
        (("2025-01-31 08:30",) * 5, "YYYY-MM-DD HH:MM"),
        (("2025-01-31T08:30:00",) * 5, "YYYY-MM-DDTHH:MM:SS"),
        (("2025/01/31",) * 5, "YYYY/MM/DD"),
        (("31/01/2025", "1/2/2025", "15/03/2025", "20/04/2025", "25/12/2025"), "DD/MM/YYYY"),
        (("01/31/2025", "2/1/2025", "03/15/2025", "04/20/2025", "12/25/2025"), "MM/DD/YYYY"),
        (("31.01.2025", "1.2.2025", "15.03.2025", "20.04.2025", "25.12.2025"), "DD.MM.YYYY"),
    ],
)
def test_supported_date_formats(values, label: str) -> None:
    inference = infer(text(*values))
    assert inference.semantic_type is SemanticType.DATE
    assert inference.label == "Likely Date"
    assert inference.date_format_label == label
    assert inference.ambiguous_date_order is False
    assert inference.recognized == 5


def test_impossible_calendar_dates_are_not_dates() -> None:
    inference = infer(text(*[f"2025-01-{day:02d}" for day in range(1, 11)], "2025-02-30"))
    assert inference.semantic_type is SemanticType.DATE
    assert inference.recognized == 10
    assert reasons(inference) == {"not a date": 1}


def test_unsupported_date_styles_are_text() -> None:
    for values in (
        ("Jan 5, 2025",) * 5,
        ("05-01-25",) * 5,
        ("20250105", "20250106", "20250107", "20250108", "20250109"),
    ):
        assert infer(text(*values)).semantic_type is not SemanticType.DATE


def test_values_in_another_date_format_are_mismatches_with_the_format_named() -> None:
    iso = [f"2025-01-{day:02d}" for day in range(1, 19)]
    inference = infer(text(*iso, "12/31/2025", "03/04/2025", "not a date"))
    assert inference.date_format_label == "YYYY-MM-DD"
    assert inference.recognized == 18
    assert reasons(inference) == {
        "different date format (MM/DD/YYYY)": 1,
        "ambiguous day/month order (DD/MM/YYYY or MM/DD/YYYY)": 1,
        "not a date": 1,
    }


def test_ambiguous_day_month_order_is_reported_without_choosing() -> None:
    series = text("01/02/2025", "03/04/2025", "05/06/2025", "07/08/2025", "09/10/2025")
    inference = infer(series)
    assert inference.semantic_type is SemanticType.DATE
    assert inference.ambiguous_date_order is True
    assert inference.date_format is None
    assert inference.date_format_label == "DD/MM/YYYY or MM/DD/YYYY"
    assert inference.recognized == 5
    assert recognized_values(series, inference) is None  # no statistics on a guess


def test_one_unambiguous_value_decides_the_day_month_order() -> None:
    inference = infer(text("01/02/2025", "03/04/2025", "05/06/2025", "07/08/2025", "12/31/2025"))
    assert inference.ambiguous_date_order is False
    assert inference.date_format_label == "MM/DD/YYYY"
    assert inference.recognized == 5


# --- Mixed and Text ------------------------------------------------------------------


def test_mostly_numbers_below_the_likely_threshold_is_mixed() -> None:
    inference = infer(text("1", "2", "3", "4", "5", "x", "y", "z"))
    assert inference.semantic_type is SemanticType.MIXED
    assert inference.label == "Mixed"
    assert inference.inferred is False
    assert inference.reference_type is SemanticType.NUMERIC
    assert inference.recognition_pct == pytest.approx(62.5)
    assert inference.mismatch_count == 3


def test_mostly_dates_below_the_likely_threshold_is_mixed_on_dates() -> None:
    inference = infer(text("2025-01-01", "2025-01-02", "2025-01-03", "TBD", "unknown", "n/a?"))
    assert inference.semantic_type is SemanticType.MIXED
    assert inference.reference_type is SemanticType.DATE
    assert inference.date_format_label == "YYYY-MM-DD"
    assert reasons(inference) == {"not a date": 3}


def test_half_iso_half_us_dates_is_mixed_on_the_dominant_format() -> None:
    inference = infer(text("2025-01-01", "2025-01-02", "2025-01-03", "12/30/2025", "12/31/2025"))
    assert inference.semantic_type is SemanticType.MIXED
    assert inference.reference_type is SemanticType.DATE
    assert inference.date_format_label == "YYYY-MM-DD"
    assert reasons(inference) == {"different date format (MM/DD/YYYY)": 2}


def test_text_with_some_numbers_has_no_mismatches() -> None:
    inference = infer(text("Cookbook", "Yoga Mat", "7", "Smart Watch", "42", "Socks", "Mug"))
    assert inference.semantic_type is SemanticType.TEXT
    assert inference.recognition_pct == 100
    assert inference.mismatch_count == 0
    assert inference.reference_type is None


@pytest.mark.parametrize("values", [("$1", "$2", "$3", "$4", "$5"), ("1,200", "3,400") * 3])
def test_formatted_numbers_stay_text(values) -> None:
    assert infer(text(*values)).semantic_type is SemanticType.TEXT


# --- Columns of mixed Python objects (worksheets) ------------------------------------


def test_python_numbers_and_strings_in_one_column() -> None:
    series = objects(1, 2, "A7", 4, 5, 6.5, 7, 8, 9, 10)
    inference = infer(series)
    assert inference.stored_kind is ColumnKind.MIXED
    assert inference.semantic_type is SemanticType.NUMERIC
    assert inference.recognized == 9
    assert [example.value for example in inference.mismatch_examples] == ["A7"]
    values = recognized_values(series, inference)
    assert values.tolist()[:2] == [1.0, 2.0]
    assert np.isnan(values.iloc[2])


def test_python_dates_and_strings_in_one_column() -> None:
    dates = [datetime(2025, month, 1) for month in range(1, 9)]
    series = objects(*dates, "2025-09-01", "n/a")
    inference = infer(series)
    assert inference.semantic_type is SemanticType.DATE
    assert inference.recognized == 9
    assert reasons(inference) == {"not a date": 1}
    values = recognized_values(series, inference)
    assert values.iloc[0] == pd.Timestamp("2025-01-01")
    assert values.iloc[8] == pd.Timestamp("2025-09-01")
    assert pd.isna(values.iloc[9])


def test_booleans_are_not_numbers_in_mixed_columns() -> None:
    inference = infer(objects(True, False, 1, "x", "y", "z"))
    assert inference.semantic_type is SemanticType.TEXT


def test_times_of_day_are_date_like_but_not_calendar_dates() -> None:
    series = objects(time(8), time(9), time(10), time(11), time(12), date(2025, 1, 1))
    inference = infer(series)
    assert inference.semantic_type is SemanticType.DATE
    assert recognized_values(series, inference).isna().sum() == 5


# --- mismatch_mask -------------------------------------------------------------------


def test_mismatch_mask_marks_exactly_the_mismatches() -> None:
    series = text("1", None, "two", "3", "4", "5", "6", "7", "8", "9", "10")
    inference = infer(series)
    mask = mismatch_mask(series, inference)
    assert mask.index.equals(series.index)
    assert mask.tolist() == [False, False, True] + [False] * 8
    assert int(mask.sum()) == inference.mismatch_count


def test_mismatch_mask_with_duplicate_row_labels() -> None:
    series = pd.Series(["1", "2", "x", "4", "5", "6", "7", "8", "9", "10"], index=[0] * 10)
    mask = mismatch_mask(series, infer(series))
    assert mask.tolist() == [False, False, True] + [False] * 7


@pytest.mark.parametrize(
    "series",
    [
        text("Cookbook", "7", "Mug", "Socks", "Pan"),
        text("02134", "10001", "x", "60601", "73301", "90210", "11111", "22222", "33333", "44444"),
        pd.Series([1, 2, 3]),
        pd.Series([None, None], dtype=object),
    ],
    ids=["text", "identifier", "stored-numeric", "empty"],
)
def test_mismatch_mask_is_empty_without_a_reference_type(series: pd.Series) -> None:
    assert not mismatch_mask(series, infer(series)).any()


def test_ambiguous_dates_match_both_orders() -> None:
    series = text("01/02/2025", "03/04/2025", "05/06/2025", "07/08/2025", "09/10/2025", "x")
    inference = infer(series)
    assert mismatch_mask(series, inference).tolist() == [False] * 5 + [True]


# --- recognized_values ---------------------------------------------------------------


def test_recognized_values_parse_likely_numbers_without_changing_the_column() -> None:
    series = text(" 4 ", "two", "1e2", None, "-3.5", "5", "6", "7", "8", "9", "10")
    before = series.copy()
    values = recognized_values(series, infer(series))
    assert values.dtype == np.float64
    assert values.iloc[0] == 4.0
    assert np.isnan(values.iloc[1])
    assert values.iloc[2] == 100.0
    assert np.isnan(values.iloc[3])
    assert values.iloc[4] == -3.5
    pd.testing.assert_series_equal(series, before)


def test_recognized_values_parse_likely_dates_with_the_dominant_format() -> None:
    days = [f"{day:02d}/01/2025" for day in range(13, 21)]  # day first: 13/01 to 20/01
    series = text("01/02/2025", *days, "x")
    inference = infer(series)
    assert inference.date_format_label == "DD/MM/YYYY"
    values = recognized_values(series, inference)
    assert values.iloc[0] == pd.Timestamp("2025-02-01")
    assert values.iloc[1] == pd.Timestamp("2025-01-13")
    assert pd.isna(values.iloc[9])


def test_recognized_values_for_stored_types() -> None:
    numbers = pd.Series([1.0, 2.0, np.nan])
    assert recognized_values(numbers, infer(numbers)) is numbers
    flags = pd.Series([True, False])
    assert recognized_values(flags, infer(flags)) is None
    words = text("a", "b", "c", "d", "e")
    assert recognized_values(words, infer(words)) is None
    mixed = text("1", "2", "3", "x", "y")
    assert recognized_values(mixed, infer(mixed)) is None


# --- No mutation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "series",
    [
        text(" 4 ", "two", None, "5", "6", "7", "8", "9", "10", "11"),
        text("2025-01-01", "12/31/2025", "2025-01-03", "2025-01-04", "2025-01-05"),
        objects(1, "A7", 3.5, datetime(2025, 1, 1), None, True),
        pd.Series(range(10), name="customer_id"),
    ],
    ids=["likely-numeric", "likely-date", "mixed-objects", "integer-identifier"],
)
def test_inference_never_changes_the_column(series: pd.Series) -> None:
    before = series.copy(deep=True)
    inference = infer(series)
    mismatch_mask(series, inference)
    recognized_values(series, inference)
    pd.testing.assert_series_equal(series, before)


# --- Sample dataset (reference values in the approved plan) --------------------------


def test_sample_dataset_semantic_types(sample: pd.DataFrame) -> None:
    before = sample.copy(deep=True)
    results = {name: infer(sample[name]) for name in sample.columns}
    pd.testing.assert_frame_equal(sample, before)

    quantity = results["quantity"]
    assert quantity.label == "Likely Numeric"
    assert round(quantity.recognition_pct, 1) == 99.2
    assert reasons(quantity) == {"not a number": 8}

    order_date = results["order_date"]
    assert order_date.label == "Likely Date"
    assert order_date.date_format_label == "YYYY-MM-DD"
    assert round(order_date.recognition_pct, 1) == 98.0
    assert order_date.mismatch_count == 20
    assert reasons(order_date) == {
        "different date format (MM/DD/YYYY)": 13,
        "ambiguous day/month order (DD/MM/YYYY or MM/DD/YYYY)": 7,
    }

    assert {name: result.label for name, result in results.items()} == {
        "order_id": "Likely Identifier",
        "order_date": "Likely Date",
        "customer_id": "Likely Identifier",
        "customer_segment": "Text",
        "country": "Text",
        "city": "Text",
        "product_category": "Text",
        "product_name": "Text",
        "unit_price": "Numeric",
        "quantity": "Likely Numeric",
        "discount_pct": "Numeric",
        "order_total": "Numeric",
        "payment_method": "Text",
        "order_status": "Text",
        "gift_message": "Empty",
    }


def test_mask_and_inference_agree_on_every_sample_column(sample: pd.DataFrame) -> None:
    for name in sample.columns:
        inference = infer(sample[name])
        assert int(mismatch_mask(sample[name], inference).sum()) == inference.mismatch_count, name


# --- Long numeric codes --------------------------------------------------------------


def test_numbers_with_more_than_fifteen_digits_are_identifiers() -> None:
    inference = infer(text(*(f"40000000000000{n:02d}" for n in range(10))))
    assert inference.label == "Likely Identifier"
    assert "more than 15 digits" in inference.identifier_signals[0]
    assert inference.reference_type is None  # never recommended for numeric conversion


def test_fifteen_digit_numbers_remain_numeric() -> None:
    inference = infer(text(*(f"1234567890123{n:02d}" for n in range(10)), "0.5"))
    assert inference.label == "Likely Numeric"


@pytest.mark.parametrize(
    ("value", "digits"),
    [("-0012.50", 4), ("1.5e3", 2), ("+000", 0), (".000123", 3), ("12345678901234567890", 20)],
)
def test_significant_digits(value: str, digits: int) -> None:
    assert significant_digits(pd.Series([value], dtype="str")).tolist() == [digits]
