"""Rebuild only explicitly authorised derived data, never originals; resume over restart."""

import json

from conftest import signed
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.storage import GIB

PATH = "/v1/storage/rebuild-index"


def call(world, core, method, path, body=None, *, paired=False):
    key, name = (world.device_key, "phone-device-0001") if paired else (world.key, "client-mac-0001")
    data = b"" if body is None else json.dumps(body).encode()
    response = core.api.handle(Request(method, path, signed(key, method, path, data, world.clock(), client=name, version="1.1"), data))
    return response.status, json.loads(response.body)


def test_owner_can_queue_cache_repair_under_low_space_then_rebuild_after_restart(tmp_path):
    disk = {"free": 900 * GIB}
    world = OpsWorld(tmp_path, disk_usage=lambda _: (1000 * GIB, 1000 * GIB - disk["free"], disk["free"]))
    core = world.build()
    try:
        source = world.docs / "owner-note.txt"
        original = "Source marker purplepumpkin."
        source.write_text(original, encoding="utf-8")
        request = {"source_type": "documents"}
        assert call(world, core, "POST", PATH, request, paired=True)[0] == 403
        assert call(world, core, "POST", PATH, request)[0] == 403
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run()["pending"]:
            pass
        assert list(index.search("documents", "purplepumpkin"))
        disk["free"] = 1 * GIB
        assert call(world, core, "POST", PATH, request) == (200, {"source_type": "documents", "state": "queued"})
        core._index_slice()
        assert index.rebuild_state() == "queued" and list(index.search("documents", "purplepumpkin"))
        assert core.close()
        core = world.build()
        disk["free"] = 900 * GIB
        index = core.indexes["documents"]
        assert index.rebuild_state() == "queued"
        index.begin_cache_rebuild()
        assert index.rebuild_state() == "rebuilding" and index.coverage()["complete"] is False
        assert not list(index.search("documents", "purplepumpkin"))
        for _ in range(10):
            core._index_slice()
            if index.rebuild_state() == "finished":
                break
        assert index.rebuild_state() == "finished"
        assert list(index.search("documents", "purplepumpkin")) and source.read_text(encoding="utf-8") == original
        storage = call(world, core, "GET", "/v1/storage")[1]["index_rebuilds"]
        assert len(storage) == 1 and storage[0]["source_type"] == "documents" and storage[0]["state"] == "finished"
        assert storage[0]["bytes"] > 0
        assert call(world, core, "POST", PATH, request)[1]["state"] == "queued"
        core.designation.withdraw("documents", "withdraw-before-rebuild")
        assert call(world, core, "GET", "/v1/storage")[1]["index_rebuilds"] == []
        assert index.rebuild_state() == "idle"
    finally:
        world.close()


def test_mail_cache_rebuild_does_not_change_messages_and_can_be_restarted_midway(tmp_path):
    from test_mail import INVOICE, make

    index, box = make(tmp_path)
    try:
        index.scan()
        index.run()
        assert list(index.search("mail", "invoice"))
        assert index.request_cache_rebuild() == "queued"
        index.begin_cache_rebuild()
        assert index.rebuild_state() == "rebuilding" and not list(index.search("mail", "invoice"))
        assert box.read(INVOICE["message_id"])["body"] == INVOICE["body"]
        index.close()
        index, _ = make(tmp_path, mailbox=box)
        assert index.rebuild_state() == "rebuilding"
        index.finish_cache_rebuild(index.run()["pending"])
        assert index.rebuild_state() == "finished" and list(index.search("mail", "invoice"))
        assert box.read(INVOICE["message_id"])["body"] == INVOICE["body"]
    finally:
        index.close()
