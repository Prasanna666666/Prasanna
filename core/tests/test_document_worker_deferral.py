"""Portable parser-process scheduling regressions."""

import sys
import time

import pytest

from atlas_core.document_worker import ExtractionDeferred, _exchange


def test_slow_parser_process_is_reaped_on_foreground_deferral():
    started = time.monotonic()
    with pytest.raises(ExtractionDeferred):
        _exchange([sys.executable, "-c", "import time; time.sleep(8)"], b"synthetic", timeout=10.0, yield_to=lambda: time.monotonic() - started > 0.075)
    assert time.monotonic() - started < 5
