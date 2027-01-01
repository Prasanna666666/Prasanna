"""PRD-Q12: the website shows plain-language outcomes; a stack trace or internal detail never reaches the screen, only a redacted log line."""

from __future__ import annotations

import http.server
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_web  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SECRET = "/private/owner/path/PRIVATE_TOKEN_123"


@pytest.fixture
def served(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    site = atlas_web.Site(docs, save_topics=False)

    import atlas_home_web

    original = atlas_home_web.home_page
    failed_once = []

    def broken(*args, **kwargs):
        if not failed_once:  # fail the first visit only, so the site must keep serving afterwards
            failed_once.append(True)
            raise RuntimeError(f"internal failure reading {SECRET}")
        return original(*args, **kwargs)

    patch = pytest.MonkeyPatch()
    patch.setattr(atlas_home_web, "home_page", broken)  # the home page is the one page every visit renders
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield site, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    patch.undo()


def test_an_internal_failure_shows_a_plain_sentence_and_logs_only_the_error_type(served, capsys):
    site, base = served
    with pytest.raises(urllib.error.HTTPError) as failed:
        OPENER.open(urllib.request.Request(f"{base}/home", headers={"Cookie": f"atlas_token={site.token}", "Host": "127.0.0.1"}), timeout=5)
    body = failed.value.read().decode()
    assert failed.value.code == 500 and body == atlas_web.PLAIN_FAILURE.decode()
    assert "Traceback" not in body and SECRET not in body and "RuntimeError" not in body
    logged = capsys.readouterr().err
    assert "internal error (RuntimeError)" in logged and SECRET not in logged and "Traceback" not in logged


def test_the_site_keeps_serving_after_a_failure(served):
    site, base = served
    headers = {"Cookie": f"atlas_token={site.token}", "Host": "127.0.0.1"}
    with pytest.raises(urllib.error.HTTPError):
        OPENER.open(urllib.request.Request(f"{base}/home", headers=headers), timeout=5)
    assert OPENER.open(urllib.request.Request(f"{base}/home", headers=headers), timeout=5).status == 200


def test_refusals_are_plain_sentences(served):
    _, base = served
    with pytest.raises(urllib.error.HTTPError) as refused:
        OPENER.open(f"{base}/home", timeout=5)
    assert refused.value.read().decode() == "Open the sign-in link printed in the terminal."


@pytest.mark.parametrize("path", ["/chat/stop", "/chat/reply", "/setup/save", "/setup/choose", "/desktop/session"])
def test_an_empty_form_is_refused_not_reported_as_a_failure(served, path):
    site, base = served
    sent = urllib.request.Request(f"{base}{path}", data=b"", headers={"Cookie": f"atlas_token={site.token}", "Host": "127.0.0.1"})
    try:
        status = OPENER.open(sent, timeout=10).status
    except urllib.error.HTTPError as refused:
        status = refused.code
    assert status < 500
