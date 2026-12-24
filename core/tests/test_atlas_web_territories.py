"""SCR-01: every part of life has its own colour, and each one stays readable (4.5:1) on every surface it is used on, in both themes."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_shell import SECTIONS
from atlas_style import CSS, TERRITORIES

LIGHT, DARK = ("#ffffff", "#f4f6f3"), ("#1e2523", "#121716", "#10201c")


def _light(colour: str) -> float:
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one: str, other: str) -> float:
    high, low = sorted((_light(one), _light(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("name", TERRITORIES)
def test_each_colour_is_readable_in_both_themes(name):
    accent, soft, dark_accent, dark_soft = TERRITORIES[name]
    assert min(contrast(accent, surface) for surface in (*LIGHT, soft)) >= 4.5
    assert min(contrast(dark_accent, surface) for surface in (*DARK, dark_soft)) >= 4.5
    assert contrast("#172322", soft) >= 4.5 and contrast("#f3f4ef", dark_soft) >= 4.5


def test_every_colour_belongs_to_a_section_of_the_shell_and_reaches_the_stylesheet():
    assert set(TERRITORIES) <= {key for key, *_ in SECTIONS}
    assert all(CSS.count(f".app[data-section={name}]") == 3 for name in TERRITORIES)
