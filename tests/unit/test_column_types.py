"""Conservative CSV column types on import (core/ingestion/column_types.py)."""

import pandas as pd
import pytest

from core.common.data_types import ColumnKind, ImportOptions, ImportType
from core.common.exceptions import ImportOptionsError
from core.ingestion.column_types import apply_column_types, missing_marker_cells, type_column
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling.profiler import profile_dataset


def raw(*values: object) -> pd.Series:
    """A CSV column as the reader keeps it: exact text, ``None`` for empty cells."""
    return pd.Series(list(values), dtype=object)


def typed(*values: object, choice: ImportType | None = None):
    return type_column(raw(*values), position=1, name="column", choice=choice)


def read_csv(text: str, **types: ImportType):
    options = ImportOptions(column_types=tuple(types.items()))
    return read_dataset(SourceFile("data.csv", text.encode()), options)


# --- Codes and identifiers stay text -------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        ("007", "001234", "00045", "000123"),
        ("02134", "10001", "90210"),  # postal codes: one leading zero is enough
        ("-007", "12"),
    ],
)
def test_leading_zeros_keep_the_column_as_exact_text(values) -> None:
    series, plan = typed(*values)
    assert series.tolist() == list(values)
    assert plan.automatic is plan.chosen is ImportType.TEXT
    assert "leading zeros" in plan.note
    assert plan.options == (ImportType.TEXT, ImportType.NUMBER)
    assert plan.loss is None  # keeping text changes nothing


def test_long_numeric_identifiers_stay_text() -> None:
    values = ("9007199254740993", "4111111111111111", "12345678901234567890")
    series, plan = typed(*values)
    assert series.tolist() == list(values)
    assert plan.automatic is ImportType.TEXT
    assert "more than 15 digits" in plan.note


def test_fifteen_significant_digits_are_still_numbers() -> None:
    series, plan = typed("123456789012345", "0.123456789012345", "1")
    assert plan.automatic is ImportType.NUMBER
    assert series.dtype == "float64"
    assert series.iloc[0] == 123456789012345.0


def test_alphanumeric_identifiers_stay_text_without_options() -> None:
    series, plan = typed("ORD-001", "ORD-002", "A7")
    assert series.tolist() == ["ORD-001", "ORD-002", "A7"]
    assert plan.automatic is ImportType.TEXT
    assert plan.options == ()  # no conversion is offered


def test_numbers_with_surrounding_spaces_stay_text() -> None:
    series, plan = typed(" 4", "5 ", "6")
    assert series.tolist() == [" 4", "5 ", "6"]
    assert "spaces around the number" in plan.note


# --- Genuine numbers -----------------------------------------------------------------


def test_whole_numbers_without_gaps_are_integers() -> None:
    series, plan = typed("1", "-20", "+3", "0")
    assert series.dtype == "int64"
    assert series.tolist() == [1, -20, 3, 0]
    assert (plan.automatic, plan.options) == (
        ImportType.NUMBER,
        (ImportType.TEXT, ImportType.NUMBER),
    )


def test_numbers_with_gaps_or_decimals_are_floats() -> None:
    assert typed("1", None, "3")[0].dtype == "float64"
    series, _ = typed("1.50", "2", "1e3", ".5", "0.25")
    assert series.dtype == "float64"
    assert series.tolist() == [1.5, 2.0, 1000.0, 0.5, 0.25]


def test_mixed_numbers_and_text_stay_text_and_cannot_be_converted() -> None:
    series, plan = typed("1", "2", "N/A", "five")
    assert series.tolist() == ["1", "2", "N/A", "five"]
    assert plan.options == ()
    with pytest.raises(ImportOptionsError, match="some values are not numbers"):
        typed("1", "2", "five", choice=ImportType.NUMBER)


def test_booleans_follow_the_pandas_spellings() -> None:
    series, plan = typed("True", "false", "TRUE")
    assert series.dtype == bool
    assert plan.options == (ImportType.BOOLEAN, ImportType.TEXT)
    with_gap, _ = typed("True", None)
    assert with_gap.tolist()[0] is True
    assert pd.isna(with_gap.iloc[1])
    assert typed("yes", "no")[1].automatic is ImportType.TEXT


def test_dates_are_never_converted_at_import() -> None:
    series, plan = typed("03/04/2025", "2025-01-05")
    assert series.tolist() == ["03/04/2025", "2025-01-05"]
    assert plan.automatic is ImportType.TEXT
    assert plan.options == ()


# --- Missing values ------------------------------------------------------------------


def test_only_empty_cells_are_missing() -> None:
    series, _ = typed("N/A", None, "null", "  ", "")
    assert series.tolist()[0] == "N/A"
    assert pd.isna(series.iloc[1])
    assert series.tolist()[2:4] == ["null", "  "]  # blank text is a value, not missing


def test_empty_columns_stay_empty() -> None:
    series, plan = typed(None, None)
    assert plan.automatic is ImportType.EMPTY
    assert series.isna().all()


def test_missing_markers_are_counted_for_the_notice() -> None:
    frame = pd.DataFrame({"a": ["N/A", "x", None], "b": [" null ", "NA", "ok"], "c": [1, 2, 3]})
    assert missing_marker_cells(frame) == (3, "N/A")


# --- User choices --------------------------------------------------------------------


def test_numbers_can_be_kept_as_text_without_loss() -> None:
    series, plan = typed("1", "2.5", choice=ImportType.TEXT)
    assert series.tolist() == ["1", "2.5"]
    assert plan.overridden
    assert plan.loss is None


def test_converting_leading_zero_codes_states_the_loss_with_examples() -> None:
    series, plan = typed("007", "45", "0012", choice=ImportType.NUMBER)
    assert series.tolist() == [7, 45, 12]
    assert plan.chosen is ImportType.NUMBER and plan.overridden
    assert "2 values lose their leading zeros" in plan.loss
    assert plan.loss_examples == (("007", "7"), ("0012", "12"))


def test_converting_long_numbers_with_gaps_reports_the_changed_values() -> None:
    series, plan = typed("9007199254740993", None, "1", choice=ImportType.NUMBER)
    assert series.iloc[0] == 9007199254740992.0  # float64 cannot hold the original
    assert "1 value changes because it has more than 15 digits" in plan.loss
    assert plan.loss_examples == (("9007199254740993", "9007199254740992"),)


def test_converting_long_whole_numbers_without_gaps_is_exact_but_still_warned() -> None:
    series, plan = typed("9007199254740993", "1", choice=ImportType.NUMBER)
    assert series.dtype == "int64"
    assert series.iloc[0] == 9007199254740993
    assert "it is stored exactly for now, but calculations may round it" in plan.loss


def test_converting_spaced_numbers_reports_the_spaces() -> None:
    _, plan = typed(" 4", "5", choice=ImportType.NUMBER)
    assert "1 value loses the spaces around it" in plan.loss


def test_unknown_columns_and_unoffered_types_are_rejected() -> None:
    frame = pd.DataFrame({"a": ["1", "2"]}, dtype=object)
    with pytest.raises(ImportOptionsError, match='no column named "zz"'):
        apply_column_types(frame, {"zz": ImportType.TEXT})
    with pytest.raises(ImportOptionsError, match="cannot be imported as Boolean"):
        apply_column_types(frame, {"a": ImportType.BOOLEAN})


def test_choosing_the_automatic_type_is_not_an_override() -> None:
    _, plan = typed("1", "2", choice=ImportType.NUMBER)
    assert not plan.overridden


# --- Through the reader --------------------------------------------------------------


CODES_CSV = (
    "customer_code,zip,account,amount,status,note\n"
    "007,02134,9007199254740993,10.5,N/A,\n"
    "001234,10001,4111111111111111,20,ok,  \n"
    "00045,90210,12345678901234567890,,late,x\n"
)


def test_csv_codes_survive_import_exactly() -> None:
    parsed = read_csv(CODES_CSV)
    data = parsed.data
    assert data["customer_code"].tolist() == ["007", "001234", "00045"]
    assert data["zip"].tolist() == ["02134", "10001", "90210"]
    assert data["account"].tolist() == [
        "9007199254740993",
        "4111111111111111",
        "12345678901234567890",
    ]
    assert data["amount"].dtype == "float64"
    assert data["status"].tolist() == ["N/A", "ok", "late"]
    assert pd.isna(data["note"].iloc[0])
    assert data["note"].iloc[1] == "  "
    kinds = {column.name: column.kind for column in parsed.columns}
    assert kinds["customer_code"] is ColumnKind.TEXT
    assert kinds["amount"] is ColumnKind.DECIMAL
    assert any('text often used for missing values, for example "N/A"' in n for n in parsed.notices)
    assert parsed.options.column_types == ()


def test_column_type_choices_are_applied_and_recorded() -> None:
    parsed = read_csv(CODES_CSV, zip=ImportType.NUMBER, amount=ImportType.TEXT)
    assert parsed.data["zip"].tolist() == [2134, 10001, 90210]
    assert parsed.data["amount"].tolist()[:2] == ["10.5", "20"]
    assert parsed.options.column_types == (
        ("amount", ImportType.TEXT),
        ("zip", ImportType.NUMBER),
    )
    plans = {plan.name: plan for plan in parsed.column_types}
    assert plans["zip"].loss is not None
    assert plans["amount"].loss is None


def test_xlsx_cells_keep_workbook_types_and_reject_choices(make_xlsx) -> None:
    content = make_xlsx(
        {"Data": [["code", "marker", "amount"], ["007", "N/A", 1.5], ["0045", "null", 2]]}
    )
    source = SourceFile("data.xlsx", content)
    parsed = read_dataset(source, ImportOptions(sheet_name="Data"))
    assert parsed.data["code"].tolist() == ["007", "0045"]
    assert parsed.data["marker"].tolist() == ["N/A", "null"]  # no longer read as missing
    assert parsed.data["amount"].dtype == "float64"
    assert parsed.column_types == ()
    with pytest.raises(ImportOptionsError, match="only for CSV files"):
        read_dataset(
            source,
            ImportOptions(sheet_name="Data", column_types=(("code", ImportType.NUMBER),)),
        )


def test_profiling_recognizes_preserved_codes_as_identifiers() -> None:
    profile = profile_dataset(read_csv(CODES_CSV).data)
    labels = {column.name: column.semantic.label for column in profile.columns}
    assert labels["customer_code"] == "Text"  # only 3 values: too few to infer
    many = "code\n" + "\n".join(f"{n:05d}" for n in range(1, 30)) + "\n"
    (column,) = profile_dataset(read_csv(many).data).columns
    assert column.semantic.label == "Likely Identifier"
    assert column.identifier.distinct == 29
    long = "account\n" + "\n".join(f"90071992547409{n:02d}" for n in range(10)) + "\n"
    (column,) = profile_dataset(read_csv(long).data).columns
    assert column.semantic.label == "Likely Identifier"
    assert column.recommendation is None  # never recommended for numeric conversion
