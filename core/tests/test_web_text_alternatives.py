"""WCAG 1.1.1 (text alternatives for charts) and WCAG 3.3.1 / 1.3.1 (a field's error is tied to the field). Synthetic data only."""

import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_health_history_web as history_web
import atlas_home_web
from atlas_health_web import health_page
from test_health_history import reading

from atlas_core.health_history import history_page

SUMMARY = {
    "state": "ready",
    "reading_count": 2,
    "computed_by_code": True,
    "measures": [
        {
            "measure": "Resting heart rate",
            "unit": "bpm",
            "count": 2,
            "latest": {"date": "2026-10-02", "value": "58", "basis": "measured"},
            "minimum": "58",
            "maximum": "61",
            "average": "59.5",
            "average_is_rounded": False,
            "bases": ["measured"],
        }
    ],
}
CHANGE = {"state": "recorded_change", "first": {"date": "2026-10-01", "value": "61", "basis": "measured", "source": "Owner CSV"}, "change": "-3"}


def _visually_hidden_lists(fragment: str) -> str:
    """The text of every visually hidden list in the fragment: the text alternative a screen reader reads."""
    return " ".join(re.findall(r"<ul class='visually-hidden'>(.*?)</ul>", fragment, flags=re.S))


def test_the_health_sparkline_has_a_text_list_of_its_two_values():
    measure = {**SUMMARY["measures"][0], "latest_record_id": "r2", "trend": CHANGE, "latest": SUMMARY["measures"][0]["latest"]}
    page = health_page({**SUMMARY, "measures": [measure]}).decode()
    alternative = _visually_hidden_lists(page)
    assert "61 bpm on 2026-10-01" in alternative and "58 bpm on 2026-10-02" in alternative


def test_the_energy_chart_has_a_text_list_of_every_day_including_the_gap():
    window = ["2026-12-16", "2026-12-17"]
    chart = atlas_home_web._energy_chart([{"day": "2026-12-16", "energy_wh": 1000}], window)
    alternative = _visually_hidden_lists(chart)
    assert "2026-12-16: 1000 Wh measured" in alternative
    assert "2026-12-17: no complete measured day" in alternative


def test_the_comfort_chart_values_are_listed_right_after_it():
    readings = [
        {"observed_at": "2026-12-16T08:00:00Z", "temperature_tenths_c": 205, "humidity_tenths_percent": 480, "quality": "ok"},
        {"observed_at": "2026-12-16T12:00:00Z", "temperature_tenths_c": 219, "humidity_tenths_percent": 455, "quality": "ok"},
    ]
    section = atlas_home_web._comfort_section(readings, ["2026-12-16"])
    chart_end = section.index("</svg>") + len("</svg>")
    after = section[chart_end:]
    assert "20.5 C" in after and "21.9 C" in after


def test_the_health_history_plot_has_a_text_list_of_its_values_outside_the_tab_order():
    readings = [reading("w1", "2026-06-01T07:00:00+00:00", "72.4"), reading("w2", "2026-06-04T07:00:00+00:00", "72.1")]
    choice = history_web.Choice("Body weight", "kg")
    newest = history_web.read(lambda _path, body: history_page(readings, body, "g"), choice)
    body = history_web.section(newest, choice, [], None, None)
    start = body.index("id='plot'")
    plot = body[start : body.index("</ul></div>", start) + len("</ul></div>")]
    alternative = _visually_hidden_lists(plot)
    assert "72.4 kg" in alternative and "72.1 kg" in alternative and "2026-06-04" in alternative
    assert plot.count("tabindex='0'") == 1 and "tabindex='-1'" in plot  # only the plot is in the tab order; its points are not


def test_a_field_error_is_tied_to_its_input_by_id():
    from atlas_style import field_error, field_error_attributes

    assert field_error_attributes("ask-error") == " aria-invalid='true' aria-describedby='ask-error'"
    assert field_error("ask-error", "Type a <b>question</b>.") == "<p id='ask-error' role='alert'>Type a &lt;b&gt;question&lt;/b&gt;.</p>"


def test_the_home_question_field_with_an_error_has_aria_describedby_and_aria_invalid(tmp_path):
    page = atlas_home_web.home_page(SimpleNamespace(docs=tmp_path), ask_error="Nothing was looked up: type a question.").decode()
    field = re.search(r"<input type='text' name='q'[^>]*>", page).group(0)
    assert "aria-describedby='ask-error'" in field and "aria-invalid='true'" in field
    assert "<p id='ask-error' role='alert'>Nothing was looked up: type a question.</p>" in page


def test_the_home_question_field_without_an_error_has_no_error_attributes(tmp_path):
    page = atlas_home_web.home_page(SimpleNamespace(docs=tmp_path)).decode()
    field = re.search(r"<input type='text' name='q'[^>]*>", page).group(0)
    assert "aria-describedby" not in field and "aria-invalid" not in field and "ask-error" not in page
