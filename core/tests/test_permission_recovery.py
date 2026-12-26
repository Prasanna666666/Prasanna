"""UC-041 ordinary synthetic owner consent recovery (no actual Mac or OS setting changes)."""

from atlas_consent_web import active_sources, page
from atlas_permission_web import desktop_notice, workspace_notice
from test_designation import Env

from atlas_core.access import GRANTED, MISSING, UNKNOWN
from atlas_core.consent import ConsentService
from atlas_core.contracts import validate
from atlas_core.permission_recovery import statuses
from atlas_core.source_watch import SourceWatchers


def _find(state, source):
    return next(row for row in statuses(state) if row.source == source)


def test_normal_owner_system_loss_holds_only_affected_source_and_requires_new_consent(tmp_path):
    env = Env(tmp_path)
    try:
        purged = []
        env.store.register_purge("documents", lambda: purged.append("documents"))
        service = ConsentService(env.store, env.access, {})
        env.os.set("documents", GRANTED)
        env.os.set("mail", GRANTED)
        before = service.enable(["documents", "mail"], env.rid())
        validate("ConsentState", before, "1.1")
        old_grant = next(grant["grant_id"] for grant in before["grants"] if grant["source_type"] == "documents")
        watcher = SourceWatchers(tmp_path, ["documents", "mail"], env.access.permitted, env.clock)
        assert active_sources(before) == {"documents", "mail"} and "your documents: on" in page(before, True)
        assert watcher.due("documents", env.clock()) and watcher.due("mail", env.clock())

        # A normal system permission change is observed by the real Core consent state, no prompt from this page.
        env.os.set("documents", MISSING)
        lost = service.state()
        validate("ConsentState", lost, "1.1")
        doc = _find(lost, "documents")
        assert doc.status == "reset_missing" and not doc.readable
        assert active_sources(lost) == {"mail"} and purged == ["documents"]
        assert not env.access.permitted("documents") and env.access.permitted("mail")
        assert not watcher.due("documents", env.clock()) and watcher.due("mail", env.clock())
        view = page(lost, True)
        assert "previous approval ended" in view and "Reads are unavailable" in view and "Local Mail: on" in view
        assert "your documents: on" not in view and "Allow Documents again" not in view
        assert "Review source access and recovery" in workspace_notice(doc)

        # The platform was restored by the owner; existing receipt must not silently re-enable Atlas.
        env.os.set("documents", GRANTED)
        restored = service.state()
        assert _find(restored, "documents").status == "reset_ready" and not env.access.permitted("documents")
        view = page(restored, True)
        assert view.count("Allow Documents again") == 1 and "owner approval needed" in view
        assert "get_documents" not in view  # restore only through the dedicated existing source-specific approval
        assert "your documents: on" not in view

        reallowed = service.enable(["documents"], env.rid())
        validate("ConsentState", reallowed, "1.1")
        new_grant = next(grant["grant_id"] for grant in reallowed["grants"] if grant["source_type"] == "documents")
        assert new_grant != old_grant and active_sources(reallowed) == {"documents", "mail"}
        assert env.access.permitted("documents") and env.access.permitted("mail")
        assert "your documents: on" in page(reallowed, True) and "Allow Documents again" not in page(reallowed, True)
    finally:
        env.store.close()


def test_unknown_permission_is_unavailable_without_claiming_system_revocation(tmp_path):
    env = Env(tmp_path)
    try:
        env.os.set("documents", GRANTED)
        service = ConsentService(env.store, env.access, {})
        before = service.enable(["documents"], env.rid())
        grant_id = before["grants"][0]["grant_id"]
        env.os.set("documents", UNKNOWN)
        held = service.state()
        assert _find(held, "documents").status == "permission_unknown"
        assert not active_sources(held) and not env.access.permitted("documents")
        assert "approval has not been declared revoked" in page(held, True)
        assert "previous approval ended" not in page(held, True)
        env.os.set("documents", GRANTED)
        ready = service.state()
        assert active_sources(ready) == {"documents"} and ready["grants"][0]["grant_id"] == grant_id
    finally:
        env.store.close()


def test_initial_approval_pending_system_permission_is_not_shown_as_on(tmp_path):
    env = Env(tmp_path)
    try:
        service = ConsentService(env.store, env.access, {})
        env.os.set("documents", MISSING)
        state = service.enable(["documents"], env.rid())
        assert _find(state, "documents").status == "permission_missing"
        assert "System access missing" in page(state, True, "Turned on.")
        assert "Permission choice recorded." in page(state, True, "Turned on.")
        assert "your documents: on" not in page(state, True) and "Turned on." not in page(state, True, "Turned on.")
    finally:
        env.store.close()


def test_absent_or_incomplete_typed_status_never_claims_effective_access():
    grant_only = {"grants": [{"source_type": "documents", "revoked": False}]}
    assert not active_sources(grant_only) and "did not return current permission status" in page(grant_only, True)
    missing = {**grant_only, "sources": []}
    assert not active_sources(missing) and "System access unconfirmed" in page(missing, True)
    repeated = {**grant_only, "sources": [{"source_type": "documents", "os_access": "granted"}] * 2}
    assert not active_sources(repeated)
    assert "/consent/enable" not in page(None, True)


def test_desktop_permission_needed_does_not_claim_confirmed_revocation_or_offer_fake_controls():
    status = desktop_notice({"windows": [], "truncated": False, "error": "permission_needed"})
    assert "permission may be needed" in status and "no windows are shown" in status
    assert "revoked" not in status and "<form" not in status
    assert desktop_notice({"windows": [], "truncated": False, "error": "query_timed_out"}) == ""
