from __future__ import annotations

import json

import pytest

from library.gmail_checkpoint import CheckpointConflict, CheckpointError, load_checkpoint, save_checkpoint


def test_checkpoint_stores_only_history_metadata_and_is_private(tmp_path):
    path = tmp_path / "gmail" / "checkpoint.json"
    saved = save_checkpoint(path, "12345")
    assert saved.history_id == "12345"
    assert load_checkpoint(path) == saved
    assert path.stat().st_mode & 0o777 == 0o600
    assert set(json.loads(path.read_text())) == {"history_id", "updated_at"}


def test_checkpoint_requires_compare_and_swap_and_never_regresses(tmp_path):
    path = tmp_path / "checkpoint.json"
    save_checkpoint(path, "100")
    with pytest.raises(CheckpointConflict):
        save_checkpoint(path, "101", expected_previous=None)
    save_checkpoint(path, "101", expected_previous="100")
    with pytest.raises(CheckpointConflict):
        save_checkpoint(path, "99", expected_previous="101")


def test_corrupt_checkpoint_fails_closed(tmp_path):
    path = tmp_path / "checkpoint.json"
    path.write_text('{"history_id":"100","updated_at":"now","message_body":"must not exist"}')
    with pytest.raises(CheckpointError):
        load_checkpoint(path)


def test_invalid_history_cursor_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        save_checkpoint(tmp_path / "checkpoint.json", "not-a-cursor")
