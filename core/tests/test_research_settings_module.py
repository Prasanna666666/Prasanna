"""Public research settings: off by default, damaged state never enables network (atlas_core.research_settings)."""

import pytest

from atlas_core.errors import CoreError
from atlas_core.research_settings import ResearchSettings
from atlas_core.service import ResearchGate


def test_with_no_saved_settings_research_is_off(tmp_path):
    settings = ResearchSettings(tmp_path / "research.json", ResearchGate())
    assert settings.status() == {"enabled": False, "template": None}


def test_a_damaged_settings_file_leaves_research_off(tmp_path):
    path = tmp_path / "research.json"
    path.write_text("{not json")
    settings = ResearchSettings(path, ResearchGate())
    assert settings.status()["enabled"] is False


def test_an_invalid_template_is_refused_as_invalid_request(tmp_path):
    settings = ResearchSettings(tmp_path / "research.json", ResearchGate())
    with pytest.raises(CoreError) as refused:
        settings.set(12345)
    assert refused.value.code == "invalid_request"
    assert settings.status()["enabled"] is False
