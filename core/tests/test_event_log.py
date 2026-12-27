"""Observability 1: the Core's event log (atlas_core.events, logger "atlas_core.events") has a file sink. Events reach
`<data folder>/core.log` as JSON lines, the file is mode 0600 (also after rotation), and it is capped at 1 MB x 3. Synthetic data only."""

from __future__ import annotations

import json
import logging
import os
import stat

from atlas_core import events
from atlas_core.events import SafeLog, attach_event_log


def _detach(handler: logging.Handler) -> None:
    logging.getLogger("atlas_core.events").removeHandler(handler)
    handler.close()


def test_an_emitted_event_reaches_the_core_log_file_and_the_file_is_private(tmp_path):
    handler = attach_event_log(tmp_path)
    try:
        SafeLog().emit("api.request", "api", events.new_id(), status=200, duration_ms=1.5)
        handler.flush()
        lines = (tmp_path / "core.log").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1 and json.loads(lines[0])["event"] == "api.request" and json.loads(lines[0])["status"] == 200
        assert stat.S_IMODE(os.stat(tmp_path / "core.log").st_mode) == 0o600
    finally:
        _detach(handler)


def test_a_file_that_already_exists_with_wider_permissions_is_narrowed_to_0600(tmp_path):
    path = tmp_path / "core.log"
    path.write_text("", encoding="utf-8")
    os.chmod(path, 0o644)
    handler = attach_event_log(tmp_path)
    try:
        SafeLog().emit("api.request", "api", events.new_id(), status=204)
        handler.flush()
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    finally:
        _detach(handler)


def test_the_log_is_capped_at_one_megabyte_in_three_rotated_files_and_rotated_files_stay_private(tmp_path):
    handler = attach_event_log(tmp_path)
    try:
        assert handler.maxBytes == 1_000_000 and handler.backupCount == 3
        big = "x" * 200_000
        for _ in range(12):
            events.LOGGER.info(big)
        handler.flush()
        assert (tmp_path / "core.log.1").exists()
        assert stat.S_IMODE(os.stat(tmp_path / "core.log.1").st_mode) == 0o600
        assert not (tmp_path / "core.log.4").exists()
    finally:
        _detach(handler)


def test_attaching_twice_does_not_duplicate_the_sink(tmp_path):
    first = attach_event_log(tmp_path)
    second = attach_event_log(tmp_path)
    try:
        assert first is second
        assert events.LOGGER.handlers.count(first) == 1
    finally:
        _detach(first)
