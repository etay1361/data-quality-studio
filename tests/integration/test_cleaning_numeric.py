"""Rounding and scaling through the cleaning state (real imports, no UI)."""

import numpy as np
import pandas as pd
import pytest

from core.cleaning.numeric import RoundValues, ScaleValues
from core.common.data_types import DatasetSource, ImportOptions
from core.common.exceptions import CleaningOperationError, StalePreviewError
from core.common.quality_types import Freshness, QualityConfig
from core.ingestion.file_reader import SourceFile, read_dataset
from core.profiling import profiler
from state import cleaning_manager as cm
from state import dataset_manager, quality_manager, session_manager

CSV = "order_id,price,qty,weight_g\nO1,2.675,3,1500\nO2,10.5,4,250\nO3,,7,1250\nO4,-2.5,10,\n"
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


def test_imported_types_as_used_below(store) -> None:
    data = cleaned(store)
    assert data["price"].dtype == np.float64 and data["qty"].dtype == np.int64
    assert data["weight_g"].dtype == np.float64  # whole numbers with a gap: decimals


def test_rounding_previews_its_precision_loss_and_records_it(store) -> None:
    original = dataset_manager.get_original(store).copy(deep=True)
    preview = cm.create_preview(store, RoundValues("price", 1))
    params = preview.resolved_params
    assert preview.changes_data and params["changed"] == {"price": 1}  # 10.5 and -2.5 stay
    assert "Rounding changes 1 value" in params["warnings"][0]
    assert params["examples"]["price"] == ((2.675, 2.7),)
    assert cleaned(store)["price"].iloc[0] == 2.675  # the preview changes nothing
    assert cm.apply_preview(store, preview).version == 2
    after = cleaned(store)["price"].tolist()
    assert after[0] == 2.7 and after[1] == 10.5 and np.isnan(after[2]) and after[3] == -2.5
    step = cm.get_history(store)[-1]
    assert step.description == 'Round "price" to 1 decimal place'
    assert step.resolved_params["warnings"] == preview.resolved_params["warnings"]
    pd.testing.assert_frame_equal(dataset_manager.get_original(store), original)


def test_scaling_with_an_approximation_warning(store) -> None:
    preview = cm.create_preview(store, ScaleValues("weight_g", "divide", 1000))
    assert preview.resolved_params["warnings"] == ()  # grams to kilograms is exact
    apply(store, ScaleValues("weight_g", "divide", 1000))
    assert cleaned(store)["weight_g"].tolist()[:3] == [1.5, 0.25, 1.25]
    thirds = cm.create_preview(store, ScaleValues("price", "divide", 3))
    assert thirds.resolved_params["approximated"] == {"price": 2}  # 10.5 / 3 = 3.5 is exact
    assert "cannot be stored exactly" in thirds.resolved_params["warnings"][0]
    assert cm.apply_preview(store, thirds).data_changed
    assert cm.get_history(store)[-1].resolved_params["approximated"] == {"price": 2}


def test_refused_numeric_actions_change_nothing(store) -> None:
    preview = cm.create_preview(store, RoundValues("price", 0))
    before = active(store)
    with pytest.raises(CleaningOperationError, match="not a whole number"):
        cm.create_preview(store, ScaleValues("qty", "divide", 2))  # 3 / 2 in an integer column
    with pytest.raises(CleaningOperationError, match="not numbers"):
        cm.create_preview(store, RoundValues("order_id", 0))
    assert active(store) is before
    assert cm.get_preview(store).preview_id == preview.preview_id
    assert cleaned(store)["qty"].tolist() == [3, 4, 7, 10]


def test_integer_columns_scale_exactly(store) -> None:
    before = active(store)
    with pytest.raises(CleaningOperationError, match=r"3 \(row 1\) would become 7\.5"):
        cm.create_preview(store, ScaleValues("qty", "multiply", 2.5))  # never truncated
    assert active(store) is before
    apply(store, ScaleValues("qty", "multiply", 2))
    assert cleaned(store)["qty"].tolist() == [6, 8, 14, 20]
    assert cleaned(store)["qty"].dtype == np.int64


def test_stale_previews_restore_reset_and_freshness(store) -> None:
    run = quality_manager.run_checks(store, CLEANED, QualityConfig())
    original_run = quality_manager.run_checks(store, ORIGINAL, QualityConfig())
    stale = cm.create_preview(store, ScaleValues("price", "multiply", 100))
    apply(store, RoundValues("price", 0))
    with pytest.raises(StalePreviewError):
        cm.apply_preview(store, stale)
    rounded = cm.get_history(store)[-1].step_id
    apply(store, ScaleValues("price", "multiply", 100))
    assert cleaned(store)["price"].tolist()[0] == 300.0
    assert quality_manager.freshness(store, run) is Freshness.OUTDATED
    assert quality_manager.freshness(store, original_run) is Freshness.CURRENT
    profile = profiler.profile_dataset(dataset_manager.get_source(store, CLEANED).data)
    assert profile is not None
    quality_manager.run_checks(store, CLEANED, QualityConfig())
    cm.restore_step(store, rounded)
    assert cleaned(store)["price"].tolist()[0] == 3.0
    cm.reset_to_original(store)
    pd.testing.assert_frame_equal(cleaned(store), dataset_manager.get_original(store))
    assert dataset_manager.get_original(store)["price"].iloc[0] == 2.675
