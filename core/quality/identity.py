"""Identity of findings across runs, so review statuses are kept only when reliable.

A review status (Reviewed, Ignored) applies to a finding in a later run only when both
of these match the run where it was set:

- ``finding_id``: SHA-256 of the check, finding kind, column names, and the finding's
  content key (for example the marker text, the normalized text value, or the repeated
  key value). Duplicate-row groups, which have no content key, use the content hash of
  the duplicated row. Row positions and index labels are never part of it.
- ``evidence``: SHA-256 of the sorted content hashes of every affected row, as a
  multiset (identical rows count once each), together with the column names and cell
  count. Column-level findings (an empty column) use the column name only.

Consequences, by design:

- Reordering rows, resetting or renumbering the index: identity and evidence unchanged,
  so statuses are kept.
- Inserting, deleting, or modifying an affected record, or changing how many identical
  rows there are: evidence changes, so the status resets to Open. Any change to an
  affected row resets it, even in an unrelated column; the data has no record ID that
  would allow anything less strict.
- Renaming or reordering columns changes identity or evidence: reset.
- Two findings of one run with the same identity (not expected from the checks, but
  guarded), or data whose rows cannot be hashed: the findings are marked ambiguous and
  never keep a status.

Row hashes are 64-bit (``pandas.util.hash_pandas_object``, index excluded). A
collision between two different affected rows is negligible at the target dataset
size; pandas hashes object values through their text, so ``1`` and ``"1"`` in a mixed
column hash alike.
"""

import hashlib
from collections import Counter
from collections.abc import Iterable

import numpy as np
import pandas as pd

from core.common.quality_types import Finding, FindingScope, TrackedFinding


def row_hashes(data: pd.DataFrame) -> np.ndarray | None:
    """A 64-bit content hash per row (index excluded), or None if rows cannot be hashed."""
    if data.shape[1] == 0:
        return np.zeros(len(data), dtype=np.uint64)
    try:
        hashes = pd.util.hash_pandas_object(data, index=False)
    except (TypeError, ValueError):  # unhashable cell values, for example lists
        return None
    return hashes.to_numpy(dtype=np.uint64)


def finding_id(finding: Finding, hashes: np.ndarray | None) -> str | None:
    """The finding's identity, or None when it cannot be determined."""
    parts = [finding.check.value, finding.kind, *finding.columns, "|", *finding.key]
    if finding.kind == "duplicate_rows":
        if hashes is None:
            return None
        parts.append(f"{int(hashes[finding.details['first_row']]):016x}")
    return _digest(parts)


def evidence(finding: Finding, hashes: np.ndarray | None) -> str | None:
    """Fingerprint of the data behind a finding, or None when it cannot be computed."""
    if finding.scope is FindingScope.COLUMN:
        return _digest(["column", *finding.columns])
    if hashes is None:
        return None
    affected = np.sort(hashes[finding.row_positions])
    digest = hashlib.sha256()
    digest.update("\x1f".join([*finding.columns, str(finding.cell_count)]).encode())
    digest.update(affected.tobytes())
    return digest.hexdigest()


def track_findings(findings: Iterable[Finding], data: pd.DataFrame) -> tuple[TrackedFinding, ...]:
    """Attach identity and evidence to every finding of a run."""
    findings = list(findings)
    needs_rows = any(finding.scope is not FindingScope.COLUMN for finding in findings)
    hashes = row_hashes(data) if needs_rows else None
    identities = [(finding_id(f, hashes), evidence(f, hashes)) for f in findings]
    counts = Counter(identity for identity, _ in identities if identity is not None)
    seen: Counter[str] = Counter()
    tracked = []
    for index, (finding, (identity, proof)) in enumerate(zip(findings, identities, strict=True)):
        ambiguous = identity is None or proof is None or counts[identity] > 1
        if identity is None:
            identity = f"unidentified-{index}"
        elif counts[identity] > 1:
            seen[identity] += 1
            identity = f"{identity}~{seen[identity]}"
        tracked.append(TrackedFinding(finding, identity, proof or "", ambiguous))
    return tuple(tracked)


def _digest(parts: Iterable[str]) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
