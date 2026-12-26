"""R14 (reviewer comment 7994730146): the held occasion repair route (POST /v1/occasions/held/repair) and the bank-statement route
(POST /v1/finance/bank-statement) are validated, owner-only, and documented in openapi-1.1.yaml. Synthetic data only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml
from conftest import KEY, World
from test_api import Harness

from atlas_core import contracts, occasions
from atlas_core.api import BANK_STATEMENT_IMPORT, OCCASION_HELD_REPAIR, OCCASION_PATHS
from atlas_core.contracts import ContractError
from atlas_core.memory import MemoryStore
from atlas_core.service import OccasionsAdapter

OPENAPI_11 = yaml.safe_load((Path(contracts.contracts_dir()) / "openapi-1.1.yaml").read_text(encoding="utf-8"))
REPAIR = {"memory_id": "mem-0123456789abcdef", "expected_version": 2, "person": "Sam", "kind": "birthday", "on": "2026-12-02"}


class _RepairPort:
    """The occasion port the route is given. `repair_held` is delegated to occasions.repair_held over the owner-checked store the adapter
    already builds in for_owner(), so the write is checked against the owner at the moment it is made."""

    def __init__(self, adapter: OccasionsAdapter) -> None:
        self._adapter = adapter

    def for_owner(self, current):
        return _RepairPort(self._adapter.for_owner(current))

    def __getattr__(self, name: str):
        return getattr(self._adapter, name)

    def repair_held(self, memory_id, expected_version, person, kind, on, *, yearly=True):
        return occasions.repair_held(self._adapter._memory, memory_id, expected_version, person, kind, on, yearly=yearly)


def _setup(tmp_path):
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    store = MemoryStore(tmp_path / "memory.db", KEY, world.clock)
    owner.api._memory = phone.api._memory = store
    owner.api._occasions = phone.api._occasions = _RepairPort(OccasionsAdapter(store, lambda: world.clock().date()))
    return owner, phone, store


def _held_birthday(store):
    """An occasion record edited by a later correction is held back: its version is 2 after the edit."""
    made = occasions.remember_date(store, "Sam", "birthday", date(2026, 12, 1), yearly=True)
    store.correct(made["memory_id"], made["version"], "Sam's birthday moved to 2 Dec")
    return made


# ---- the repair route ----------------------------------------------------------------------------------------------------------------------------------
def test_the_repair_route_is_one_of_the_owner_occasion_routes_and_needs_api_1_1(tmp_path):
    assert OCCASION_HELD_REPAIR == "/v1/occasions/held/repair" and OCCASION_HELD_REPAIR in OCCASION_PATHS
    owner, phone, store = _setup(tmp_path)
    try:
        assert phone.json("POST", OCCASION_HELD_REPAIR, REPAIR, version="1.1")[0] == 403
        assert owner.json("POST", OCCASION_HELD_REPAIR, REPAIR, version="1.0")[0] == 404
    finally:
        store.close()


def test_a_held_record_is_repaired_in_place_at_the_version_the_owner_read(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        made = _held_birthday(store)
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        held = listed["held"][0]
        assert held["memory_id"] == made["memory_id"]
        status, repaired = owner.json(
            "POST",
            OCCASION_HELD_REPAIR,
            {"memory_id": made["memory_id"], "expected_version": 2, "person": "Sam", "kind": "birthday", "on": "2026-12-02"},
            version="1.1",
        )
        assert status == 201, repaired
        assert repaired["replaces"] == made["memory_id"]
        _, after = owner.json("GET", "/v1/occasions", version="1.1")
        assert after["held"] == [] and after["needs_review"] == 0
        assert repaired["memory_id"] in {row["memory_id"] for row in after["commitments"]}
    finally:
        store.close()


def test_a_repair_at_a_stale_version_is_a_conflict_and_the_held_record_stays_as_it_was(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        made = _held_birthday(store)
        status, body = owner.json("POST", OCCASION_HELD_REPAIR, {**REPAIR, "memory_id": made["memory_id"], "expected_version": 1}, version="1.1")
        assert status == 409 and body["code"] == "conflict"
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert [row["memory_id"] for row in listed["held"]] == [made["memory_id"]]
    finally:
        store.close()


def test_a_repair_of_an_open_or_unknown_record_is_not_found(tmp_path):
    owner, _phone, store = _setup(tmp_path)
    try:
        open_one = occasions.remember_date(store, "Ana", "visit", date(2026, 12, 4), yearly=False)
        assert owner.json("POST", OCCASION_HELD_REPAIR, {**REPAIR, "memory_id": open_one["memory_id"], "expected_version": 1}, version="1.1")[0] == 404
        assert owner.json("POST", OCCASION_HELD_REPAIR, REPAIR, version="1.1")[0] == 404  # an id that is not stored
    finally:
        store.close()


@pytest.mark.parametrize(
    "change",
    [
        {"note": "an unknown field"},  # additionalProperties false
        {"person": None},  # wrong type
        {"expected_version": 0},  # versions start at 1
        {"on": "2026-13-45"},  # not a calendar date
        {"kind": "Birthday!"},  # the kind rule
    ],
)
def test_a_malformed_repair_is_refused_and_nothing_is_changed(tmp_path, change):
    owner, _phone, store = _setup(tmp_path)
    try:
        made = _held_birthday(store)
        body = {**REPAIR, "memory_id": made["memory_id"], **change}
        status, _ = owner.json("POST", OCCASION_HELD_REPAIR, body, version="1.1")
        assert status == 400
        _, listed = owner.json("GET", "/v1/occasions", version="1.1")
        assert [row["memory_id"] for row in listed["held"]] == [made["memory_id"]]
    finally:
        store.close()


@pytest.mark.parametrize("missing", ["memory_id", "expected_version", "person", "kind", "on"])
def test_every_repair_field_is_required(missing):
    body = {k: v for k, v in REPAIR.items() if k != missing}
    with pytest.raises(ContractError):
        contracts.validate("OccasionHeldRepairRequest", body, "1.1")


def test_the_repair_request_schema_accepts_the_five_fields_and_refuses_anything_else():
    contracts.validate("OccasionHeldRepairRequest", REPAIR, "1.1")
    with pytest.raises(ContractError):
        contracts.validate("OccasionHeldRepairRequest", {**REPAIR, "approval_id": "0123456789abcdef"}, "1.1")


# ---- the bank-statement route --------------------------------------------------------------------------------------------------------------------------
BANK = {"format": "csv", "content_base64": "YSxiCjEsMg==", "account": "current-1", "currency": "GBP"}


def test_the_bank_statement_route_is_owner_only_needs_a_configured_import_and_validates_before_it_runs(tmp_path):
    world = World(tmp_path, [])
    owner, phone = Harness(world), Harness(world, owner=False)
    calls: list[object] = []
    assert phone.json("POST", BANK_STATEMENT_IMPORT, BANK, version="1.1")[0] == 403
    assert owner.json("POST", BANK_STATEMENT_IMPORT, BANK, version="1.1")[0] == 404  # no import is configured
    assert owner.json("POST", BANK_STATEMENT_IMPORT, BANK, version="1.0")[0] == 404
    owner.api._bank_statement = lambda body, grant, active: calls.append(body) or {}
    assert owner.json("POST", BANK_STATEMENT_IMPORT, {**BANK, "extra": 1}, version="1.1")[0] == 400
    assert owner.json("POST", BANK_STATEMENT_IMPORT, {**BANK, "currency": "gbp"}, version="1.1")[0] == 400
    assert calls == []  # a refused body never reaches the import


def test_the_bank_statement_request_schema_is_closed():
    contracts.validate("OwnerBankStatementImport", BANK, "1.1")
    with pytest.raises(ContractError):
        contracts.validate("OwnerBankStatementImport", {**BANK, "format": "pdf"}, "1.1")


# ---- openapi-1.1.yaml documents both routes ------------------------------------------------------------------------------------------------------------
def _operation(path: str, method: str = "post") -> dict:
    return OPENAPI_11["paths"][path][method]


def test_openapi_documents_the_repair_route_with_its_request_and_response_types():
    op = _operation(OCCASION_HELD_REPAIR)
    assert op["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("#/$defs/OccasionHeldRepairRequest")
    assert op["responses"]["201"]["content"]["application/json"]["schema"]["$ref"].endswith("#/$defs/OccasionRescheduled")
    assert "served by the Core" in op["x-atlas-status"]


def test_openapi_documents_the_bank_statement_route_with_its_request_and_response_types():
    op = _operation(BANK_STATEMENT_IMPORT)
    assert op["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("#/$defs/OwnerBankStatementImport")
    assert op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("#/$defs/OwnerBankStatementReceipt")
    assert "served by the Core" in op["x-atlas-status"]
