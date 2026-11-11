"""Active dataset lifecycle and Original-data protection (state/dataset_manager.py)."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from core.common.data_types import FileType, ImportOptions
from core.common.exceptions import NoActiveDatasetError, ReplacementNotConfirmedError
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
def customers() -> ParsedDataset:
    return parse(CUSTOMERS, "customers.csv")


# --- Import --------------------------------------------------------------------------


def test_import_initializes_original_cleaned_identity_and_versions(
    store: dict, orders: ParsedDataset
) -> None:
    before = datetime.now(UTC)
    metadata = dataset_manager.import_dataset(store, orders)

    assert session_manager.has_active_dataset(store)
    assert dataset_manager.get_metadata(store) == metadata
    assert len(metadata.dataset_id) == 32
    assert metadata.source_name == "orders.csv"
    assert metadata.file_type is FileType.CSV
    assert metadata.options == ImportOptions(header_row=1)
    assert metadata.encoding == "UTF-8"
    assert (metadata.row_count, metadata.column_count) == (3, 3)
    assert [column.name for column in metadata.columns] == ["order_id", "amount", "status"]
    assert metadata.is_sample is False
    assert before <= metadata.imported_at <= datetime.now(UTC)

    assert dataset_manager.get_versions(store) == dataset_manager.DatasetVersions(1, 1)
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), orders.data)
    pd.testing.assert_frame_equal(dataset_manager.get_cleaned(store), orders.data)


def test_sample_imports_are_marked(store: dict, orders: ParsedDataset) -> None:
    assert dataset_manager.import_dataset(store, orders, is_sample=True).is_sample


def test_each_import_gets_a_new_identity(
    store: dict, orders: ParsedDataset, customers: ParsedDataset
) -> None:
    first = dataset_manager.import_dataset(store, orders)
    second = dataset_manager.import_dataset(store, customers, confirm_replace=True)
    assert first.dataset_id != second.dataset_id


def test_accessors_need_an_active_dataset(store: dict) -> None:
    assert dataset_manager.get_metadata(store) is None
    for accessor in (
        dataset_manager.get_original,
        dataset_manager.get_cleaned,
        dataset_manager.get_versions,
    ):
        with pytest.raises(NoActiveDatasetError):
            accessor(store)


# --- Original protection -------------------------------------------------------------


def test_changing_the_parsed_table_after_import_does_not_change_managed_data(
    store: dict, orders: ParsedDataset
) -> None:
    dataset_manager.import_dataset(store, orders)
    orders.data.loc[0, "amount"] = -1
    orders.data["extra"] = 1
    assert dataset_manager.get_original(store).loc[0, "amount"] == 10.5
    assert "extra" not in dataset_manager.get_original(store).columns


@pytest.mark.parametrize(
    "mutate",
    [
        lambda df: df.loc.__setitem__((0, "amount"), -1),
        lambda df: df.iloc.__setitem__((1, 0), "changed"),
        lambda df: df.__setitem__("status", "void"),
        lambda df: df.__setitem__("new_column", 1),
        lambda df: df.loc.__setitem__((slice(None), "amount"), 0.0),
        lambda df: df.pop("status"),
        lambda df: df.insert(0, "inserted", 1),
        lambda df: df.update(pd.DataFrame({"amount": [99.0]})),
        lambda df: setattr(df.columns, "name", "renamed axis"),
        lambda df: setattr(df.index, "name", "renamed index"),
    ],
    ids=[
        "loc",
        "iloc",
        "assign-column",
        "add-column",
        "assign-all-rows",
        "pop-column",
        "insert-column",
        "update",
        "columns-name",
        "index-name",
    ],
)
@pytest.mark.parametrize("accessor", ["get_original", "get_cleaned"])
def test_mutating_returned_data_never_changes_original_or_cleaned(
    store: dict, orders: ParsedDataset, mutate, accessor: str
) -> None:
    dataset_manager.import_dataset(store, orders)
    expected = orders.data.copy(deep=True)

    mutate(getattr(dataset_manager, accessor)(store))

    for read in (dataset_manager.get_original, dataset_manager.get_cleaned):
        current = read(store)
        pd.testing.assert_frame_equal(current, expected)
        assert current.index.name is None
        assert current.columns.name is None


def test_original_and_cleaned_are_separate_datasets(store: dict, orders: ParsedDataset) -> None:
    dataset_manager.import_dataset(store, orders)
    dataset = store[session_manager.ACTIVE_DATASET_KEY]
    assert dataset.original is not dataset.cleaned
    dataset.cleaned.loc[0, "status"] = "refunded"  # what a later cleaning step might do
    assert dataset_manager.get_original(store).loc[0, "status"] == "paid"


# --- Replacement ---------------------------------------------------------------------


def test_replacing_without_confirmation_changes_nothing(
    store: dict, orders: ParsedDataset, customers: ParsedDataset
) -> None:
    first = dataset_manager.import_dataset(store, orders)
    store[session_manager.dataset_scoped_key("quality.rules")] = ["rule"]

    with pytest.raises(ReplacementNotConfirmedError):
        dataset_manager.import_dataset(store, customers)

    assert dataset_manager.get_metadata(store) == first
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), orders.data)
    assert store[session_manager.dataset_scoped_key("quality.rules")] == ["rule"]


def test_confirmed_replacement_installs_the_new_dataset_and_clears_dependent_work(
    store: dict, orders: ParsedDataset, customers: ParsedDataset
) -> None:
    dataset_manager.import_dataset(store, orders)
    store[session_manager.dataset_scoped_key("cleaning.history")] = ["step"]
    store[session_manager.dataset_scoped_key("analysis.saved_tables")] = {"t": 1}
    store["import.source"] = "upload"  # page-level UI state is not dataset work

    metadata = dataset_manager.import_dataset(store, customers, confirm_replace=True)

    assert dataset_manager.get_metadata(store) == metadata
    assert metadata.source_name == "customers.csv"
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), customers.data)
    pd.testing.assert_frame_equal(dataset_manager.get_cleaned(store), customers.data)
    assert dataset_manager.get_versions(store) == dataset_manager.DatasetVersions(1, 1)
    assert not any(key.startswith(session_manager.DATASET_SCOPED_PREFIX) for key in store)
    assert store["import.source"] == "upload"
    assert store[session_manager.SESSION_INITIALIZED_KEY] is True


def test_first_import_does_not_need_confirmation(store: dict, orders: ParsedDataset) -> None:
    dataset_manager.import_dataset(store, orders, confirm_replace=False)
    assert session_manager.has_active_dataset(store)


def test_failed_import_leaves_the_session_unchanged(
    store: dict, orders: ParsedDataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = dataset_manager.import_dataset(store, orders)
    store[session_manager.dataset_scoped_key("work")] = "kept"
    snapshot = dict(store)

    def fail(*args, **kwargs):
        raise RuntimeError("simulated failure while building the dataset")

    monkeypatch.setattr(dataset_manager, "DatasetMetadata", fail)
    with pytest.raises(RuntimeError):
        dataset_manager.import_dataset(
            store, parse(CUSTOMERS, "customers.csv"), confirm_replace=True
        )

    assert store == snapshot
    assert dataset_manager.get_metadata(store) == first


def test_session_initialization_does_not_reset_an_active_dataset(
    store: dict, orders: ParsedDataset
) -> None:
    metadata = dataset_manager.import_dataset(store, orders)
    session_manager.initialize_session(store)  # runs on every Streamlit rerun
    assert dataset_manager.get_metadata(store) == metadata
