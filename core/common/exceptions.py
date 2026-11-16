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
