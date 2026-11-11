"""Design tokens match DESIGN_SYSTEM.md and stay in sync with the Streamlit theme."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from ui import styles

HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def relative_luminance(hex_color: str) -> float:
    """WCAG 2 relative luminance of an sRGB hex colour."""
    channels = []
    for i in (1, 3, 5):
        value = int(hex_color[i : i + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(foreground: str, background: str) -> float:
    lighter, darker = sorted(
        (relative_luminance(foreground), relative_luminance(background)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


@pytest.fixture(scope="module")
def theme(project_root: Path) -> dict[str, Any]:
    with (project_root / ".streamlit" / "config.toml").open("rb") as config_file:
        return tomllib.load(config_file)["theme"]


def test_contrast_ratio_reference_values() -> None:
    assert contrast_ratio("#FFFFFF", "#000000") == pytest.approx(21.0)
    assert contrast_ratio("#777777", "#777777") == pytest.approx(1.0)


def test_core_palette_matches_design_system() -> None:
    assert dict(styles.CORE_COLORS) == {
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


def test_all_token_values_are_hex_colors() -> None:
    values = [
        *styles.CORE_COLORS.values(),
        *styles.SEMANTIC_COLORS.values(),
        *styles.CHART_PALETTE,
    ]
    assert all(HEX_COLOR.match(value) for value in values)


def test_chart_palette_has_eight_distinct_slots() -> None:
    assert len(styles.CHART_PALETTE) == 8
    assert len({color.upper() for color in styles.CHART_PALETTE}) == 8


def test_semantic_colors_are_not_reused_as_chart_colors() -> None:
    chart = {color.upper() for color in styles.CHART_PALETTE}
    assert not chart & {color.upper() for color in styles.SEMANTIC_COLORS.values()}


def test_radius_and_spacing_follow_design_system() -> None:
    assert 8 <= styles.BASE_RADIUS_PX <= 12
    assert styles.SPACING_PX == (4, 8, 12, 16, 24, 32)


def test_theme_is_dark_and_mirrors_core_tokens(theme: dict[str, Any]) -> None:
    colors = styles.CORE_COLORS
    assert theme["base"] == "dark"
    assert theme["backgroundColor"] == colors["background"]
    assert theme["secondaryBackgroundColor"] == colors["surface"]
    assert theme["primaryColor"] == colors["primary"]
    assert theme["textColor"] == colors["text_primary"]
    assert theme["borderColor"] == colors["border"]
    assert theme["sidebar"]["backgroundColor"] == colors["sidebar"]
    assert theme["baseRadius"] == f"{styles.BASE_RADIUS_PX}px"


def test_inline_code_uses_text_tokens_not_a_status_color(theme: dict[str, Any]) -> None:
    colors = styles.CORE_COLORS
    assert theme["codeTextColor"] == colors["text_primary"]
    assert theme["codeBackgroundColor"] == colors["surface_elevated"]
    assert theme["codeTextColor"] not in styles.SEMANTIC_COLORS.values()


def test_theme_mirrors_semantic_and_chart_tokens(theme: dict[str, Any]) -> None:
    semantic = styles.SEMANTIC_COLORS
    assert theme["greenColor"] == semantic["success"]
    assert theme["yellowColor"] == semantic["warning"]
    assert theme["redColor"] == semantic["error"]
    assert theme["blueColor"] == semantic["info"]
    assert tuple(theme["chartCategoricalColors"]) == styles.CHART_PALETTE


def test_theme_uses_inter_with_fallback(theme: dict[str, Any]) -> None:
    assert theme["font"].startswith("Inter:")
    assert theme["font"].endswith("sans-serif")


@pytest.mark.parametrize("surface", ["background", "sidebar", "surface", "surface_elevated"])
def test_text_tokens_meet_wcag_aa_on_surfaces(surface: str) -> None:
    background = styles.CORE_COLORS[surface]
    assert contrast_ratio(styles.CORE_COLORS["text_primary"], background) >= 4.5
    assert contrast_ratio(styles.CORE_COLORS["text_muted"], background) >= 4.5


@pytest.mark.parametrize("surface", ["background", "surface"])
def test_chart_colors_meet_mark_contrast_on_chart_surfaces(surface: str) -> None:
    background = styles.CORE_COLORS[surface]
    assert all(contrast_ratio(color, background) >= 3.0 for color in styles.CHART_PALETTE)


def test_semantic_colors_meet_indicator_contrast_on_surface() -> None:
    surface = styles.CORE_COLORS["surface"]
    assert all(contrast_ratio(color, surface) >= 3.0 for color in styles.SEMANTIC_COLORS.values())
