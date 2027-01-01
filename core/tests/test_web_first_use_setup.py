"""UC-L01 / PRD-Q05: first-use consent through the ordinary setup step, and no indexing until the owner asks.

The website's setup step makes the key, starts a real Core child process with the command the launcher uses, and enrols the website.
The owner then turns documents on from the website. Fakes stand in only for the Mac pieces (permissions, anchor, model). Synthetic data."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_core_setup
import core_factory
from test_web_compare_and_filters import Website

pytestmark = pytest.mark.skipif(sys.platform not in ("linux", "darwin"), reason="the child-process hand-off is implemented for Linux and macOS")


def build_config(data_dir: Path, socket_path: Path, bootstrap_code: str | None, options=None):
    """The launcher tests' Core, given the documents folder the command line names (as the installed host does)."""
    config = core_factory.build_config(data_dir, socket_path, bootstrap_code, options)
    config.documents = options.documents
    config.os_permissions.set("documents", "granted")
    return config


def _documents_status(link) -> dict:
    return next(row for row in link.fetch("/v1/index/status")["sources"] if row["source_type"] == "documents")


def test_setup_then_consent_indexes_nothing_until_index_now(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in sys.path if p))
    docs = tmp_path / "My synthetic papers"
    docs.mkdir()
    (docs / "boiler.txt").write_text("The synthetic boiler service costs EUR 80.\n", encoding="utf-8")
    data = tmp_path / "Atlas Core data"
    data.mkdir()
    sock = Path(tempfile.mkdtemp(prefix="atl")) / "run" / "core.sock"  # a socket path has a short length limit
    command = atlas_core_setup.core_command(sys.executable, data, sock, docs)
    command += ["--config-factory", "test_web_first_use_setup:build_config", "--allow-custom-factory"]
    process = atlas_core_setup.setup(command, sock, data / "website.key")
    web = None
    try:
        link = atlas_core_link.connect(sock, data / "website.key")
        web = Website(docs, link)
        assert link.fetch(atlas_core_link.CONSENT_PATH)["grants"] == []  # setup turns nothing on
        settings = web.call("GET", "/settings")
        assert "href='/consent'" in settings
        consent = web.call("GET", "/consent")
        assert "Allow your documents" in consent and "processed on this computer" in consent
        assert "Allow your documents" in consent  # one button for each source that is not on

        assert link.enable("documents", "nonce-first-use-documents") is not None
        assert "your documents: on" in web.call("GET", "/consent")
        time.sleep(3)  # the Core's background rounds run meanwhile
        row = _documents_status(link)
        assert row["indexing_off"] is True and row["indexed"] == 0 and not row["total"]
        assert not (data / "indexing.json").exists()  # no choice was recorded for the owner
        assert "documents: automatic indexing is off" in web.call("GET", "/setup?view=advanced")

        assert link.post("/v1/index/run", {}) is not None  # the owner presses Index now
        for _ in range(300):
            row = _documents_status(link)
            if row.get("indexed") == 1:
                break
            time.sleep(0.1)
        assert row["indexed"] == 1 and "indexing_off" not in row
    finally:
        if web is not None:
            web.close()
        atlas_core_setup._stop(process)
