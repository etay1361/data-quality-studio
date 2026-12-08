"""Text cleaning and type conversion through the cleaning state (real imports, no UI)."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.conversion import ConvertType
from core.cleaning.replace import ReplaceValues
from core.cleaning.text import ChangeCase, TrimWhitespace
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import CleaningOperationError, StalePreviewError
from core.common.quality_types import Freshness, QualityConfig
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling import profiler
from state import cleaning_manager as cm
from state import dataset_manager, quality_manager, session_manager

CSV = (
    "order_id,city,amount,ordered,paid,qty\n"
    "O1, Paris ,10.5,03/04/2026,true,1\n"
    "O2,paris,N/A,13/04/2026,false,2\n"
    "O3,ROME,7,21/04/2026,,3\n"
    "O4,  Rome  ,N/A,02/05/2026,true,4\n"
    "O5,Rome,12.25,,false,5\n"
)
CLEANED, ORIGINAL = DatasetSource.CLEANED, DatasetSource.ORIGINAL


@pytest.fixture
def store() -> dict:
    session: dict = {}
    session_manager.initialize_session(session)
    parsed = read_dataset(SourceFile("orders.csv", CSV.encode()), ImportOptions())
    dataset_manager.import_dataset(session, parsed)
    return session


def apply(store: dict, operation) -> cm.CleaningOutcome:
    return cm.apply_preview(store, cm.create_preview(store, operation))


def cleaned(store: dict) -> pd.DataFrame:
    return dataset_manager.get_cleaned(store)


def active(store: dict):
    return store[session_manager.ACTIVE_DATASET_KEY]


def clean_all(store: dict) -> None:
    apply(store, TrimWhitespace("city"))
    apply(store, ChangeCase("city", "lower"))
    apply(store, ReplaceValues("amount", "N/A", None))
    apply(store, ConvertType("amount", "decimal"))
    apply(store, ConvertType("ordered", "datetime", date_format="DD/MM/YYYY"))
    apply(store, ConvertType("paid", "boolean"))


def test_imported_types_as_used_below(store) -> None:
    data = cleaned(store)
    assert str(data["amount"].dtype) == "str"  # "N/A" keeps the column text
    assert str(data["ordered"].dtype) == "str"  # dates are never converted on import
    assert data["paid"].dtype == object and data["qty"].dtype == np.int64


def test_a_full_cleaning_workflow(store) -> None:
    original = dataset_manager.get_original(store).copy(deep=True)
    clean_all(store)
    data = cleaned(store)
    assert data["city"].tolist() == ["paris", "paris", "rome", "rome", "rome"]
    assert data["amount"].dtype == np.float64
    assert data["amount"].tolist()[0] == 10.5 and data["amount"].isna().sum() == 2
    assert data["ordered"].dtype == "datetime64[us]"
    assert data["ordered"].iloc[0] == pd.Timestamp("2026-04-03")  # day first, as chosen
    assert pd.isna(data["ordered"].iloc[4])
    assert data["paid"].dtype == "boolean" and data["paid"].tolist()[2] is pd.NA
    assert data["qty"].tolist() == [1, 2, 3, 4, 5]  # untouched
    assert dataset_manager.get_versions(store).cleaned == 7
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), original)

    steps = cm.get_history(store)
    assert [step.operation_type for step in steps[1:]] == [
        "trim_whitespace",
        "change_case",
        "replace_values",
        "convert_type",
        "convert_type",
        "convert_type",
    ]
    conversion = steps[5]
    assert conversion.description == 'Convert "ordered" to Date/time (format DD/MM/YYYY)'
    assert conversion.resolved_params["date_formats"]["ordered"] == "DD/MM/YYYY"
    assert conversion.resolved_params["dtypes"]["ordered"] == ("str", "datetime64[us]")
    assert steps[3].summary.cells_set_missing == 2  # "N/A" made missing, explicitly


def test_profiling_and_quality_run_on_converted_columns(store) -> None:
    before = quality_manager.run_checks(store, CLEANED, QualityConfig())
    original_run = quality_manager.run_checks(store, ORIGINAL, QualityConfig())
    clean_all(store)
    assert quality_manager.freshness(store, before) is Freshness.OUTDATED
    assert quality_manager.freshness(store, original_run) is Freshness.CURRENT
    after = quality_manager.run_checks(store, CLEANED, QualityConfig())
    assert after.identity.version == 7
    profile = profiler.profile_dataset(dataset_manager.get_source(store, CLEANED).data)
    assert profile is not None
    kinds = {(f.finding.columns[:1], str(f.finding.kind)) for f in after.findings}
    assert (("city",), "inconsistent_text") not in kinds  # case and spaces are consistent now


def test_refused_conversions_change_nothing(store) -> None:
    preview = cm.create_preview(store, TrimWhitespace("city"))
    before = active(store)
    with pytest.raises(CleaningOperationError, match='"N/A" \\(row 2\\)'):
        cm.create_preview(store, ConvertType("amount", "decimal"))  # "N/A" is not a number
    with pytest.raises(CleaningOperationError, match="not a date in the chosen format"):
        cm.create_preview(store, ConvertType("ordered", "datetime", date_format="MM/DD/YYYY"))
    assert active(store) is before
    assert cm.get_preview(store).preview_id == preview.preview_id  # the earlier preview stays


def test_detected_dates_ambiguity_and_no_ops(store) -> None:
    # 13/04 and 21/04 can only be day first, but 03/04 could be either: never guessed.
    with pytest.raises(CleaningOperationError, match="day/month order must be chosen"):
        cm.create_preview(store, ConvertType("ordered", "datetime"))
    outcome = apply(store, ConvertType("ordered", "datetime", day_order="day_first"))
    params = cm.get_history(store)[-1].resolved_params
    assert params["date_formats"]["ordered"] == "DD/MM/YYYY; slash dates read day first"
    assert params["day_order"] == "day_first"
    before = active(store)
    for operation in (
        ConvertType("ordered", "datetime"),  # already a date-time
        ConvertType("qty", "integer"),  # already integers
        TrimWhitespace("order_id"),  # nothing to trim
        ReplaceValues("city", "Berlin", "berlin"),  # nothing matches
    ):
        result = cm.apply_preview(store, cm.create_preview(store, operation))
        assert not result.data_changed and result.version == outcome.version
    assert active(store) is before


def test_stale_previews_restore_and_reset(store) -> None:
    stale = cm.create_preview(store, ConvertType("paid", "boolean"))
    apply(store, TrimWhitespace("city"))
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, stale)
    trimmed = cm.get_history(store)[-1].step_id
    apply(store, ConvertType("paid", "boolean"))
    assert cleaned(store)["paid"].dtype == "boolean"
    cm.restore_step(store, trimmed)
    assert cleaned(store)["paid"].dtype == object  # the dtype is restored too
    cm.reset_to_original(store)
    pd.testing.assert_frame_equal(cleaned(store), dataset_manager.get_original(store))


def test_conversions_retain_only_their_own_columns() -> None:
    rows = "".join(
        f"O{n},city {n % 7},{n}.5,{'true' if n % 2 else 'false'},{n}\n" for n in range(2000)
    )
    store: dict = {}
    session_manager.initialize_session(store)
    csv = "order_id,city,amount,paid,qty\n" + rows
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("big.csv", csv.encode()), ImportOptions())
    )
    assert not apply(store, ConvertType("paid", "boolean")).data_changed  # bool already
    apply(store, ConvertType("qty", "decimal"))  # int64 -> float64: 2,000 x 8 bytes
    apply(store, ConvertType("qty", "integer"))  # replaces that column again
    usage = cm.get_usage(store)
    # Only the first step's own decimal column is retained, by that step alone; every
    # other column is shared (the uncertain part: conservatively counted labels).
    assert usage.retained_bytes - usage.uncertain_bytes == 2000 * 8
    assert usage.uncertain_bytes < 1_000


def test_returned_converted_data_cannot_change_the_history(store) -> None:
    apply(store, ConvertType("paid", "boolean"))
    returned = cleaned(store)
    returned["paid"].array[0] = False  # a direct write into the masked array
    assert bool(active(store).cleaned["paid"].iloc[0]) is True
    assert bool(cleaned(store)["paid"].iloc[0]) is True
