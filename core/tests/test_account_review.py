"""MAC-DROP-01: the Apple account-review hold was removed with the Mac app; the frozen route answers not_found."""

from test_domains import DomainWorld
from test_first_use_workflow import _api

REVIEW = "/v1/consent/account-review"


def test_account_review_route_is_not_found_and_sources_stay_governed_by_grants(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        world.enable(core, "notes", "documents")
        assert call("GET", REVIEW, status=404)
        assert call("POST", REVIEW, {"hold": True}, status=404)
        assert core.access.permitted("notes") and core.access.permitted("documents")
    finally:
        world.close()
