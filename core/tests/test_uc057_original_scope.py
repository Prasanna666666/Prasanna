"""UC-057: reading the source adapters and an evidence page opens no original photo or document file.

The adapters read only signed metadata and record views, and the one document excerpt the owner selected. A stored original is opened only
by the separate file route the owner clicks (test_life_rewind_originals.py). SYNTHETIC data only: the fake link below answers from invented metadata.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_life_rewind_sources as sources  # noqa: E402
from test_life_rewind_sources import PHOTOS, Link  # noqa: E402

from atlas_core.life_rewind import Interval  # noqa: E402

A = Interval(date(2026, 1, 1), date(2026, 1, 31))
B = Interval(date(2026, 2, 1), date(2026, 2, 28))
FILE_ACCESS = re.compile(r"\b(open|read_bytes|read_text|os\.path|os\.stat|glob)\(|\bPath\(")


def test_the_source_adapters_contain_no_file_access():
    source = (TOOLS / "atlas_life_rewind_sources.py").read_text(encoding="utf-8")
    assert FILE_ACCESS.search(source) is None


def test_a_photo_original_is_metadata_only_and_only_the_metadata_route_is_asked():
    link = Link()
    link.photos_allowed = True
    snapshot = sources.load(link, ("photos",), A, B)[0]
    real = snapshot.observations[0]
    evidence = sources.read(link, real.evidence)
    assert evidence is not None
    assert "original image/video bytes were not opened" in evidence.excerpt
    assert set(link.calls) == {PHOTOS}
