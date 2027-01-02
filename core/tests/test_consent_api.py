"""API 1.1 consent and index-status routes, served by a whole Core: owner-only, replay-protected, audited, and a withdrawal purges what was derived."""

from __future__ import annotations

import json
import sys
import threading
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_app import World, atlas_client

from atlas_core import contracts
from atlas_core.api import Request
from atlas_core.identity import sign_request

pytestmark = pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="peer credentials are implemented for Linux and macOS only")
OWNER = "owner-mac-0001"


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, deep=True)  # Research mode can be selected only while a deep-tier model is imported and verified
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER, w.owner_key.public_key(), owner=True)
    yield w
    w.close()


def owner(w: World, **kw) -> atlas_client.AtlasClient:
    return atlas_client.AtlasClient(str(w.sock), w.owner_key, OWNER, clock=w.clock, **kw)


def call(core, w, key, client, method, target, body=b"", version="1.1"):
    headers = sign_request(key, client, method, target, body, w.clock(), version=version)
    return core.api.handle(Request(method, target, headers, body))


def test_only_an_enrolled_owner_client_may_read_or_change_consent_and_any_client_may_read_index_counts(world):
    core = world.build()
    core.start()
    plain = world.client()  # enrolled, but not an owner client
    for action in (plain.consent, lambda: plain.enable(["documents"]), lambda: plain.withdraw("grant-0000001")):
        with pytest.raises(atlas_client.ClientError) as e:
            action()
        assert e.value.code == "forbidden"
    assert plain.index_status()["state"] in ("idle", "building") and core.designation.latest_grants(["documents"]) == []
    assert owner(world).consent() == {
        "grants": [],
        "sources": [{"source_type": s, "os_access": "unknown"} for s in core.designation.designable()],
        "explanation": {"local_processing": "on_device", "internet_use": "only_when_asked", "source_access": "per_source_grant"},
    }


def test_a_1_0_request_cannot_reach_these_routes(world):
    core = world.build()
    for method, target in (("GET", "/v1/consent"), ("POST", "/v1/consent"), ("DELETE", "/v1/consent/grant-0000001"), ("GET", "/v1/index/status")):
        assert call(core, world, world.owner_key, OWNER, method, target, b'{"sources":["documents"]}' if method == "POST" else b"", version="1.0").status == 404
    assert core.designation.latest_grants(["documents"]) == []


def test_get_started_enables_a_source_the_core_indexes_it_and_status_reports_counts_only(world):
    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    state = owner(world).enable(["documents"])
    core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
    contracts.validate("ConsentState", state, "1.1")
    assert [g["source_type"] for g in state["grants"]] == ["documents"] and state["grants"][0]["revoked"] is False
    world.wait_indexed(core)
    status = owner(world).index_status()
    contracts.validate("IndexStatus", status, "1.1")
    from atlas_core.documents import iso_utc

    newest = iso_utc(max(p.stat().st_mtime for p in world.docs.rglob("*") if p.is_file()))
    assert status["state"] == "idle" and status["indexed"] == status["total"] > 0 and status["newest_indexed"] == newest  # UC-L26: the newest item's own time
    assert "1250.50" not in json.dumps(status) and "invoice" not in json.dumps(status)
    owner(world).withdraw(state["grants"][0]["grant_id"])
    assert owner(world).index_status()["newest_indexed"] is None  # a withdrawn source contributes nothing, not even a timestamp


def test_a_replayed_request_changes_nothing(world):
    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    body = json.dumps({"sources": ["documents"]}).encode()
    headers = sign_request(world.owner_key, OWNER, "POST", "/v1/consent", body, world.clock(), version="1.1")
    assert core.api.handle(Request("POST", "/v1/consent", headers, body)).status == 201
    assert core.api.handle(Request("POST", "/v1/consent", headers, body)).status == 401  # the same signed request: refused by the identity layer
    with pytest.raises(Exception) as e:  # and the store itself refuses a reused request id
        core.consent.enable(["documents"], "n-owner-mac-0001-" + headers["x-atlas-nonce"])
    assert getattr(e.value, "code", "") == "conflict"
    assert (
        len([r for r in core.designation.audit_log() if r["from_state"] == "not_configured" and r["to_state"] == "enabled"]) == 1
    )  # enabled once (the worker may also audit having seen the OS permission)


def test_withdrawing_a_grant_purges_the_index_and_what_tasks_derived_and_a_second_withdrawal_is_not_found(world):
    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    admin = owner(world)
    grant = admin.enable(["documents"])["grants"][0]["grant_id"]
    core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
    world.wait_indexed(core)
    answer_client = world.client()
    task = answer_client.ask(*world.question("en-total"))
    answer_client.result(task)
    after = admin.withdraw(grant)
    assert after["grants"][0]["revoked"] is True and core.indexes["documents"].coverage()["total"] == 0
    assert core.tasks.answer(task)["citations"] == []
    with pytest.raises(atlas_client.ClientError) as e:
        admin.withdraw(grant)
    assert e.value.code == "not_found"
    with pytest.raises(atlas_client.ClientError) as e:
        admin.withdraw("grant-unknown-1")
    assert e.value.code == "not_found"


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"[]",
        b'{"sources":[]}',
        b'{"sources":["documents","documents"]}',
        b'{"sources":["finance"]}',
        b'{"sources":["health"]}',
        b'{"sources":["mail_attachment"]}',
        b'{"sources":["nope"]}',
        b'{"sources":["documents"],"x":1}',
        b'{"sources":[1]}',
    ],
)
def test_a_malformed_or_undesignable_choice_changes_nothing(world, body):
    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    response = call(core, world, world.owner_key, OWNER, "POST", "/v1/consent", body)
    assert response.status == 400 and json.loads(response.body)["code"] == "invalid_request"
    assert core.designation.latest_grants(core.designation.designable()) == [] and core.designation.audit_log() == []


def test_a_revoked_owner_client_loses_the_power_to_change_consent(world):
    core = world.build()
    core.start()
    world.clients.revoke(OWNER)
    with pytest.raises(atlas_client.ClientError) as e:
        owner(world).consent()
    assert e.value.code == "forbidden"


def test_the_response_carries_the_version_echo_and_unsigned_calls_are_refused(world):
    core = world.build()
    core.start()
    ok = call(core, world, world.owner_key, OWNER, "GET", "/v1/consent")
    assert ok.status == 200 and ok.headers["x-atlas-api-version"] == "1.1"
    assert core.api.handle(Request("GET", "/v1/consent", {"x-atlas-api-version": "1.1"}, b"")).status == 401


def test_delete_is_refused_everywhere_except_on_a_consent_grant(world):
    core = world.build()
    core.start()
    for target in ("/v1/tasks/aaaaaaaa", "/v1/tasks", "/v1/consent", "/v1/index/status", "/v1/version"):
        refused = (405,) if target == "/v1/index/status" else (400, 404, 405)  # a wrong method on a route that exists answers 405 (API 1.1)
        assert call(core, world, world.owner_key, OWNER, "DELETE", target, version="1.1" if target != "/v1/version" else "1.0").status in refused, target


# ---- the owner's model mode (G-020: the deep tier only when the owner selects Research) ----------------------------------------------------------------------------------------
def test_only_an_owner_client_selects_the_model_mode_it_starts_as_default_and_the_gateway_follows_it(world):
    core = world.build()
    core.start()
    admin, plain = owner(world), world.client()
    assert admin.mode() == "default" and core.gateway._signals().mode == "default"
    assert admin.set_mode("research") == "research" and admin.mode() == "research" and core.gateway._signals().mode == "research"
    for action in (plain.mode, lambda: plain.set_mode("research")):
        with pytest.raises(atlas_client.ClientError) as e:
            action()
        assert e.value.code == "forbidden"
    assert admin.set_mode("default") == "default" and core.gateway._signals().mode == "default"


@pytest.mark.parametrize("payload", [b"", b"{", b"[]", b'{"mode":"turbo"}', b'{"mode":1}', b'{"mode":"research","x":1}', b"{}"])
def test_a_bad_mode_request_changes_nothing(world, payload):
    core = world.build()
    core.start()
    assert call(core, world, world.owner_key, OWNER, "POST", "/v1/mode", payload).status == 400
    assert core.mode.get() == "default"


def test_the_mode_is_a_1_1_route_and_resets_to_default_when_the_core_restarts(world):
    core = world.build()
    core.start()
    assert call(core, world, world.owner_key, OWNER, "GET", "/v1/mode", version="1.0").status == 404
    owner(world).set_mode("research")
    core.close()
    again = world.build()
    again.start()
    assert owner(world).mode() == "default"  # the deep tier is never on after a restart by accident


class _Index:
    def __init__(self, newest_ts):
        self.newest_ts = newest_ts

    def coverage(self):
        return {"searched": 1, "total": 1, "pending": 0, "scan_complete": True, "paused": None, "failed_reasons": {}, "newest_ts": self.newest_ts}


class _Access:
    """Permitted per source; `withdraw_after_read` withdraws a source between its first check and the re-check after its coverage was read."""

    def __init__(self, withdraw_after_read=()):
        self.checks, self.withdraw = {}, set(withdraw_after_read)

    def grant_id(self, source_type):
        self.checks[source_type] = self.checks.get(source_type, 0) + 1
        if source_type in self.withdraw and self.checks[source_type] > 1:
            return None
        return source_type

    def retain_granted(self, observed):
        return {source for source, grant in observed.items() if self.grant_id(source) == grant}


def test_newest_indexed_compares_times_as_numbers_and_never_reports_a_source_withdrawn_while_it_was_read():
    """UC-L26 (review 6097009203): within one UTC second a whole-second time and a later fractional one are ordered by value, not by their text;
    and a source withdrawn while its coverage was being read contributes nothing (no count, no timestamp)."""
    from atlas_core.consent import ConsentService
    from atlas_core.documents import iso_utc

    whole, later = 1_790_000_000.0, 1_790_000_000.25  # the same second: "...:20Z" sorts after "...:20.250000Z" as text
    assert iso_utc(whole) > iso_utc(later)  # the trap the string comparison fell into
    both = ConsentService(None, _Access(), {"documents": _Index(later), "mail": _Index(whole)}).index_status()
    assert both["newest_indexed"] == iso_utc(later) and both["indexed"] == 2
    raced = ConsentService(None, _Access(withdraw_after_read={"documents"}), {"documents": _Index(later), "mail": _Index(whole)}).index_status()
    assert raced["newest_indexed"] == iso_utc(whole) and raced["indexed"] == 1 and raced["total"] == 1


def test_a_source_withdrawn_while_a_later_source_is_read_is_left_out_of_the_signed_index_status(tmp_path):
    """UC-L26 (review 6097249161): over the signed API, Documents is admitted and read first; while Mail's coverage is being read the owner
    withdraws Documents. The response is built at one final authorization boundary, so it carries Mail's counts, failures and timestamp only."""
    w = World(tmp_path, mail=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER, w.owner_key.public_key(), owner=True)
    try:
        core = w.build()
        core.start()
        w.os.set("documents", "granted")
        w.os.set("mail", "granted")
        owner(w).enable(["documents", "mail"])
        core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
        w.wait_indexed(core, "documents")
        w.wait_indexed(core, "mail")
        alone = core.indexes["mail"].coverage()
        mail_cov, real = core.indexes["mail"], core.indexes["mail"].coverage

        once = threading.Lock()

        def mail_coverage_while_documents_is_withdrawn():
            if once.acquire(blocking=False):  # background work reads coverage too; the owner withdraws once
                core.designation.withdraw("documents", "withdraw-during-read")
            return real()

        mail_cov.coverage = mail_coverage_while_documents_is_withdrawn
        status = owner(w).index_status()
        contracts.validate("IndexStatus", status, "1.1")
        from atlas_core.documents import iso_utc

        assert (status["indexed"], status["total"]) == (alone["searched"], alone["total"])
        assert status["newest_indexed"] == iso_utc(alone["newest_ts"]) and status["failed"] == []
    finally:
        w.close()


@pytest.mark.parametrize("regrant", [False, True])
def test_signed_index_status_discards_a_grant_changed_during_the_final_permission_checks(tmp_path, monkeypatch, regrant):
    w = World(tmp_path, mail=True)
    w.owner_key = Ed25519PrivateKey.generate()
    w.clients.register(OWNER, w.owner_key.public_key(), owner=True)
    try:
        core = w.build()
        core.start()
        w.enable(core, "documents", "mail")
        w.wait_indexed(core, "documents")
        w.wait_indexed(core, "mail")
        original_grant = core.access.grant_id("documents")
        mail_total = core.indexes["mail"].coverage()["total"]
        request = threading.local()
        checks: list[str] = []
        original_status, original_permission = core.consent.index_status, w.os.current

        def signed_status():
            request.checking = True
            try:
                return original_status()
            finally:
                request.checking = False

        def permission(source_type):
            if getattr(request, "checking", False):
                checks.append(source_type)
                if source_type == "mail" and checks.count("mail") == 2:
                    assert core.designation.withdraw("documents", "withdraw-final-pass")
                    if regrant:
                        w.enable(core, "documents", index=False)  # a regrant only; no permission check added by an opt-in
            return original_permission(source_type)

        monkeypatch.setattr(core.consent, "index_status", signed_status)
        monkeypatch.setattr(w.os, "current", permission)
        status = owner(w).index_status()
        assert checks == ["documents", "mail", "documents", "mail"]
        assert [row["source_type"] for row in status["sources"]] == ["mail"]
        assert status["total"] == mail_total
        fresh_grant = core.access.grant_id("documents")
        assert fresh_grant != original_grant
        assert (fresh_grant is not None) == regrant
    finally:
        w.close()


def test_the_signed_index_status_says_when_new_items_are_paused_because_the_disk_is_nearly_full(world):
    """S4-X05: the owner is told, not just shown "building": with the disk nearly full the index stops taking in new items and the signed status
    says `paused: disk_pressure` (validated against the 1.1 contract); with space again it resumes and the pause is gone."""
    from atlas_core.documents import MIN_FREE_BYTES

    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    owner(world).enable(["documents"])
    core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
    world.wait_indexed(core)
    index = core.indexes["documents"]
    assert owner(world).index_status()["paused"] is None
    assert index.coverage()["pending"] == 0
    index.free_bytes = lambda: MIN_FREE_BYTES - 1
    assert index.run(5)["paused"] == "disk_pressure"
    status = owner(world).index_status()
    contracts.validate("IndexStatus", status, "1.1")
    assert status["paused"] == "disk_pressure" and status["state"] == "building"
    index.free_bytes = lambda: MIN_FREE_BYTES * 10
    index.run(5)
    resumed = owner(world).index_status()
    assert resumed["paused"] is None
    contracts.validate("IndexStatus", resumed, "1.1")


def _wait_judged(core, source_type="documents"):
    for _ in range(400):
        report = core.indexes[source_type].coverage()
        if report["scan_complete"] and report["pending"] == 0:
            return report
        time.sleep(0.02)
    raise AssertionError("indexing did not finish")


def test_the_owner_sees_each_file_that_could_not_be_read_with_its_reason_code_and_no_name_or_content(world):
    """UC-L04/UC-L06: a signed 1.1 route lists the files a permitted source could not read (opaque id, format, reason code, size, time), validated against the
    contract; no file name and no content is in it; a non-owner client is refused; the index status counts an encrypted file as `encrypted`."""
    from synthetic_files import encrypted_pdf

    (world.docs / "private-name-sentinel-6620.pdf").write_bytes(encrypted_pdf([["Secret PDFPAGE-SENTINEL-4417"]]))
    (world.docs / "broken.docx").write_bytes(b"not a zip at all")
    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    owner(world).enable(["documents"])
    core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
    _wait_judged(core)
    listing = owner(world).unreadable_files()
    contracts.validate("UnreadableFiles", listing, "1.1")
    assert sorted((f["source_type"], f["format"], f["reason_code"]) for f in listing["files"]) == [
        ("documents", "docx", "corrupt"),
        ("documents", "pdf", "encrypted"),
    ]
    assert listing["truncated"] is False
    text = json.dumps(listing)
    assert "private-name-sentinel-6620" not in text and "PDFPAGE-SENTINEL-4417" not in text and "broken" not in text
    status = owner(world).index_status()
    contracts.validate("IndexStatus", status, "1.1")
    assert {"reason_code": "encrypted", "count": 1} in status["failed"] and status["state"] == "needs_attention"
    with pytest.raises(atlas_client.ClientError) as e:
        world.client().unreadable_files()
    assert e.value.code == "forbidden"
    assert call(core, world, world.owner_key, OWNER, "GET", "/v1/index/unreadable", version="1.0").status == 404
    owner(world).withdraw(owner(world).consent()["grants"][0]["grant_id"])
    assert owner(world).unreadable_files() == {"files": [], "truncated": False}  # a withdrawn source is not described


def test_identifying_one_unreadable_file_requires_the_owner_and_current_documents_access(world, monkeypatch):
    (world.docs / "archive").mkdir()
    (world.docs / "archive" / "sample.docx").write_bytes(b"not an Office document")
    (world.docs / "sample.docx").write_bytes(b"not an Office document")
    core = world.build()
    core.start()
    world.os.set("documents", "granted")
    client = owner(world)
    client.enable(["documents"])
    core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
    _wait_judged(core)
    files = client.unreadable_files()["files"]
    assert len(files) == 2 and {f["reason_code"] for f in files} == {"corrupt"}
    assert "sample.docx" not in json.dumps(files)
    paths = []
    for item in files:
        file_id = item["file_id"]
        route = f"/v1/index/unreadable/{file_id}"
        identity = client._json("GET", route)
        contracts.validate("UnreadableFileIdentity", identity, "1.1")
        assert identity["file_id"] == file_id
        paths.append(identity["relative_path"])
        with pytest.raises(atlas_client.ClientError) as refused:
            world.client()._json("GET", route)
        assert refused.value.code == "forbidden"
    assert set(paths) == {"archive/sample.docx", "sample.docx"}
    assert call(core, world, world.owner_key, OWNER, "GET", route, version="1.0").status == 404
    index = core.indexes["documents"]
    original = index.unreadable_path

    def withdraw_after_lookup(target):
        value = original(target)
        assert value in paths
        core.designation.withdraw("documents", "test-withdraw-during-identify")
        return value

    monkeypatch.setattr(index, "unreadable_path", withdraw_after_lookup)
    with pytest.raises(atlas_client.ClientError) as withdrawn:
        client._json("GET", route)
    assert withdrawn.value.code == "not_found"
    with pytest.raises(atlas_client.ClientError) as gone:
        client._json("GET", route)
    assert gone.value.code == "not_found"


@pytest.mark.parametrize("identify", [False, True], ids=["list", "identify"])
def test_unreadable_details_cannot_cross_a_replaced_documents_grant(world, monkeypatch, identify):
    (world.docs / "broken.docx").write_bytes(b"not an Office document")
    core = world.build()
    core.start()
    world.enable(core, "documents")
    _wait_judged(core)
    client = owner(world)
    (item,) = client.unreadable_files()["files"]
    file_id = item["file_id"]
    index = core.indexes["documents"]
    previous_grant = core.access.grant_id("documents")
    lookup = "unreadable_path" if identify else "unreadable"
    original = getattr(index, lookup)

    def replace_grant_after_read(*args):
        result = original(*args)
        if identify:
            assert result == "broken.docx"
        else:
            assert [row["file_id"] for row in result[0]] == [file_id]
        assert core.designation.withdraw("documents", "withdraw-before-triage-delivery")
        world.enable(core, "documents")
        return result

    monkeypatch.setattr(index, lookup, replace_grant_after_read)
    if identify:
        with pytest.raises(atlas_client.ClientError) as refused:
            client._json("GET", f"/v1/index/unreadable/{file_id}")
        assert refused.value.code == "not_found"
    else:
        assert client.unreadable_files() == {"files": [], "truncated": False}
    fresh = core.access.grant_id("documents")
    assert fresh is not None and fresh != previous_grant


def test_unsupported_format_never_appears_up_to_date_and_owner_can_identify_the_file(world):
    """Signed handler with an actual encrypted index over a synthetic unsupported file."""
    hidden_name = "unreadable-name-sentinel.atlas-example"
    target = world.docs / hidden_name
    target.write_bytes(b"Unsupported-content-sentinel")
    core = world.build()
    world.os.set("documents", "granted")

    def get(path, key=world.owner_key, client=OWNER):
        response = call(core, world, key, client, "GET", path)
        return response.status, json.loads(response.body)

    assert call(core, world, world.owner_key, OWNER, "POST", "/v1/consent", b'{"sources":["documents"]}').status == 201
    core.consent.request_index_run()  # PRD-Q05: the owner's explicit "Index now" opt-in
    index = core.indexes["documents"]
    index.scan()
    while index.run(20)["pending"]:
        pass

    status, summary = get("/v1/index/status")
    assert status == 200 and summary["state"] == "needs_attention"
    contracts.validate("IndexStatus", summary, "1.1")
    assert summary["total"] == summary["indexed"] + 1 and summary["sources"][0]["state"] == "needs_attention"
    assert summary["failed"] == [{"reason_code": "unsupported_format", "count": 1}]
    assert index.coverage()["complete"] is False
    assert hidden_name not in json.dumps(summary)

    status, files = get("/v1/index/unreadable")
    assert status == 200 and files["truncated"] is False and hidden_name not in json.dumps(files)
    contracts.validate("UnreadableFiles", files, "1.1")
    (item,) = files["files"]
    assert item["reason_code"] == "unsupported_format"
    identify = "/v1/index/unreadable/" + item["file_id"]
    assert get(identify, world.key, "client-mac-0001")[0] == 403
    assert get(identify) == (200, {"file_id": item["file_id"], "relative_path": hidden_name})
    assert index.search("documents", "Unsupported-content-sentinel") == []

    search = json.dumps({"query": "Unsupported-content-sentinel", "scope": ["documents"]}).encode()
    response = call(core, world, world.owner_key, OWNER, "POST", "/v1/library/search", search)
    assert response.status == 200
    view = json.loads(response.body)
    contracts.validate("LibraryResult", view, "1.1")
    assert view["state"] == "partial_no_results" and view["results"] == []
    assert view["coverage"] == [{"source_type": "documents", "total": summary["total"], "searched": summary["indexed"], "complete": False}]

    target.unlink()
    index.scan()
    assert get(identify)[0] == 404
    assert get("/v1/index/status")[1]["state"] == "idle"
    assert get("/v1/index/unreadable") == (200, {"files": [], "truncated": False})


def test_owner_can_retry_only_one_transient_extraction_failure_without_reading_inline(world, monkeypatch):
    from atlas_core.documents import ExtractionError

    core = world.build()
    core.config.disk_usage = lambda path: (500 << 30, 50 << 30, 450 << 30)
    (world.docs / "transient.txt").write_text("Local synthetic retry fixture.", encoding="utf-8")
    index = next(iter(core.indexes.values()))
    real_read = index.scanner.read
    attempted = []

    def interrupted(path):
        if path == "transient.txt":
            attempted.append(path)
            raise ExtractionError("timeout")
        return real_read(path)

    monkeypatch.setattr(index.scanner, "read", interrupted)
    world.enable(core, "documents")
    core.tick()
    failure = next(row for row in core.consent.unreadable_files()["files"] if row["reason_code"] == "timeout")
    route = "/v1/index/unreadable/retry"
    body = json.dumps({"file_id": failure["file_id"]}).encode()
    assert call(core, world, world.key, "client-mac-0001", "POST", route, body).status == 403
    reply = call(core, world, world.owner_key, OWNER, "POST", route, body)
    assert reply.status == 200 and json.loads(reply.body) == {"file_id": failure["file_id"], "state": "queued"}
    assert attempted == ["transient.txt"]
    assert call(core, world, world.owner_key, OWNER, "POST", route, body).status == 404
    monkeypatch.setattr(index.scanner, "read", real_read)
    core.tick()
    assert index.coverage()["failed"] == 0
    assert (world.docs / "transient.txt").read_text() == "Local synthetic retry fixture."


def test_signed_mail_failure_triage_lists_only_opaque_metadata_and_disappears_on_withdrawal(world):
    from test_app import MAIL_MESSAGE

    from atlas_core.mail import InMemoryMailbox, source_id_for

    message = {**MAIL_MESSAGE, "body": "PRIVATE-SYNTHETIC-BODY " * 60_000, "attachments": ["PRIVATE-SYNTHETIC-ATTACHMENT"]}
    world.mailbox = InMemoryMailbox([message])
    core = world.build()
    world.enable(core, "mail")
    index = core.indexes["mail"]
    index.scan()
    assert index.run(20)["failed"] == 1
    route = "/v1/index/unreadable"
    response = call(core, world, world.owner_key, OWNER, "GET", route)
    assert response.status == 200
    data = json.loads(response.body)
    contracts.validate("UnreadableFiles", data, "1.1")
    (row,) = data["files"]
    assert row == {
        "source_type": "mail",
        "format": "message",
        "file_id": source_id_for(message["message_id"]),
        "size_bytes": None,
        "modified": None,
        "reason_code": "too_large",
        "message_date": message["date"].replace("+00:00", "Z"),
    }
    assert message["message_id"] not in json.dumps(data) and "PRIVATE-SYNTHETIC-" not in json.dumps(data)
    assert world.mailbox.attachment_reads == 0
    assert call(core, world, world.key, "client-mac-0001", "GET", route).status == 403
    assert call(core, world, world.owner_key, OWNER, "GET", route + "/" + row["file_id"]).status == 404
    core.designation.withdraw("mail", "withdraw-synthetic-mail-failure")
    response = call(core, world, world.owner_key, OWNER, "GET", route)
    assert json.loads(response.body) == {"files": [], "truncated": False}


def test_signed_unreadable_combines_newest_sources_without_exceeding_shared_bound(world, monkeypatch):
    from atlas_core.mail import InMemoryMailbox

    world.mailbox = InMemoryMailbox([])
    core = world.build()
    world.enable(core, "documents", "mail")
    docs = [
        {"file_id": f"d{n:024x}", "format": "other", "reason_code": "unsupported_format", "size_bytes": 1, "modified": "2026-03-01T10:00:00Z"}
        for n in range(120)
    ]
    broken = [
        {
            "file_id": f"m{n:024x}",
            "format": "message",
            "reason_code": "corrupt",
            "size_bytes": None,
            "modified": None,
            "message_date": "2026-03-01T10:00:00.500000Z",
        }
        for n in range(120)
    ]
    monkeypatch.setattr(core.indexes["documents"], "unreadable", lambda: (docs, False))
    monkeypatch.setattr(core.indexes["mail"], "unreadable", lambda: (broken, False))
    response = call(core, world, world.owner_key, OWNER, "GET", "/v1/index/unreadable")
    assert response.status == 200
    view = json.loads(response.body)
    assert view["truncated"] is True and len(view["files"]) == 200
    assert [r["source_type"] for r in view["files"]] == ["mail"] * 120 + ["documents"] * 80


def test_fetch_is_owner_only_and_returns_the_sources_and_their_coverage(world):
    core = world.build()
    core.start()
    plain = world.client()
    with pytest.raises(atlas_client.ClientError) as e:
        plain.fetch("lease")
    assert e.value.code == "forbidden"
    reply = owner(world).fetch("lease")
    assert reply["state"] == "ok" and isinstance(reply["results"], list) and isinstance(reply["coverage"], list)
    assert owner(world).fetch("   ") == {"state": "empty_query", "results": [], "coverage": []}
