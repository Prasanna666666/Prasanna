"""NA-93: the Documents screen lists the owner's indexed document names from the Core with no query.

Synthetic files only. The list carries names and dates, never text, passages or folder paths.
"""

from __future__ import annotations

import re

import pytest
from conftest import KEY
from test_app import World
from test_documents import build, make
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

from atlas_core import contracts
from atlas_core.access import AllowAll
from atlas_core.documents import DocumentIndex
from atlas_core.policy import PermissionRevoked

FIRST = "synthetic note alpha about a garden plan"
SECOND = "synthetic note beta about a school visit"


def test_the_index_lists_names_newest_first_without_text_or_paths(tmp_path):
    index = make(
        tmp_path,
        {"folder/older.txt": FIRST, "newer.txt": SECOND},
        times={"folder/older.txt": 1_700_000_000.0, "newer.txt": 1_800_000_000.0},
    )
    try:
        build(index)
        listed = index.list_documents()
        assert [row["title"] for row in listed] == ["newer.txt", "older.txt"]
        for row in listed:
            assert set(row) == {"source_id", "title", "modified"}
            assert re.fullmatch(r"d[a-f0-9]{24}", row["source_id"])
            assert "/" not in row["title"] and row["modified"].endswith("Z")
        assert FIRST not in repr(listed) and SECOND not in repr(listed) and "folder/" not in repr(listed)
        assert index.list_documents(limit=1) == listed[:1]
    finally:
        index.close()


def test_the_index_refuses_to_list_while_documents_are_not_permitted(tmp_path):
    index = make(tmp_path, {"a.txt": FIRST})
    try:
        build(index)

        class Denied:
            def permitted(self, source_type: str) -> bool:
                return False

        index._access = Denied()
        with pytest.raises(PermissionRevoked):
            index.list_documents()
    finally:
        index.close()


def test_the_core_route_lists_documents_with_no_query(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    (world.docs / "synthetic-plan.txt").write_text(FIRST, encoding="utf-8")
    core = world.build()
    index = core.indexes["documents"]
    try:
        call = _api(world, core)
        key = world.key.public_key().public_bytes_raw()
        import base64

        call(
            "POST",
            "/v1/enrol",
            {"client_id": CLIENT, "role": "owner", "public_key": base64.b64encode(key).decode(), "bootstrap_code": SETUP_CODE},
            status=201,
            signed=False,
        )
        world.enable(core, "documents")
        build(index)
        listing = call("GET", "/v1/library/documents")
        contracts.validate("DocumentList", listing, "1.1")
        titles = [row["title"] for row in listing["documents"]]
        assert "synthetic-plan.txt" in titles and len(titles) == len(set(titles))
        assert FIRST not in repr(listing)
        call("GET", "/v1/library/documents?query=plan", status=400)
        call("POST", "/v1/library/documents", {}, status=405)
        assert call("GET", "/v1/library/documents", signed=False, status=401)["code"] == "unauthenticated"
    finally:
        world.close()


def test_a_list_of_nothing_is_still_a_valid_contract_answer(tmp_path):
    index = DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=AllowAll())
    (tmp_path / "docs").mkdir()
    try:
        build(index)
        contracts.validate("DocumentList", {"documents": index.list_documents()}, "1.1")
    finally:
        index.close()
