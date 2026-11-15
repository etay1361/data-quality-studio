"""Finding identity across runs (core/quality/identity.py)."""

import numpy as np
import pandas as pd
import pytest

from core.common.quality_types import CheckId, Finding, FindingScope, Severity
from core.quality.automatic_checks import CHECK_FUNCTIONS
from core.quality.identity import evidence, finding_id, row_hashes, track_findings

BASE = pd.DataFrame(
    {
        "order_id": [f"O{n}" for n in range(8)],
        "segment": ["Consumer", "consumer", "Consumer", "Corporate", "Consumer", None, "x", "y"],
        "amount": [10.0, None, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0],
    }
)


def tracked(data: pd.DataFrame) -> dict[tuple, tuple[str, str]]:
    """(check, kind, key) -> (finding_id, evidence) for every finding of every check."""
    findings = [f for function in CHECK_FUNCTIONS.values() for f in function(data).findings]
    return {
        (t.finding.check, t.finding.kind, t.finding.key): (t.finding_id, t.evidence)
        for t in track_findings(findings, data)
    }


def with_duplicates(data: pd.DataFrame) -> pd.DataFrame:
    return pd.concat([data, data.iloc[[2]]], ignore_index=True)


# --- Stable under order and index changes --------------------------------------------


def test_reordering_rows_keeps_identity_and_evidence() -> None:
    data = with_duplicates(BASE)
    shuffled = data.sample(frac=1, random_state=3).reset_index(drop=True)
    assert tracked(shuffled) == tracked(data)


def test_changing_the_index_keeps_identity_and_evidence() -> None:
    data = with_duplicates(BASE)
    relabelled = data.set_axis([f"r{n}" for n in range(len(data))])
    assert tracked(relabelled) == tracked(data)


def test_identity_never_uses_row_positions() -> None:
    data = with_duplicates(BASE)
    first = track_findings(CHECK_FUNCTIONS[CheckId.DUPLICATE_ROWS](data).findings, data)
    moved = pd.concat([data.iloc[[5, 6, 7]], data], ignore_index=True)  # shifts positions
    second = track_findings(CHECK_FUNCTIONS[CheckId.DUPLICATE_ROWS](moved).findings, moved)
    (original,) = first
    same = [t for t in second if t.finding_id == original.finding_id]
    assert len(same) == 1  # found again among the new groups
    assert same[0].finding.row_positions.tolist() != original.finding.row_positions.tolist()
    assert same[0].evidence == original.evidence


# --- Changes to affected records change the evidence ---------------------------------


def missing_amount(data: pd.DataFrame) -> tuple[str, str]:
    return tracked(data)[(CheckId.MISSING_VALUES, "missing_cells", ("amount",))]


def test_modifying_an_affected_record_changes_the_evidence() -> None:
    changed = BASE.copy()
    changed.loc[1, "order_id"] = "O-renamed"  # a different column of the affected row
    before, after = missing_amount(BASE), missing_amount(changed)
    assert before[0] == after[0]  # still the same kind of finding
    assert before[1] != after[1]  # but the data behind it changed: status resets


def test_inserting_an_affected_record_changes_the_evidence() -> None:
    inserted = pd.concat(
        [BASE, pd.DataFrame({"order_id": ["O9"], "segment": ["a"], "amount": [None]})],
        ignore_index=True,
    )
    assert missing_amount(BASE)[1] != missing_amount(inserted)[1]


def test_deleting_an_affected_record_changes_the_evidence() -> None:
    data = BASE.copy()
    data.loc[3, "amount"] = None  # two missing cells
    deleted = data.drop(index=3)
    assert missing_amount(data)[1] != missing_amount(deleted)[1]


def test_unaffected_changes_keep_the_evidence() -> None:
    changed = BASE.copy()
    changed.loc[7, "order_id"] = "O-other"  # row 7 has no missing amount
    inserted = pd.concat(
        [BASE, pd.DataFrame({"order_id": ["O9"], "segment": ["z"], "amount": [1.0]})],
        ignore_index=True,
    )
    assert missing_amount(changed) == missing_amount(BASE) == missing_amount(inserted)


def test_an_extra_identical_row_changes_duplicate_evidence() -> None:
    two = with_duplicates(BASE)
    three = pd.concat([two, BASE.iloc[[2]]], ignore_index=True)
    key = (CheckId.DUPLICATE_ROWS, "duplicate_rows", ())
    assert tracked(two)[key][0] == tracked(three)[key][0]
    assert tracked(two)[key][1] != tracked(three)[key][1]


def test_different_duplicate_groups_have_different_identities() -> None:
    data = pd.DataFrame({"a": [1, 1, 2, 2], "b": ["x", "x", "y", "y"]})
    ids = [
        t.finding_id
        for t in track_findings(CHECK_FUNCTIONS[CheckId.DUPLICATE_ROWS](data).findings, data)
    ]
    assert len(set(ids)) == 2


def test_the_same_looking_finding_on_other_records_is_not_the_same_finding() -> None:
    # "Consumer"/"consumer" variants on different records: same identity, different
    # evidence, so a status set on the first records does not carry to the others.
    other = BASE.copy()
    other["order_id"] = [f"P{n}" for n in range(8)]
    key = (CheckId.INCONSISTENT_TEXT, "formatting_variants", ("segment", "consumer"))
    assert tracked(BASE)[key][0] == tracked(other)[key][0]
    assert tracked(BASE)[key][1] != tracked(other)[key][1]


def test_renaming_a_column_changes_identity() -> None:
    renamed = BASE.rename(columns={"amount": "total"})
    ids = {identity for identity, _ in tracked(renamed).values()}
    assert missing_amount(BASE)[0] not in ids


# --- Column findings and edge cases --------------------------------------------------


def test_empty_column_identity_depends_on_the_column_only() -> None:
    data = BASE.assign(empty=None)
    fewer = data.iloc[:4]
    key = (CheckId.EMPTY_COLUMNS, "empty_column", ("empty",))
    assert tracked(data)[key] == tracked(fewer)[key]


def make(kind: str, key: tuple, rows) -> Finding:
    return Finding(
        check=CheckId.MISSING_VALUES,
        kind=kind,
        severity=Severity.REVIEW,
        scope=FindingScope.CELLS,
        columns=("c",),
        key=key,
        title="t",
        explanation="",
        recommendation=None,
        row_positions=np.array(rows),
        cell_count=len(rows),
    )


def test_colliding_identities_in_one_run_are_ambiguous() -> None:
    data = pd.DataFrame({"c": ["a", "b", "c"]})
    first, second, third = track_findings(
        [make("k", ("same",), [0]), make("k", ("same",), [1]), make("k", ("other",), [2])], data
    )
    assert first.ambiguous and second.ambiguous and not third.ambiguous
    assert first.finding_id != second.finding_id  # still distinct for the interface


def test_unhashable_rows_make_findings_ambiguous() -> None:
    data = pd.DataFrame({"c": [[1], [2]]})
    assert row_hashes(data) is None
    (only,) = track_findings([make("k", ("x",), [0])], data)
    assert only.ambiguous
    assert evidence(make("k", ("x",), [0]), None) is None


def test_duplicate_groups_without_hashes_have_no_identity() -> None:
    finding = Finding(
        check=CheckId.DUPLICATE_ROWS,
        kind="duplicate_rows",
        severity=Severity.ISSUE,
        scope=FindingScope.ROWS,
        columns=(),
        key=(),
        title="t",
        explanation="",
        recommendation=None,
        row_positions=np.array([0, 1]),
        cell_count=0,
        details={"first_row": 0},
    )
    assert finding_id(finding, None) is None


@pytest.mark.parametrize("data", [pd.DataFrame(), pd.DataFrame({"a": []})])
def test_tracking_empty_inputs(data) -> None:
    assert track_findings([], data) == ()
