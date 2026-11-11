"""Synthetic sample dataset: reproducibility and documented quality issues.

The counts asserted here are the ones documented in sample_data/README.md.
"""

import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pandas as pd
import pytest

from core.common.data_types import ColumnKind, ImportOptions
from core.ingestion.file_reader import ParsedDataset, SourceFile, read_dataset


@pytest.fixture(scope="module")
def generator(project_root: Path) -> ModuleType:
    """Load the generator script without making scripts/ an importable package."""
    path = project_root / "scripts" / "generate_sample_data.py"
    spec = importlib.util.spec_from_file_location("generate_sample_data", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sample_path(project_root: Path) -> Path:
    return project_root / "sample_data" / "ecommerce_sample.csv"


@pytest.fixture(scope="module")
def sample(sample_path: Path) -> ParsedDataset:
    """The committed sample, read exactly as the Import page reads it."""
    return read_dataset(SourceFile(sample_path.name, sample_path.read_bytes()), ImportOptions())


def normalized(text: str) -> str:
    return text.replace("\r\n", "\n")  # Git may check out text files with CRLF on Windows


def test_committed_sample_matches_the_generator(generator: ModuleType, sample_path: Path) -> None:
    expected = generator.to_csv_text(generator.build_rows())
    assert normalized(sample_path.read_text(encoding="utf-8")) == expected


def test_generation_is_deterministic_and_seed_dependent(generator: ModuleType) -> None:
    assert generator.build_rows(7) == generator.build_rows(7)
    assert generator.build_rows(7) != generator.build_rows(8)


def test_generator_cli_writes_the_file(generator: ModuleType, tmp_path: Path, capsys) -> None:
    output = tmp_path / "out" / "sample.csv"
    generator.main(["--output", str(output)])
    assert output.read_text(encoding="utf-8") == generator.to_csv_text(generator.build_rows())
    assert "1,000 rows" in capsys.readouterr().out


def test_shape_and_columns(sample: ParsedDataset, generator: ModuleType) -> None:
    assert (sample.row_count, sample.column_count) == (1000, 15)
    assert 12 <= sample.column_count <= 15  # PRODUCT_SPEC.md, section 4
    assert tuple(sample.data.columns) == generator.COLUMNS
    assert sample.notices == ()


def test_exact_duplicate_rows(sample: ParsedDataset) -> None:
    data = sample.data
    assert int(data.duplicated().sum()) == 15
    assert data.drop_duplicates()["order_id"].is_unique
    assert data["order_id"].nunique() == 985


def test_missing_values(sample: ParsedDataset) -> None:
    missing = sample.data.isna().sum()
    assert missing.to_dict() == {
        "order_id": 0,
        "order_date": 12,
        "customer_id": 0,
        "customer_segment": 25,
        "country": 0,
        "city": 30,
        "product_category": 0,
        "product_name": 0,
        "unit_price": 0,
        "quantity": 0,
        "discount_pct": 40,
        "order_total": 0,
        "payment_method": 0,
        "order_status": 0,
        "gift_message": 1000,
    }


def test_completely_empty_column(sample: ParsedDataset) -> None:
    kinds = {column.name: column.kind for column in sample.columns}
    assert kinds["gift_message"] is ColumnKind.EMPTY


def test_mixed_types_in_quantity(sample: ParsedDataset) -> None:
    quantity = sample.data["quantity"]
    as_numbers = pd.to_numeric(quantity, errors="coerce")
    words = quantity[as_numbers.isna()]
    assert len(words) == 8
    assert set(words) <= {"one", "two", "three", "four", "five"}
    assert as_numbers.dropna().between(1, 5).all()


def test_mixed_date_formats(sample: ParsedDataset) -> None:
    dates = sample.data["order_date"].dropna()
    iso = dates.str.fullmatch(r"\d{4}-\d{2}-\d{2}")
    us = dates.str.fullmatch(r"\d{2}/\d{2}/\d{4}")
    assert int(us.sum()) == 20
    assert bool((iso | us).all())
    assert pd.to_datetime(dates[iso], format="%Y-%m-%d").dt.year.eq(2025).all()


@pytest.mark.parametrize(
    ("column", "canonical", "expected"),
    [
        ("customer_segment", {"Consumer", "Corporate", "Home Office"}, 30),
        (
            "product_category",
            {"Electronics", "Home & Kitchen", "Clothing", "Books", "Sports & Outdoors", "Beauty"},
            25,
        ),
        ("payment_method", {"Credit Card", "PayPal", "Debit Card", "Gift Card"}, 15),
    ],
)
def test_inconsistent_text_formatting(
    sample: ParsedDataset, column: str, canonical: set[str], expected: int
) -> None:
    values = sample.data[column].dropna()
    inconsistent = values[~values.isin(canonical)]
    assert len(inconsistent) == expected
    # Every inconsistent value differs only in case or surrounding whitespace.
    lookup = {value.casefold(): value for value in canonical}
    assert inconsistent.map(lambda value: value.strip().casefold() in lookup).all()


def test_unit_price_outliers(sample: ParsedDataset) -> None:
    price = sample.data["unit_price"]
    q1, q3 = price.quantile([0.25, 0.75])
    upper_fence = q3 + 1.5 * (q3 - q1)
    assert int((price > 1000).sum()) == 6
    assert (price[price > 1000] > upper_fence).all()
    assert (price[price <= 1000] < 250).all()


def test_order_totals_follow_price_quantity_and_discount(sample: ParsedDataset) -> None:
    data = sample.data
    quantity = pd.to_numeric(data["quantity"], errors="coerce")
    rows = quantity.notna() & data["discount_pct"].notna()
    expected = data["unit_price"] * quantity * (1 - data["discount_pct"] / 100)
    assert (expected[rows] - data.loc[rows, "order_total"]).abs().max() < 0.011


def test_relationships_are_consistent_per_customer(sample: ParsedDataset) -> None:
    data = sample.data
    assert data.groupby("customer_id")["country"].nunique().eq(1).all()
    complete = data.dropna(subset=["city"])
    assert complete.groupby("customer_id")["city"].nunique().eq(1).all()


def test_values_are_synthetic_codes_without_personal_data(sample: ParsedDataset) -> None:
    data = sample.data
    assert data["customer_id"].str.fullmatch(r"CUST-\d{4}").all()
    assert data["order_id"].str.fullmatch(r"ORD-\d{6}").all()
    text = sample.data.astype(str).to_csv(index=False)
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", text)  # no email addresses


def test_readme_documents_the_counts(project_root: Path) -> None:
    readme = (project_root / "sample_data" / "README.md").read_text(encoding="utf-8")
    for fragment in (
        "**1,000 rows**",
        "**15 columns**",
        "| Exact duplicate rows | all columns | 15 |",
        "| Completely empty column | `gift_message` | 1,000 |",
        "| Mixed data types | `quantity` | 8 |",
        "| Numeric outliers | `unit_price`, `order_total` | 6 |",
    ):
        assert fragment in readme
