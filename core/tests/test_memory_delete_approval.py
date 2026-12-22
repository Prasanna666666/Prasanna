"""R8-P1-4 (PRD-4-09, PRD 4.4 category 3): irreversible owner memory deletion needs an approval.

Synthetic data only. Memory deletion removes the memory and its version history for good (no undo), so PRD 4.4 category 3 applies:
the route must refuse a delete that carries no approval_id.
"""

from __future__ import annotations

import pytest
from test_memory import MemoryWorld

MARKER = "SYNTHETIC_APPROVAL_MARKER fact about a garden shed"


@pytest.mark.xfail(
    strict=True,
    reason="R8-P1-4: /v1/memory/delete does not require approval_id; the fix needs a memory erase action registered with the Action Gateway (outside this change's files)",
)
def test_memory_delete_without_approval_id_is_refused(tmp_path):
    from test_first_use_workflow import _api

    world = MemoryWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        call = _api(world, core)
        made = call("POST", "/v1/memory/remember", {"text": MARKER}, status=201)
        call("POST", "/v1/memory/delete", {"memory_ids": [made["memory_id"]]}, status=403)
        assert call("POST", "/v1/memory/search", {"query": ""})["items"][0]["memory_id"] == made["memory_id"]
    finally:
        core.close()
