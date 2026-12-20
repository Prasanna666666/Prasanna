"""Atomic private state writes (atlas_core.state_file)."""

import json
from pathlib import Path

from atlas_core.state_file import save_json_state


def test_a_saved_state_is_replaced_atomically_and_leaves_no_temporary_file(tmp_path: Path):
    target = tmp_path / "state.json"
    save_json_state(target, {"b": 2, "a": 1})
    assert json.loads(target.read_text()) == {"a": 1, "b": 2}
    assert target.read_text() == '{"a": 1, "b": 2}'
    save_json_state(target, {"a": 3}, durable=True)
    assert json.loads(target.read_text()) == {"a": 3}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json"]
