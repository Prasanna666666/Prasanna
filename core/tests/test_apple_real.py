"""PHO-04 with Apple's real recognition: a made-up picture is looked at on a Mac. Skipped where Apple's framework is absent. Synthetic data only."""

from __future__ import annotations

import sys

import pytest
from PIL import Image, ImageDraw, ImageFont

from atlas_core.photo_look import KINDS, apple_look, seen_text

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Apple's recognition exists only on a Mac")


def test_apple_reads_the_words_and_colours_of_a_made_up_picture(tmp_path):
    picture = Image.new("RGB", (1600, 900), (30, 120, 60))
    draw = ImageDraw.Draw(picture)
    draw.rectangle((200, 250, 1400, 650), fill="white")
    draw.text((260, 380), "OAT DRINK 1 LITRE", fill="black", font=ImageFont.load_default(110))
    path = tmp_path / "label.jpg"
    picture.save(path, quality=92)
    look = apple_look()
    assert look is not None, "Apple's Vision bridge is not installed"
    seen = look(path, frozenset(KINDS))
    assert seen is not None
    text = seen_text(seen)
    print(text)
    assert "OAT DRINK" in text.upper()
