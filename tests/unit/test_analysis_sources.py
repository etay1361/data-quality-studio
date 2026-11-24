"""Analysis provenance and derived freshness (core.analysis.sources)."""

from core.analysis.sources import (
    EnrichedState,
    WorkspaceState,
    column_definition_problems,
    depends_on_enriched,
    derived_provenance,
    evaluate_freshness,
    result_status,
)
from core.common.analysis_types import (
    ArtifactDependency,
    CalculatedColumn,
    DatasetDependency,
    EnrichedDependency,
    Provenance,
    ResultDependency,
    SourceRef,
    TransformationStep,
    WorkArea,
)
from core.common.data_types import DatasetSource
from core.common.quality_types import Freshness, SourceIdentity

ORIGINAL = SourceIdentity("d", DatasetSource.ORIGINAL, 1)


def cleaned(version: int, dataset: str = "d") -> SourceIdentity:
    return SourceIdentity(dataset, DatasetSource.CLEANED, version)


def on_cleaned(version: int) -> Provenance:
    return Provenance(SourceRef.cleaned(), (DatasetDependency(cleaned(version)),))


def on_artifact(artifact_id: str, name: str) -> Provenance:
    ref = SourceRef.saved_table(artifact_id)
    return Provenance(ref, (ArtifactDependency(artifact_id, name),))


def state(version: int = 3, dataset: str = "d", **parts) -> WorkspaceState:
    datasets = {
        DatasetSource.ORIGINAL: SourceIdentity(dataset, DatasetSource.ORIGINAL, 1),
        DatasetSource.CLEANED: cleaned(version, dataset),
    }
    return WorkspaceState(datasets=datasets, **parts)


def test_a_dataset_dependency_is_current_only_at_its_version() -> None:
    assert evaluate_freshness(on_cleaned(3), state(3)).is_current
    stale = evaluate_freshness(on_cleaned(3), state(5))
    assert stale.freshness is Freshness.OUTDATED
    assert stale.reasons == ("Cleaned changed from v3 to v5.",)
    original = Provenance(SourceRef.original(), (DatasetDependency(ORIGINAL),))
    assert evaluate_freshness(original, state(9)).is_current  # Original never changes
    replaced = evaluate_freshness(on_cleaned(3), state(3, dataset="other"))
    assert replaced.reasons == ("The dataset it was computed from was replaced.",)


def test_outdatedness_follows_chains_of_saved_tables() -> None:
    # Cleaned -> table A -> table B -> chart C (ARCHITECTURE.md, section 9.2).
    artifacts = {
        "A": on_cleaned(3),
        "B": on_artifact("A", "Table A"),
        "C": on_artifact("B", "Table B"),
    }
    chart = on_artifact("C", "Chart C")
    assert evaluate_freshness(chart, state(3, artifacts=artifacts)).is_current
    stale = evaluate_freshness(chart, state(4, artifacts=artifacts))
    assert stale.reasons == (
        'The saved table "Chart C" it used is Outdated.',
        'The saved table "Table B" it used is Outdated.',
        'The saved table "Table A" it used is Outdated.',
        "Cleaned changed from v3 to v4.",
    )


def test_a_new_analysis_of_an_outdated_table_keeps_its_history() -> None:
    artifacts = {"A": on_cleaned(3)}
    step = TransformationStep(WorkArea.GROUP_BY, {"by": ["city"]})
    provenance, lineage = derived_provenance(on_artifact("A", "A"), on_artifact("A", "A"), step)
    # Created now, from an Outdated table: still Outdated (ARCHITECTURE.md, section 9.4).
    assert not evaluate_freshness(lineage, state(4, artifacts=artifacts)).is_current
    assert lineage.steps == (step,)


def test_missing_references_are_reasons_not_errors() -> None:
    assert evaluate_freshness(on_artifact("gone", "Old"), state()).reasons == (
        'The saved table "Old" it used was deleted.',
    )
    enriched = Provenance(SourceRef.enriched(), (EnrichedDependency("e1", 2),))
    assert evaluate_freshness(enriched, state()).reasons == (
        "The Enriched workspace it used was removed.",
    )
    filters = ResultDependency("r-old", WorkArea.FILTERS)
    downstream = Provenance(SourceRef.result("r-old"), (filters,))
    assert evaluate_freshness(downstream, state()).reasons == (
        "The Filters & Sorting result it used was replaced or cleared.",
    )


def test_the_enriched_workspace_revision_and_base() -> None:
    reads = Provenance(SourceRef.enriched(), (EnrichedDependency("e1", 2),))
    current = state(3, enriched=EnrichedState("e1", 2, on_cleaned(3)))
    assert evaluate_freshness(reads, current).is_current
    rebuilt = state(3, enriched=EnrichedState("e1", 3, on_cleaned(3)))
    assert evaluate_freshness(reads, rebuilt).reasons == (
        "The Enriched workspace it used was rebuilt (revision 2 to 3).",
    )
    base_changed = state(4, enriched=EnrichedState("e1", 2, on_cleaned(3)))
    assert evaluate_freshness(reads, base_changed).reasons == (
        "The Enriched workspace it used is Outdated.",
        "Cleaned changed from v3 to v4.",
    )


def test_downstream_results_follow_the_applied_filters() -> None:
    filters = on_cleaned(3)
    downstream = Provenance(SourceRef.result("f1"), (ResultDependency("f1", WorkArea.FILTERS),))
    assert evaluate_freshness(downstream, state(3, results={"f1": filters})).is_current
    assert evaluate_freshness(downstream, state(4, results={"f1": filters})).reasons == (
        "The Filters & Sorting result it used is Outdated.",
        "Cleaned changed from v3 to v4.",
    )


def test_cycles_are_reported_instead_of_looping() -> None:
    artifacts = {"A": on_artifact("B", "B"), "B": on_artifact("A", "A")}
    status = evaluate_freshness(on_artifact("A", "A"), state(artifacts=artifacts))
    assert not status.is_current
    assert any("circular dependency" in reason for reason in status.reasons)


def test_reasons_are_listed_once() -> None:
    both = Provenance(
        SourceRef.cleaned(),
        (DatasetDependency(cleaned(3)), DatasetDependency(cleaned(3))),
    )
    assert len(evaluate_freshness(both, state(5)).reasons) == 1


def test_result_status_keeps_three_facts_apart() -> None:
    config = {"logic": "and"}
    direct = on_cleaned(3)
    status = result_status(
        direct, direct, config, state(3), selected_input=SourceRef.cleaned(), draft_config=config
    )
    assert status.freshness.is_current and not status.other_input
    assert not status.settings_changed
    moved = result_status(direct, direct, config, state(4), selected_input=SourceRef.original())
    assert not moved.freshness.is_current and moved.other_input and not moved.settings_changed
    edited = result_status(
        direct,
        direct,
        config,
        state(3),
        selected_input=SourceRef.cleaned(),
        draft_config={"logic": "or"},
    )
    assert edited.freshness.is_current and not edited.other_input and edited.settings_changed


# --- Effective input (regression: downstream results on applied filters) ---------------

FILTERS_STEP = TransformationStep(WorkArea.FILTERS, {"logic": "and"})
GROUP_STEP = TransformationStep(WorkArea.GROUP_BY, {"by": ("city",)})


def downstream_of_filters(filters_on: Provenance, filter_id: str = "f1"):
    """Group By read from the applied filters, as resolve_source and set_result build it."""
    filters_provenance, filters_lineage = derived_provenance(filters_on, filters_on, FILTERS_STEP)
    table = Provenance(
        SourceRef.result(filter_id), (ResultDependency(filter_id, WorkArea.FILTERS),)
    )
    provenance, lineage = derived_provenance(table, filters_lineage, GROUP_STEP)
    return filters_provenance, provenance, lineage


def status_for(provenance, lineage, selected: SourceRef, current: WorkspaceState):
    return result_status(provenance, lineage, {}, current, selected_input=selected)


def test_a_result_on_the_applied_filters_of_the_selected_source_is_not_another_input() -> None:
    filters, provenance, lineage = downstream_of_filters(on_cleaned(3))
    current = state(3, results={"f1": filters})
    on_selected = status_for(provenance, lineage, SourceRef.cleaned(), current)
    assert not on_selected.other_input and on_selected.freshness.is_current
    on_other = status_for(provenance, lineage, SourceRef.original(), current)
    assert on_other.other_input  # Cleaned's filters while Original is selected


def test_a_result_from_original_is_another_input_when_cleaned_is_selected() -> None:
    from_original = Provenance(SourceRef.original(), (DatasetDependency(ORIGINAL),))
    assert status_for(from_original, from_original, SourceRef.cleaned(), state()).other_input
    filters, provenance, lineage = downstream_of_filters(from_original)
    status = status_for(provenance, lineage, SourceRef.cleaned(), state(results={"f1": filters}))
    assert status.other_input  # filters of Original, read downstream


def test_saved_table_and_enriched_inputs_keep_their_identity() -> None:
    saved = on_artifact("T1", "Paid")  # not collapsed to the Cleaned it came from
    artifacts = {"T1": on_cleaned(3)}
    assert not status_for(
        saved, saved, SourceRef.saved_table("T1"), state(artifacts=artifacts)
    ).other_input
    assert status_for(saved, saved, SourceRef.cleaned(), state(artifacts=artifacts)).other_input
    filters, provenance, lineage = downstream_of_filters(saved)
    current = state(artifacts=artifacts, results={"f1": filters})
    assert not status_for(provenance, lineage, SourceRef.saved_table("T1"), current).other_input
    enriched = Provenance(SourceRef.enriched(), (EnrichedDependency("e1", 1),))
    current = state(enriched=EnrichedState("e1", 1, on_cleaned(3)))
    assert not status_for(enriched, enriched, SourceRef.enriched(), current).other_input
    assert status_for(enriched, enriched, SourceRef.cleaned(), current).other_input


def test_replaced_or_missing_filters_change_freshness_not_the_input() -> None:
    _, provenance, lineage = downstream_of_filters(on_cleaned(3))
    status = status_for(provenance, lineage, SourceRef.cleaned(), state(3))  # f1 is gone
    assert not status.other_input  # still computed from Cleaned, as recorded
    assert status.freshness.reasons == (
        "The Filters & Sorting result it used was replaced or cleared.",
    )


def test_cycles_cannot_affect_the_effective_input() -> None:
    looping = Provenance(SourceRef.result("r1"), (ResultDependency("r1", WorkArea.FILTERS),))
    _, provenance, lineage = downstream_of_filters(on_cleaned(3), filter_id="r1")
    status = status_for(provenance, lineage, SourceRef.cleaned(), state(results={"r1": looping}))
    assert not status.other_input
    assert any("circular dependency" in reason for reason in status.freshness.reasons)


def test_dependencies_on_the_enriched_workspace_are_found_through_tables() -> None:
    from_enriched = Provenance(SourceRef.enriched(), (EnrichedDependency("e1", 1),))
    artifacts = {"A": from_enriched, "B": on_artifact("A", "A")}
    assert depends_on_enriched(on_artifact("B", "B"), state(artifacts=artifacts))
    assert not depends_on_enriched(on_cleaned(3), state())
    looping = {"A": on_artifact("A", "A")}
    assert not depends_on_enriched(on_artifact("A", "A"), state(artifacts=looping))


def column(name: str, *depends_on: str) -> CalculatedColumn:
    return CalculatedColumn(name, "numeric", {}, depends_on)


def test_calculated_column_definitions_are_checked_before_building() -> None:
    assert column_definition_problems(["a", "b"], [column("c", "a"), column("d", "c")]) == ()
    assert column_definition_problems(["a"], [column("a")]) == (
        '"a" is already a column of the base data.',
    )
    assert column_definition_problems(["a"], [column("c", "d"), column("d", "a")]) == (
        '"c" uses "d", which is not available before it.',  # no forward references
    )
    assert column_definition_problems(["a"], [column("c", "c")]) == ('"c" cannot use itself.',)
    assert column_definition_problems(["a"], [column("c"), column("c")]) == (
        '"c" is defined more than once.',
    )
    assert column_definition_problems(["x"], [column("c", "x")]) == ()
    assert column_definition_problems([], [column("c", "gone")]) == (
        '"c" uses "gone", which is not available before it.',  # a removed base column
    )
