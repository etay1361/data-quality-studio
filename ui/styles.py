"""Design tokens from docs/DESIGN_SYSTEM.md (v1.1).

These tokens are the single source of truth for colour values in Python code.
The Streamlit theme in ``.streamlit/config.toml`` mirrors them; a unit test keeps
the two in sync. Styling is applied through native theme settings rather than
custom CSS (DESIGN_SYSTEM.md, sections 2.3 and 15).
"""

from types import MappingProxyType
from typing import Final

# Core palette (DESIGN_SYSTEM.md, section 2.1).
CORE_COLORS: Final = MappingProxyType(
    {
        "background": "#0B1220",
        "sidebar": "#101B2D",
        "surface": "#172438",
        "surface_elevated": "#203149",
        "border": "#29394D",
        "primary": "#38BDF8",
        "secondary": "#2DD4BF",
        "text_primary": "#F1F5F9",
        "text_muted": "#9BAEC4",
    }
)

# Semantic status colours (DESIGN_SYSTEM.md, section 2.2). Always paired with a label or icon.
SEMANTIC_COLORS: Final = MappingProxyType(
    {
        "success": "#0CA30C",
        "warning": "#FAB219",
        "error": "#D03B3B",
        "info": "#38BDF8",
    }
)

# Subtle cell tints derived from the semantic colours: the same RGB at low opacity, so
# light text stays readable on the dark surface. Used for table highlights that are
# always paired with a text marker (never colour alone).
HIGHLIGHT_ALPHA: Final = 0.16
# A stronger tint of the same colour, for the few cells that matter most inside an
# already tinted area (for example the changed cells of a highlighted column).
EMPHASIS_ALPHA: Final = 0.32


def _tints(alpha: float) -> MappingProxyType:
    return MappingProxyType(
        {
            name: "rgba({}, {}, {}, {})".format(
                *(int(value[index : index + 2], 16) for index in (1, 3, 5)), alpha
            )
            for name, value in SEMANTIC_COLORS.items()
        }
    )


HIGHLIGHT_BACKGROUNDS: Final = _tints(HIGHLIGHT_ALPHA)
EMPHASIS_BACKGROUNDS: Final = _tints(EMPHASIS_ALPHA)

# Categorical chart palette in fixed slot order (DESIGN_SYSTEM.md, section 9).
CHART_PALETTE: Final = (
    "#3987E5",
    "#D95926",
    "#199E70",
    "#C98500",
    "#D55181",
    "#008300",
    "#9085E9",
    "#E66767",
)

# Spacing scale in pixels (DESIGN_SYSTEM.md, section 4).
SPACING_PX: Final = (4, 8, 12, 16, 24, 32)

# Corner radius used by the Streamlit theme; within the approved 8-12 px range.
BASE_RADIUS_PX: Final = 10

# Streamlit badge colour names used for status labels, keyed by semantic meaning.
STATUS_BADGE_COLORS: Final = MappingProxyType(
    {
        "success": "green",
        "warning": "yellow",
        "error": "red",
        "info": "blue",
        "neutral": "gray",
    }
)
