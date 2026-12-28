"""SCR-06: what the website shows when the Core is lost after start, or never started. Real handler, real Core, synthetic data only.

Health and Finance are not taken from exported files (an export cannot see a withdrawn permission), the pages say so and offer no fields,
and the Travel comparison, which keeps nothing, still runs on this computer with the typed fields kept."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_local_records
from conftest import KEY
from test_memory import MemoryWorld
from test_web_compare_and_filters import Website

from atlas_core.records import InMemoryRecords, Record

TRIPS = {
    "currency": "EUR", "budget_minor": "100000",
    "id1": "synthetic-a", "route_minor1": "40000", "stay_minor1": "0", "other_minor1": "0",
    "id2": "synthetic-b", "route_minor2": "120000", "stay_minor2": "0", "other_minor2": "0",
}  # fmt: skip
EXPORTED = "Synthetic exported groceries 98765"


def _page_body(page: str) -> str:
    return re.search(r"<main[^>]*>(.*)</main>", page, re.S).group(1)


def _exports(folder: Path) -> Path:
    folder.mkdir()
    row = {
        "record_id": "m1",
        "domain": "finance",
        "date": "2026-12-01",
        "title": EXPORTED,
        "fields": {"amount": "987.65", "currency": "EUR", "kind": "expense"},
    }
    (folder / "money.json").write_text(json.dumps([row]), encoding="utf-8")
    return folder


def _without_figures(web: Website) -> None:
    for path, name in (("/health?view=records", "Health"), ("/finance?view=records", "Finance")):
        body = _page_body(web.call("GET", path))
        assert f"{name} is not connected" in body and "only through the running Core" in body and "cannot see a withdrawn permission" in body
        assert not re.search(r"<(form|input|select|textarea|table)\b", body), (path, body)
        assert EXPORTED not in body and "987.65" not in body and "records folder" not in body


def _compared(web: Website) -> str:
    page = web.call("POST", "/travel/compare", TRIPS)
    assert "Lowest cost: synthetic-a." in page and "<td>40000</td>" in page
    line = re.search(r"name='say' value='(\w+)'", page)  # without a Core there is no model to read a sentence, so the form stays
    typed = [field.now for form in web.site.said.get(line.group(1))[1] for field in form.fields] if line else re.findall(r"value='([^']*)'", page)
    assert "100000" in typed and "synthetic-b" in typed  # what was typed stays, behind the page's one chat line
    return page


def test_after_the_core_is_lost_no_exported_figure_or_field_is_shown_and_travel_still_compares(tmp_path):
    record = Record("m" + "1" * 24, "finance", "2026-12-01", "Synthetic live groceries", {"amount": "12.00", "currency": "EUR", "kind": "expense"})
    world = MemoryWorld(tmp_path, records={"finance": (InMemoryRecords("finance", [record]), KEY + "fin")})
    core = world.build()
    core.start()
    web = None
    try:
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        world.os.set("finance", "granted")
        assert link.enable("finance", "nonce-core-lost-finance") is not None
        assert "Finance is not connected" not in web.call("GET", "/finance?view=records")
        _compared(web)  # through the Core
        core.close()
        _without_figures(web)
        _compared(web)  # the Core is gone: the comparison runs here
    finally:
        if web is not None:
            web.close()
        world.close()


def test_without_a_core_an_export_on_disk_is_not_shown(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    web = Website(docs, atlas_core_link.CoreLink(None))  # replaced below: this start never had a Core
    try:
        local = atlas_local_records.open_exports(_exports(tmp_path / "plain records"))
        web.site.core_link, web.site.core_fetch, web.site.core_post = None, local.fetch, local.post
        _without_figures(web)
        _compared(web)
    finally:
        web.close()
