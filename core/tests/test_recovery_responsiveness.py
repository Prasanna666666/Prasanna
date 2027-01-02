"""PRD-P02: local verification work has a truthful single-flight progress view."""

from __future__ import annotations

import threading
import time
from http.client import HTTPConnection

import atlas_recovery_web as web
import atlas_web

BOUND_S = 0.5


class HeldCore:
    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()
        self.posts = 0
        self.fetches = 0
        self.stamp = "2026-12-25T16:00:00+00:00"
        self.fail_reply = False

    def fetch(self, path):
        if path != "/v1/backup":
            return None
        self.fetches += 1
        return {
            "destination": "/synthetic-backup",
            "destination_state": "ready",
            "recovery": "integrity_only",
            "latest_verified_at": self.stamp,
            "verified_backups": 1,
            "last_outcome": "backed_up",
            "last_outcome_at": self.stamp,
        }

    def post(self, path, body):
        assert path == "/v1/backup/verify" and body == {}
        self.posts += 1
        self.entered.set()
        assert self.release.wait(10)
        if self.fail_reply:
            return None
        return {"last_outcome": "verified"}


def test_held_verification_returns_acknowledgment_without_duplicate_or_status_read():
    core, job = HeldCore(), web.Verification()
    try:
        started = time.monotonic()
        code, result = web.verify(core, job)
        assert time.monotonic() - started < BOUND_S
        assert code == 202 and b"Verification in progress" in result
        assert core.entered.wait(5)
        reads = core.fetches
        started = time.monotonic()
        result = web.get(core, job)
        assert time.monotonic() - started < BOUND_S and b"No fresh result yet" in result
        assert core.fetches == reads
        assert web.verify(core, job)[0] == 202 and core.posts == 1
    finally:
        core.release.set()
        assert job.wait(5)
    assert b"Verification completed" in web.get(core, job)
    assert core.posts == 1


def test_uncertain_reply_blocks_duplicate_until_a_later_core_operation_is_reported():
    core, job = HeldCore(), web.Verification()
    core.fail_reply = True
    core.release.set()
    assert web.verify(core, job)[0] == 202
    assert job.wait(5)
    page = web.get(core, job)
    assert b"may still be working" in page and b"Verify newest backup" not in page
    assert web.verify(core, job)[0] == 409 and core.posts == 1
    core.stamp = "2026-12-25T16:01:00+00:00"
    page = web.get(core, job)
    assert b"original verification result could not be matched" in page
    assert b"Verify newest backup" in page


def test_actual_owner_handler_remains_responsive_while_verification_is_held(tmp_path):
    """Owner uses the integrated local website routes; all provider state is synthetic."""
    site = atlas_web.Site(tmp_path)
    core = HeldCore()
    site.core_link = core
    handler = type("RecoveryHandler", (atlas_web.Handler,), {"site": site})
    server = atlas_web.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(method, path):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request(method, path, headers={"Cookie": f"{atlas_web.COOKIE}={site.token}"})
            reply = conn.getresponse()
            return reply.status, reply.read()
        finally:
            conn.close()

    try:
        start = time.monotonic()
        code, body = call("POST", web.VERIFY)
        assert time.monotonic() - start < BOUND_S and code == 202 and b"Verification in progress" in body
        assert core.entered.wait(5)
        start = time.monotonic()
        assert call("GET", "/settings")[0] == 200
        assert time.monotonic() - start < BOUND_S
        assert call("GET", web.ROUTE)[0] == 200 and core.posts == 1
        core.release.set()
        assert site.recovery_verification.wait(5)
        assert b"Verification completed" in call("GET", web.ROUTE)[1]
    finally:
        core.release.set()
        site.recovery_verification.wait(5)
        server.shutdown()
        server.server_close()
        site.close()
