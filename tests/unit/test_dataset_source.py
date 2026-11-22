"""Selecting Original or Cleaned for read-only use (state/dataset_manager.get_source)."""

import dataclasses

import pandas as pd
import pytest

from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import NoActiveDatasetError
from core.ingestion.file_reader import ParsedDataset, SourceFile, read_dataset
from state import dataset_manager, session_manager

ORDERS = "order_id,amount,status\nA-1,10.5,paid\nA-2,20,open\nA-3,,paid\n"
CUSTOMERS = "customer_id,country\nC-1,Canada\nC-2,Germany\n"


def parse(text: str, name: str) -> ParsedDataset:
    return read_dataset(SourceFile(name, text.encode()), ImportOptions())


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    return session


@pytest.fixture
def orders() -> ParsedDataset:
    return parse(ORDERS, "orders.csv")


@pytest.fixture
def imported(store: dict, orders: ParsedDataset) -> dataset_manager.DatasetMetadata:
    return dataset_manager.import_dataset(store, orders)


def simulate_cleaning(store: dict, cleaned: pd.DataFrame, cleaned_version: int) -> None:
    """Stand in for a Phase 4 cleaning commit: new Cleaned content and version."""
    dataset = store[session_manager.ACTIVE_DATASET_KEY]
    store[session_manager.ACTIVE_DATASET_KEY] = dataclasses.replace(
        dataset,
        cleaned=cleaned,
        versions=dataset_manager.DatasetVersions(original=1, cleaned=cleaned_version),
    )


# --- DatasetSource -------------------------------------------------------------------


def test_dataset_sources_and_labels() -> None:
    assert [source.value for source in DatasetSource] == ["original", "cleaned"]
    assert DatasetSource.ORIGINAL.label == "Original"
    assert DatasetSource.CLEANED.label == "Cleaned"


def test_cleaned_is_the_default_source() -> None:
    assert dataset_manager.DEFAULT_SOURCE is DatasetSource.CLEANED


# --- Source selection, identity, and versions ----------------------------------------


@pytest.mark.parametrize("source", list(DatasetSource))
def test_get_source_returns_the_selected_dataset_with_identity_and_version(
    store: dict, orders: ParsedDataset, imported, source: DatasetSource
) -> None:
    selected = dataset_manager.get_source(store, source)
    assert selected.source is source
    assert selected.dataset_id == imported.dataset_id
    assert selected.version == 1
    assert selected.label == f"{source.label} · v1"
    pd.testing.assert_frame_equal(selected.data, orders.data)


def test_sources_report_their_own_content_and_version(store: dict, orders, imported) -> None:
    cleaned = orders.data.iloc[:2].assign(status="settled")
    simulate_cleaning(store, cleaned, cleaned_version=3)

    original = dataset_manager.get_source(store, DatasetSource.ORIGINAL)
    current = dataset_manager.get_source(store, DatasetSource.CLEANED)

    pd.testing.assert_frame_equal(original.data, orders.data)
    assert original.version == 1
    assert original.label == "Original · v1"
    pd.testing.assert_frame_equal(current.data, cleaned)
    assert current.version == 3
    assert current.label == "Cleaned · v3"
    assert original.dataset_id == current.dataset_id == imported.dataset_id


def test_versions_match_get_versions(store: dict, orders, imported) -> None:
    simulate_cleaning(store, orders.data, cleaned_version=2)
    versions = dataset_manager.get_versions(store)
    assert dataset_manager.get_source(store, DatasetSource.ORIGINAL).version == versions.original
    assert dataset_manager.get_source(store, DatasetSource.CLEANED).version == versions.cleaned


def test_source_values_are_accepted_as_plain_strings(store: dict, imported) -> None:
    assert dataset_manager.get_source(store, "original").source is DatasetSource.ORIGINAL
    assert dataset_manager.get_source(store, "cleaned").source is DatasetSource.CLEANED


@pytest.mark.parametrize("source", ["Cleaned", "enriched", "", None])
def test_unknown_sources_are_rejected(store: dict, imported, source: object) -> None:
    with pytest.raises(ValueError):
        dataset_manager.get_source(store, source)  # type: ignore[arg-type]


def test_identity_changes_when_the_dataset_is_replaced(store: dict, imported) -> None:
    before = dataset_manager.get_source(store, DatasetSource.CLEANED)
    replacement = dataset_manager.import_dataset(
        store, parse(CUSTOMERS, "customers.csv"), confirm_replace=True
    )
    after = dataset_manager.get_source(store, DatasetSource.CLEANED)

    assert after.dataset_id == replacement.dataset_id != before.dataset_id
    assert list(after.data.columns) == ["customer_id", "country"]
    # A selection made earlier keeps describing what it was read from.
    assert list(before.data.columns) == ["order_id", "amount", "status"]
    assert before.dataset_id == imported.dataset_id


def test_source_data_is_immutable(store: dict, imported) -> None:
    selected = dataset_manager.get_source(store, DatasetSource.CLEANED)
    with pytest.raises(dataclasses.FrozenInstanceError):
        selected.version = 99  # type: ignore[misc]


# --- Copy isolation ------------------------------------------------------------------


@pytest.mark.parametrize(
    "mutate",
    [
        lambda df: df.loc.__setitem__((0, "amount"), -1.0),
        lambda df: df.iloc.__setitem__((1, 0), "changed"),
        lambda df: df.__setitem__("status", "void"),
        lambda df: df.__setitem__("new_column", 1),
        lambda df: df.pop("status"),
        lambda df: setattr(df.columns, "name", "renamed axis"),
        lambda df: setattr(df.index, "name", "renamed index"),
    ],
    ids=["loc", "iloc", "assign-column", "add-column", "pop-column", "columns-name", "index-name"],
)
@pytest.mark.parametrize("source", list(DatasetSource))
def test_changing_selected_data_never_changes_managed_datasets(
    store: dict, orders: ParsedDataset, imported, source: DatasetSource, mutate
) -> None:
    expected = orders.data.copy(deep=True)

    mutate(dataset_manager.get_source(store, source).data)

    for other in DatasetSource:
        current = dataset_manager.get_source(store, other).data
        pd.testing.assert_frame_equal(current, expected)
        assert current.index.name is None
        assert current.columns.name is None
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), expected)
    pd.testing.assert_frame_equal(dataset_manager.get_cleaned(store), expected)


def test_each_call_returns_an_independent_copy(store: dict, imported) -> None:
    first = dataset_manager.get_source(store, DatasetSource.CLEANED)
    second = dataset_manager.get_source(store, DatasetSource.CLEANED)
    assert first.data is not second.data
    first.data.loc[0, "status"] = "edited"
    assert second.data.loc[0, "status"] == "paid"


def test_original_and_cleaned_selections_are_independent(store: dict, imported) -> None:
    original = dataset_manager.get_source(store, DatasetSource.ORIGINAL).data
    cleaned = dataset_manager.get_source(store, DatasetSource.CLEANED).data
    cleaned.loc[0, "amount"] = 0.0
    assert original.loc[0, "amount"] == 10.5


# --- Missing dataset -----------------------------------------------------------------


@pytest.mark.parametrize("source", list(DatasetSource))
@pytest.mark.parametrize(
    "session",
    [{}, {session_manager.ACTIVE_DATASET_KEY: None}, {session_manager.ACTIVE_DATASET_KEY: "x"}],
    ids=["empty-store", "initialized-without-dataset", "unexpected-value"],
)
def test_no_active_dataset_is_reported(session: dict, source: DatasetSource) -> None:
    with pytest.raises(NoActiveDatasetError, match="Import a dataset first"):
        dataset_manager.get_source(session, source)


def test_lookup_does_not_change_the_session(store: dict, imported) -> None:
    snapshot = dict(store)
    dataset_manager.get_source(store, DatasetSource.ORIGINAL)
    dataset_manager.get_source(store, DatasetSource.CLEANED)
    assert store == snapshot


# --- A page of rows (Dataset Explorer) -------------------------------------------------


IDENTIFIERS = "code,amount,note\n007,1.5,a\n0042,,b\n00,3.25,c\n"


def test_rows_are_an_isolated_copy_of_just_those_positions(store: dict) -> None:
    dataset_manager.import_dataset(store, parse(IDENTIFIERS, "codes.csv"))
    selected = dataset_manager.get_source(store, DatasetSource.ORIGINAL)
    stored = store[session_manager.ACTIVE_DATASET_KEY].original
    kept = stored.copy(deep=True)
    page = selected.rows(1, 3)
    assert page["code"].tolist() == ["0042", "00"]  # leading zeros kept
    assert page.index.tolist() == [1, 2]  # the stored row labels, unchanged
    assert list(page.dtypes) == list(stored.dtypes) and list(page.columns) == list(stored.columns)
    page.iloc[0, 0] = "changed"
    page["amount"] = 0.0
    pd.testing.assert_frame_equal(stored, kept)  # the dataset never changes
    assert selected.row_count == 3 and selected.column_count == 3
    assert "data" not in vars(selected)  # no full copy was made for a page


def test_rows_past_the_end_or_empty_ranges(store: dict, imported) -> None:
    selected = dataset_manager.get_source(store, DatasetSource.CLEANED)
    assert len(selected.rows(2, 50)) == 1
    assert selected.rows(10, 20).empty and list(selected.rows(0, 0).columns) == [
        "order_id",
        "amount",
        "status",
    ]
    with pytest.raises(ValueError):
        selected.rows(3, 1)
    with pytest.raises(ValueError):
        selected.rows(-1, 2)
