"""Analysis contracts: references, provenance, frozen configurations, and validation."""

import dataclasses
from datetime import UTC, datetime
from decimal import Decimal
from types import MappingProxyType

import numpy as np
import pandas as pd
import pytest

from core.common.analysis_types import (
    DEFAULT_ANALYSIS_MAX_BYTES,
    AnalysisLimits,
    AnalysisResult,
    ArtifactDependency,
    ArtifactKind,
    CalculatedColumn,
    DatasetDependency,
    EnrichedDependency,
    EnrichedWorkspace,
    Provenance,
    ResultDependency,
    SavedArtifact,
    SourceKind,
    SourceRef,
    TransformationStep,
    WorkArea,
    frozen_config,
)
from core.common.data_types import DatasetSource
from core.common.quality_types import SourceIdentity

NOW = datetime(2026, 11, 24, tzinfo=UTC)
CLEANED_V1 = DatasetDependency(SourceIdentity("d", DatasetSource.CLEANED, 1))
DURABLE = Provenance(SourceRef.cleaned(), (CLEANED_V1,))
FRAME = pd.DataFrame({"a": [1, 2]})


def test_the_five_work_areas_in_order() -> None:
    assert [area.label for area in WorkArea] == [
        "Filters & Sorting",
        "Group By & Aggregations",
        "Calculated Columns",
        "Trend Analysis",
        "Visualizations",
    ]
    assert all(area.description for area in WorkArea)
    assert "standard deviation" in WorkArea.GROUP_BY.description  # all nine kept in view
    assert "donut" in WorkArea.VISUALIZATIONS.description  # and all six chart types


def test_source_refs() -> None:
    assert SourceRef.cleaned().dataset_source is DatasetSource.CLEANED
    assert SourceRef.original().dataset_source is DatasetSource.ORIGINAL
    assert SourceRef.saved_table("t1").dataset_source is None
    assert SourceRef.saved_table("t1") == SourceRef(SourceKind.SAVED_TABLE, "t1")
    for invalid in (
        lambda: SourceRef(SourceKind.SAVED_TABLE),
        lambda: SourceRef(SourceKind.RESULT, ""),
        lambda: SourceRef(SourceKind.CLEANED, "x"),
    ):
        with pytest.raises(ValueError):
            invalid()


def test_provenance_validation_and_durability() -> None:
    with pytest.raises(ValueError):
        Provenance(SourceRef.cleaned(), ())
    with pytest.raises(TypeError):
        Provenance(SourceRef.cleaned(), ("not a dependency",))
    assert DURABLE.is_durable
    assert Provenance(SourceRef.saved_table("t"), (ArtifactDependency("t", "T"),)).is_durable
    assert Provenance(SourceRef.enriched(), (EnrichedDependency("e", 2),)).is_durable
    temporary = Provenance(SourceRef.result("r"), (ResultDependency("r", WorkArea.FILTERS),))
    assert not temporary.is_durable


def test_configurations_are_deeply_frozen() -> None:
    nested = {"conditions": [{"column": "a", "values": ["x", "y"]}], "tags": {"b", "a"}}
    frozen = frozen_config(nested)
    nested["conditions"][0]["column"] = "changed"  # the original stays the caller's
    assert frozen["conditions"][0]["column"] == "a"
    assert isinstance(frozen, MappingProxyType)
    assert isinstance(frozen["conditions"], tuple)
    assert frozen["conditions"][0]["values"] == ("x", "y")
    assert frozen["tags"] == frozenset({"a", "b"})
    with pytest.raises(TypeError):
        frozen["new"] = 1  # read-only
    with pytest.raises(TypeError):
        frozen["conditions"][0]["column"] = "x"
    kept = frozen_config({"d": Decimal("1.5"), "when": NOW, "area": WorkArea.FILTERS, "n": None})
    assert kept["d"] == Decimal("1.5") and kept["area"] is WorkArea.FILTERS
    for mutable in ({"data": FRAME}, {"array": np.array([1])}, {"obj": object()}):
        with pytest.raises(TypeError):
            frozen_config(mutable)


def test_steps_freeze_their_configuration() -> None:
    config = {"columns": ["a"]}
    step = TransformationStep(WorkArea.FILTERS, config)
    config["columns"].append("b")
    assert step.config["columns"] == ("a",)


def result(**changes) -> AnalysisResult:
    values = dict(
        result_id="r1",
        area=WorkArea.FILTERS,
        label="Filtered rows",
        provenance=DURABLE,
        lineage=DURABLE,
        config={"logic": "and"},
        data=FRAME,
        created_at=NOW,
    )
    return AnalysisResult(**{**values, **changes})


def test_results_and_artifacts_are_validated() -> None:
    assert result().config["logic"] == "and"
    temporary = Provenance(SourceRef.result("r"), (ResultDependency("r", WorkArea.FILTERS),))
    with pytest.raises(ValueError):
        result(lineage=temporary)  # a lineage is durable
    with pytest.raises(ValueError):
        result(created_at=datetime(2026, 1, 1))  # naive time
    with pytest.raises(TypeError):
        result(data=[1, 2])
    artifact = SavedArtifact(
        "t1", "Paid", ArtifactKind.TABLE, WorkArea.FILTERS, DURABLE, {}, FRAME, NOW
    )
    assert artifact.kind is ArtifactKind.TABLE
    for invalid in (
        dict(name="  "),
        dict(provenance=temporary),
    ):
        with pytest.raises(ValueError):
            dataclasses.replace(artifact, **invalid)


def test_the_enriched_workspace_is_validated() -> None:
    column = CalculatedColumn("total", "numeric", {"expr": ("a", "*", 2)}, ("a",))
    enriched = EnrichedWorkspace("e1", 1, SourceRef.cleaned(), DURABLE, (column,), FRAME, NOW)
    assert enriched.columns[0].definition["expr"] == ("a", "*", 2)
    for invalid in (
        dict(revision=0),
        dict(base=SourceRef.enriched()),  # it can never be built on itself
        dict(base=SourceRef.result("r")),
    ):
        with pytest.raises(ValueError):
            dataclasses.replace(enriched, **invalid)


def test_the_analysis_budget() -> None:
    assert AnalysisLimits().max_retained_bytes == DEFAULT_ANALYSIS_MAX_BYTES == 128 * 1024 * 1024
    for invalid in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            AnalysisLimits(invalid)


# --- Configuration policy: text keys and finite numbers (regression) -----------------


@pytest.mark.parametrize(
    "config",
    [
        {1: "a"},
        {"outer": {2: "b"}},  # nested mappings too
        {"items": [{"ok": 1}, {3.5: "c"}]},  # mappings inside lists
        {None: "d"},
    ],
)
def test_non_text_keys_are_refused_not_converted(config) -> None:
    with pytest.raises(TypeError, match="keys must be text"):
        frozen_config(config)


def test_keys_can_no_longer_collide() -> None:
    with pytest.raises(TypeError):
        frozen_config({1: "int key", "1": "str key"})  # was silently merged before


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
        pd.NaT,
        [1.0, float("nan")],
        {"inner": float("nan")},
    ],
)
def test_non_finite_values_are_refused(value) -> None:
    with pytest.raises(ValueError):
        frozen_config({"value": value})


def test_missing_values_are_expressed_without_nan() -> None:
    config = frozen_config({"operator": "is missing", "value": None, "threshold": 1.5})
    assert config == frozen_config({"operator": "is missing", "value": None, "threshold": 1.5})
    assert frozen_config({"x": 0.0}) == frozen_config({"x": -0.0})  # finite values compare
