"""Contracts of Calculated Columns (PRODUCT_SPEC.md, section 8.3; Milestone 5.4).

A ``Calculation`` is one guided operation: an ``Operation``, its operands (each a
column, named exactly, or a typed constant entered as text), and the operation's
options. There is no expression language: every operation is a fixed entry of
``OPERATIONS`` with typed operand slots, so nothing the user enters is ever executed.

Operand slots accept columns by stored type (never by an inferred likely type, so text
holding numbers is not used as numbers until Cleaning's Convert type makes it numbers):

- Number operations: Integer and Decimal columns, and number constants.
- Text operations: Text columns (Combine also takes Integer, Decimal, and Date/time
  columns, written as text the way Cleaning's Convert type writes them).
- Date operations: Date/time columns, and dates (YYYY-MM-DD) where a slot allows one.

Every calculation reads at least one column. Its dependencies are the columns its
operands name (``references``), derived from the definition, never supplied.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from core.common.analysis_types import CalculationKind, frozen_config
from core.common.data_types import ColumnKind

MAX_OUTPUT_NAME: Final = 100
MAX_PARTS: Final = 20  # operands of Combine
MAX_TEXT_OPTION: Final = 1_000  # characters of a text option or text constant


class Operation(StrEnum):
    # Numbers
    ADD = "add"
    SUBTRACT = "subtract"
    MULTIPLY = "multiply"
    DIVIDE = "divide"
    PERCENT_OF = "percent_of"
    POWER = "power"
    MODULO = "modulo"
    NEGATE = "negate"
    ABSOLUTE = "absolute"
    ROUND = "round"
    # Text
    COMBINE = "combine"
    UPPER = "upper"
    LOWER = "lower"
    TITLE = "title"
    TRIM = "trim"
    LENGTH = "length"
    FIRST_CHARACTERS = "first_characters"
    LAST_CHARACTERS = "last_characters"
    REPLACE = "replace"
    # Dates
    DATE_PART = "date_part"
    ADD_TIME = "add_time"
    SUBTRACT_TIME = "subtract_time"
    DATE_DIFFERENCE = "date_difference"
    START_OF = "start_of"

    @property
    def spec(self) -> "OperationSpec":
        return OPERATIONS[self]

    @property
    def label(self) -> str:
        return OPERATIONS[self].label

    @property
    def kind(self) -> CalculationKind:
        return OPERATIONS[self].kind


class ConstantType(StrEnum):
    NUMBER = "number"  # a whole number or an exact decimal
    INTEGER = "integer"  # a whole number
    TEXT = "text"
    DATE = "date"  # YYYY-MM-DD


@dataclass(frozen=True)
class Slot:
    """An operand position: the column types it accepts and the constant it allows."""

    label: str
    kinds: frozenset[ColumnKind]
    constant: ConstantType | None = None


@dataclass(frozen=True)
class OptionSpec:
    """An option: an integer in a range, a choice, a flag, or text."""

    label: str
    type: str  # "integer", "choice", "flag", or "text"
    default: Any
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    required: bool = False  # text that must not be empty
    help: str = ""


@dataclass(frozen=True)
class OperationSpec:
    label: str
    kind: CalculationKind
    slots: tuple[Slot, ...]
    options: Mapping[str, OptionSpec] = field(default_factory=dict)
    variadic: bool = False  # Combine: its one slot repeats, 2 to MAX_PARTS times
    help: str = ""


NUMBER_KINDS: Final = frozenset({ColumnKind.INTEGER, ColumnKind.DECIMAL})
TEXT_KINDS: Final = frozenset({ColumnKind.TEXT})
DATE_KINDS: Final = frozenset({ColumnKind.DATETIME})
COMBINE_KINDS: Final = frozenset(
    {ColumnKind.TEXT, ColumnKind.INTEGER, ColumnKind.DECIMAL, ColumnKind.DATETIME}
)

DATE_PARTS: Final = {
    "year": "Year",
    "quarter": "Quarter (1-4)",
    "month": "Month (1-12)",
    "day": "Day of the month",
    "iso_week": "ISO week (1-53)",
    "weekday": "Weekday (1 = Monday to 7 = Sunday)",
    "hour": "Hour (0-23)",
}
TIME_UNITS: Final = ("days", "weeks", "months", "years")
DIFFERENCE_UNITS: Final = ("days", "weeks")
START_UNITS: Final = ("day", "month", "year")


def _number(label: str) -> Slot:
    return Slot(label, NUMBER_KINDS, ConstantType.NUMBER)


def _only(label: str, kinds: frozenset[ColumnKind]) -> Slot:
    return Slot(label, kinds)


_N, _T, _D = CalculationKind.NUMERIC, CalculationKind.TEXT, CalculationKind.DATE
_PLACES: Final = OptionSpec("Decimal places", "integer", 0, minimum=0, maximum=15)
_COUNT: Final = OptionSpec("Characters", "integer", 1, minimum=1, maximum=10_000)

OPERATIONS: Final[Mapping[Operation, OperationSpec]] = {
    Operation.ADD: OperationSpec("Add", _N, (_number("Number"), _number("Plus"))),
    Operation.SUBTRACT: OperationSpec("Subtract", _N, (_number("Number"), _number("Minus"))),
    Operation.MULTIPLY: OperationSpec("Multiply", _N, (_number("Number"), _number("Times"))),
    Operation.DIVIDE: OperationSpec(
        "Divide",
        _N,
        (_number("Dividend"), _number("Divisor")),
        help="Division by zero gives a missing value.",
    ),
    Operation.PERCENT_OF: OperationSpec(
        "Percentage of",
        _N,
        (_number("Part"), _number("Whole")),
        help="Part ÷ whole × 100. A whole of zero gives a missing value.",
    ),
    Operation.POWER: OperationSpec(
        "Power",
        _N,
        (_number("Base"), _number("Exponent")),
        help="Results that are not real numbers, or too large, are missing.",
    ),
    Operation.MODULO: OperationSpec(
        "Remainder (modulo)",
        _N,
        (_number("Number"), _number("Divisor")),
        help="The remainder has the divisor's sign, as Excel's MOD. A divisor of zero "
        "gives a missing value.",
    ),
    Operation.NEGATE: OperationSpec("Negate", _N, (_only("Number", NUMBER_KINDS),)),
    Operation.ABSOLUTE: OperationSpec("Absolute value", _N, (_only("Number", NUMBER_KINDS),)),
    Operation.ROUND: OperationSpec(
        "Round",
        _N,
        (_only("Number", NUMBER_KINDS),),
        {"places": _PLACES},
        help="Half up, on the decimal value: 2.675 to two places is 2.68; -2.5 is -3.",
    ),
    Operation.COMBINE: OperationSpec(
        "Combine",
        _T,
        (Slot("Part", COMBINE_KINDS, ConstantType.TEXT),),
        {
            "separator": OptionSpec("Separator", "text", " "),
            "missing_as_empty": OptionSpec(
                "Treat missing values as empty text",
                "flag",
                False,
                help="Off: a missing part makes the result missing. On: a missing part is "
                "written as empty text; a row with every column part missing stays missing.",
            ),
        },
        variadic=True,
        help="Numbers and dates are written as text as Cleaning's Convert type writes them.",
    ),
    Operation.UPPER: OperationSpec("Upper case", _T, (_only("Text", TEXT_KINDS),)),
    Operation.LOWER: OperationSpec("Lower case", _T, (_only("Text", TEXT_KINDS),)),
    Operation.TITLE: OperationSpec(
        "Title case",
        _T,
        (_only("Text", TEXT_KINDS),),
        help="The first letter of each word upper case, the others lower case.",
    ),
    Operation.TRIM: OperationSpec(
        "Trim spaces",
        _T,
        (_only("Text", TEXT_KINDS),),
        help="Removes spaces, tabs, and line breaks at both ends; spaces inside stay.",
    ),
    Operation.LENGTH: OperationSpec(
        "Length", _T, (_only("Text", TEXT_KINDS),), help="The number of characters."
    ),
    Operation.FIRST_CHARACTERS: OperationSpec(
        "First characters", _T, (_only("Text", TEXT_KINDS),), {"count": _COUNT}
    ),
    Operation.LAST_CHARACTERS: OperationSpec(
        "Last characters", _T, (_only("Text", TEXT_KINDS),), {"count": _COUNT}
    ),
    Operation.REPLACE: OperationSpec(
        "Replace text",
        _T,
        (_only("Text", TEXT_KINDS),),
        {
            "find": OptionSpec("Find", "text", "", required=True),
            "replace_with": OptionSpec("Replace with", "text", ""),
        },
        help="Every occurrence, exactly as typed (case-sensitive; not a pattern).",
    ),
    Operation.DATE_PART: OperationSpec(
        "Date part",
        _D,
        (_only("Date", DATE_KINDS),),
        {"part": OptionSpec("Part", "choice", "year", choices=tuple(DATE_PARTS))},
        help="In the column's own time zone.",
    ),
    Operation.ADD_TIME: OperationSpec(
        "Add time",
        _D,
        (
            _only("Date", DATE_KINDS),
            Slot("Amount", frozenset({ColumnKind.INTEGER}), ConstantType.INTEGER),
        ),
        {"unit": OptionSpec("Unit", "choice", "days", choices=TIME_UNITS)},
        help="Calendar arithmetic on the local date and time; adding months keeps the "
        "day when it exists, else the month's last day (31 January + 1 month = 28 or 29 "
        "February).",
    ),
    Operation.SUBTRACT_TIME: OperationSpec(
        "Subtract time",
        _D,
        (
            _only("Date", DATE_KINDS),
            Slot("Amount", frozenset({ColumnKind.INTEGER}), ConstantType.INTEGER),
        ),
        {"unit": OptionSpec("Unit", "choice", "days", choices=TIME_UNITS)},
        help="As Add time, backwards.",
    ),
    Operation.DATE_DIFFERENCE: OperationSpec(
        "Difference between dates",
        _D,
        (
            Slot("From", DATE_KINDS, ConstantType.DATE),
            Slot("To", DATE_KINDS, ConstantType.DATE),
        ),
        {"unit": OptionSpec("Unit", "choice", "days", choices=DIFFERENCE_UNITS)},
        help="To minus From, in calendar days of the column's time zone (negative when To "
        "is earlier). Weeks are complete weeks, rounded toward zero: 10 days is 1 week, "
        "-10 days is -1 week.",
    ),
    Operation.START_OF: OperationSpec(
        "Start of period",
        _D,
        (_only("Date", DATE_KINDS),),
        {"unit": OptionSpec("Period", "choice", "month", choices=START_UNITS)},
        help="Midnight at the start of the day, month, or year, in the column's time zone.",
    ),
}

_SYMBOLS: Final = {
    Operation.ADD: "+",
    Operation.SUBTRACT: "−",
    Operation.MULTIPLY: "×",
    Operation.DIVIDE: "÷",
    Operation.POWER: "^",
    Operation.MODULO: "mod",
}


def operations_for(kind: CalculationKind) -> tuple[Operation, ...]:
    """The operations of one category, in the standard order."""
    return tuple(op for op in Operation if op.kind is CalculationKind(kind))


@dataclass(frozen=True)
class Operand:
    """A column, named exactly as in the data, or a constant, as the user typed it."""

    column: str | None = None
    value: str | None = None

    def __post_init__(self) -> None:
        if (self.column is None) == (self.value is None):
            raise ValueError("an operand is a column or a constant")
        if self.column is not None and (not isinstance(self.column, str) or not self.column):
            raise ValueError("a column operand names a column")
        if self.value is not None and not isinstance(self.value, str):
            raise TypeError("a constant is given as text")

    @property
    def is_column(self) -> bool:
        return self.column is not None

    def describe(self) -> str:
        return self.column if self.column is not None else f"“{self.value}”"


@dataclass(frozen=True)
class Calculation:
    """One operation with its operands and options (validated by the engine)."""

    operation: Operation
    operands: tuple[Operand, ...]
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "operation", Operation(self.operation))
        object.__setattr__(self, "operands", tuple(self.operands))
        for operand in self.operands:
            if not isinstance(operand, Operand):
                raise TypeError(f"not an operand: {operand!r}")
        spec = self.operation.spec
        unknown = sorted(set(self.options) - set(spec.options))
        if unknown:
            raise ValueError(f"{self.operation.label} has no option {unknown[0]!r}")
        object.__setattr__(self, "options", frozen_config(dict(self.options)))

    def __hash__(self) -> int:
        return hash((self.operation, self.operands, tuple(sorted(self.options.items()))))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Calculation):
            return NotImplemented
        return (self.operation, self.operands, dict(self.options)) == (
            other.operation,
            other.operands,
            dict(other.options),
        )

    @property
    def kind(self) -> CalculationKind:
        return self.operation.kind

    def option(self, name: str) -> Any:
        """The option's value, or its default."""
        spec = self.operation.spec.options[name]
        return self.options.get(name, spec.default)

    def references(self) -> tuple[str, ...]:
        """The columns it reads, in operand order, each once."""
        names: list[str] = []
        for operand in self.operands:
            if operand.column is not None and operand.column not in names:
                names.append(operand.column)
        return tuple(names)

    def describe(self) -> str:
        """For example "amount × “1.2”", "Year of order date", "Days from start to end"."""
        op = self.operation
        parts = [operand.describe() for operand in self.operands]
        if not parts:
            return op.label
        if op in _SYMBOLS and len(parts) == 2:
            return f"{parts[0]} {_SYMBOLS[op]} {parts[1]}"
        first = parts[0]
        if op is Operation.PERCENT_OF and len(parts) == 2:
            return f"{parts[0]} as % of {parts[1]}"
        if op is Operation.NEGATE:
            return f"−{first}"
        if op is Operation.ROUND:
            return f"{first} rounded to {self.option('places')} decimal places"
        if op is Operation.COMBINE:
            separator = self.option("separator")
            return f"Combine {', '.join(parts)} with “{separator}”"
        if op in (Operation.FIRST_CHARACTERS, Operation.LAST_CHARACTERS):
            which = "First" if op is Operation.FIRST_CHARACTERS else "Last"
            return f"{which} {self.option('count')} characters of {first}"
        if op is Operation.REPLACE:
            return (
                f"{first} with “{self.option('find')}” replaced by “{self.option('replace_with')}”"
            )
        if op is Operation.DATE_PART:
            return f"{DATE_PARTS.get(self.option('part'), self.option('part'))} of {first}"
        if op in (Operation.ADD_TIME, Operation.SUBTRACT_TIME) and len(parts) == 2:
            sign = "+" if op is Operation.ADD_TIME else "−"
            return f"{first} {sign} {parts[1]} {self.option('unit')}"
        if op is Operation.DATE_DIFFERENCE and len(parts) == 2:
            return f"{str(self.option('unit')).capitalize()} from {parts[0]} to {parts[1]}"
        if op is Operation.START_OF:
            return f"Start of {self.option('unit')} of {first}"
        return f"{op.label} of {', '.join(parts)}"

    def default_name(self) -> str:
        """The suggested output name: the description, at most 100 characters."""
        return self.describe()[:MAX_OUTPUT_NAME].strip()

    def to_config(self) -> Mapping[str, Any]:
        """The frozen mapping stored as the calculated column's definition."""
        return frozen_config(
            {
                "operation": self.operation.value,
                "operands": [
                    {"column": o.column} if o.is_column else {"value": o.value}
                    for o in self.operands
                ],
                "options": dict(self.options),
            }
        )

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "Calculation":
        """Read a stored definition; anything unknown or malformed raises ValueError."""
        try:
            operation = Operation(config["operation"])
            operands = []
            for item in config.get("operands", ()):
                if set(item) == {"column"}:
                    operands.append(Operand(column=item["column"]))
                elif set(item) == {"value"}:
                    operands.append(Operand(value=item["value"]))
                else:
                    raise ValueError(f"not an operand: {dict(item)!r}")
            return cls(operation, tuple(operands), dict(config.get("options", {})))
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"not a calculation definition: {error}") from error
