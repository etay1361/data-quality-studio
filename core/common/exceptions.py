"""Domain exceptions shared across the application (ARCHITECTURE.md, section 11).

Every exception carries a short, user-facing English message. The presentation
layer shows that message instead of a stack trace; the original cause is kept as
``__cause__`` so unexpected failures remain diagnosable during development.
"""


class StudioError(Exception):
    """Base class for expected, user-explainable failures."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class InvalidFileError(StudioError):
    """The file cannot be accepted: unsupported type, empty, or too large."""


class FileReadError(StudioError):
    """The file was accepted but its content could not be read reliably."""


class ImportOptionsError(StudioError):
    """The selected worksheet or header row cannot be used for this file."""


class NoActiveDatasetError(StudioError):
    """An operation needs an active dataset, but none has been imported."""


class ReplacementNotConfirmedError(StudioError):
    """An import would replace the active dataset without the user's confirmation."""


class QualityConfigError(StudioError):
    """The quality check settings cannot be used, for example an unknown key column."""


class OutdatedResultsError(StudioError):
    """Review actions were requested on results that no longer describe the data."""


class RuleDefinitionError(StudioError):
    """A custom quality rule's settings cannot be used; ``problems`` lists every reason."""

    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__(" ".join(problems))
        self.problems = problems


class RuleNotFoundError(StudioError):
    """A custom quality rule was requested that does not exist (for example, deleted)."""


# --- Cleaning (Phase 4) ----------------------------------------------------------------


class CleaningError(StudioError):
    """Base class for cleaning failures. Managed data is unchanged when one is raised."""


class CleaningOperationError(CleaningError):
    """A cleaning operation could not be computed (for example, invalid input data)."""


class CleaningConfigError(CleaningOperationError):
    """A cleaning action's settings cannot be used (refused when the action is created)."""


class StalePreviewError(CleaningError):
    """A preview no longer matches the current Cleaned data, so it cannot be applied."""


class PreviewMismatchError(CleaningError):
    """Recomputing an operation for Apply produced data that differs from its preview."""


class CleaningLimitError(CleaningError):
    """Applying would exceed a history limit; nothing was applied or discarded.

    ``limit`` names the exceeded limit ("retained_bytes" or "steps"); ``used`` is the
    amount the history would need and ``maximum`` the configured limit, in the limit's
    unit (bytes or steps).
    """

    def __init__(self, message: str, *, limit: str, used: int, maximum: int) -> None:
        super().__init__(message)
        self.limit = limit
        self.used = used
        self.maximum = maximum


class StepNotFoundError(CleaningError):
    """A cleaning history step was requested that is not in the current history."""


class StepNotRestorableError(CleaningError):
    """A cleaning history step's snapshot was released, so it cannot be restored."""


class SnapshotDataError(CleaningError):
    """Data cannot be stored as a snapshot, because a value could be changed in place."""


class FingerprintError(CleaningError):
    """Data holds a type or value that cleaning cannot fingerprint, so it cannot be verified."""


class StepReleaseError(CleaningError):
    """A snapshot cannot be released (the Original and current snapshots are always kept)."""


class AnalysisError(StudioError):
    """Base class for analysis failures. Analysis state is unchanged when one is raised."""


class AnalysisSourceError(AnalysisError):
    """An analysis source does not exist (any more) or cannot be read."""


class AnalysisDependencyError(AnalysisError):
    """A dependency is invalid: circular, missing, or a definition that cannot be built."""


class AnalysisLimitError(AnalysisError):
    """Keeping a result would exceed the analysis memory budget; nothing was changed."""


class ArtifactNameError(AnalysisError):
    """A saved artifact name is empty or already used."""


class AnalysisConfigError(AnalysisError):
    """Analysis settings cannot be run on this data (wrong type, missing column, ...)."""


class ExportError(StudioError):
    """Data cannot be written in the requested format; nothing was changed."""
