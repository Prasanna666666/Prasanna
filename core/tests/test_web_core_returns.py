"""SCR-06: the Core is lost and later the same Core returns. Real handler, real Core, the launcher's own key and enrolment, synthetic data only.

The website is never restarted or signed in again: a reload shows Health and Finance live again, under the grants the owner already gave."""

from __future__ import annotations

import sys
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_core_setup
from atlas_client import AtlasClient
from test_app import World
from test_domains import FINANCE, HEALTH
from test_memory import KEY, MemoryWorld
from test_web_compare_and_filters import Website

from atlas_core.records import InMemoryRecords

FIRST_CODE = "first-run-code-0123456789abcdef"
LATER_CODE = "later-start-code-0123456789abcd"  # the launcher makes a new one on every start; it is never used again here
LIVE = {
    "/health": ("Ready. Readings: 1.", "esting heart rate"),
    "/finance": ("Ready", "412.30"),
}


def _live(web: Website) -> None:
    for path, expected in LIVE.items():
        page = web.call("GET", path)
        assert "is not connected" not in page and all(text in page for text in expected), (path, page)


def test_when_the_same_core_returns_a_reload_shows_live_health_and_finance_with_no_new_enrolment_or_grant(tmp_path):
    records = {
        "finance": (InMemoryRecords("finance", FINANCE[:1]), KEY + "fin"),
        "health": (InMemoryRecords("health", HEALTH), KEY + "hea"),
    }
    world = World(tmp_path, durable_clients=True, bootstrap_code=FIRST_CODE)  # enrolment is kept on disk, as installed
    world.extra = {"records": records}
    core = world.build()
    core.start()
    web = None
    try:
        key_path = tmp_path / "website.key"
        atlas_core_setup.write_owner_key(key_path)
        client = partial(AtlasClient, clock=world.clock)  # the test Core's clock
        atlas_core_setup.enrol_once(world.sock, key_path, FIRST_CODE, client)
        link = atlas_core_link.CoreLink(client(str(world.sock), atlas_core_link.load_owner_key(key_path), atlas_core_link.WEBSITE_CLIENT))
        web = Website(world.docs, link)
        for source in ("finance", "health"):
            world.os.set(source, "granted")
            assert link.enable(source, f"nonce-core-returns-{source}") is not None
        _live(web)
        grants = link.fetch(atlas_core_link.CONSENT_PATH)["grants"]

        core.close()
        for path, name in (("/health", "Health"), ("/finance", "Finance")):
            assert f"{name} is not connected" in web.call("GET", path)

        world.bootstrap_code = LATER_CODE
        returned = world.build()  # the same data folder and socket, a new Core process's worth of state
        returned.start()
        _live(web)  # the reload is the only step
        assert link.fetch(atlas_core_link.CONSENT_PATH)["grants"] == grants
    finally:
        if web is not None:
            web.close()
        world.close()


def test_the_consent_page_is_true_about_indexing_files_stay_unindexed_and_records_do_not(tmp_path):
    records = {"finance": (InMemoryRecords("finance", FINANCE[:1]), KEY + "fin")}
    world = MemoryWorld(tmp_path, records=records)
    (world.docs / "note.txt").write_text("Synthetic note.", encoding="utf-8")
    core = world.build()
    core.start()
    web = None
    try:
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        world.enable(core, "documents", "finance", index=False)  # turned on only: no Index now, no watcher saved
        core.tick()
        world.wait_indexed(core, "finance")
        assert core.indexes["finance"].coverage()["total"] > 0
        assert core.indexes["documents"].coverage()["total"] == 0  # not even listed
        page = web.call("GET", "/consent")
        assert "Files, mail and photos: Turning a source on does not index it." in page
        assert "Finance and health records are different: once you turn them on, Atlas indexes them on its own" in page
    finally:
        if web is not None:
            web.close()
        world.close()
