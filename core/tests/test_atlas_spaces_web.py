"""PRD-4-00: the local website's home portal, contextual Spaces, connected knowledge and discovery. SYNTHETIC documents, real HTTP on 127.0.0.1."""

from __future__ import annotations

import http.server
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import atlas_spaces_web as spaces_web  # noqa: E402
import atlas_web  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


POSTER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


@pytest.fixture
def site(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "boiler-service-2026.txt").write_text("The synthetic boiler service is booked for March.\nNothing else.", encoding="utf-8")
    (docs / "boiler-warranty.txt").write_text("Synthetic warranty for the boiler runs five years.", encoding="utf-8")
    (docs / "lease-flat.txt").write_text("The synthetic lease ends in June.", encoding="utf-8")
    (docs / "holiday-notes.txt").write_text("<script>alert(1)</script> packing list", encoding="utf-8")
    return atlas_web.Site(docs, save_topics=False)


def test_a_space_gathers_matching_documents_with_their_exact_lines(site):
    spaces_web.add_space(site.docs, "Home", "boiler, lease")
    page = spaces_web.space_view(site, "Home").decode()
    assert "3 documents" in page and "boiler-service-2026.txt" in page and "lease-flat.txt" in page and "holiday-notes.txt" not in page
    assert "line 1: The synthetic boiler service is booked for March." in page


def test_spaces_are_kept_in_the_folder_and_removing_one_keeps_the_documents(site):
    spaces_web.add_space(site.docs, "Home", "boiler")
    assert spaces_web.load_spaces(site.docs) == [{"name": "Home", "words": ["boiler"]}]
    assert spaces_web.remove_space(site.docs, "Home") and spaces_web.load_spaces(site.docs) == []
    assert len(site.files()) == 4
    assert not spaces_web.remove_space(site.docs, "Home")


@pytest.mark.parametrize(("name", "words"), [("", "boiler"), ("Home", ""), ("Home", "a1"), ("<b>", "boiler"), ("Home", " ".join(["word"] * 11))])
def test_a_bad_space_is_refused_with_a_reason(site, name, words):
    with pytest.raises(spaces_web.SpaceError):
        spaces_web.add_space(site.docs, name, words)


def test_a_duplicate_space_name_is_refused(site):
    spaces_web.add_space(site.docs, "Home", "boiler")
    with pytest.raises(spaces_web.SpaceError):
        spaces_web.add_space(site.docs, "home", "lease")


def test_discovery_offers_words_shared_by_several_document_names_not_yet_a_space(site):
    assert spaces_web.suggestions(site.docs, site.files(), []) == [("boiler", 2)]
    assert spaces_web.suggestions(site.docs, site.files(), [{"name": "Home", "words": ["boiler"]}]) == []


def test_the_home_portal_links_every_part_shows_spaces_recent_and_discovery_escaped(site):
    spaces_web.add_space(site.docs, "Home", "boiler")
    page = spaces_web.home_page(site).decode()
    for link in ("href='/'", "href='/photos'", "href='/mail'", "href='/tasks'", "/spaces/view?name=Home"):
        assert link in page
    assert "Home</a>: 2 documents" in page and "Recently added" in page and "4 documents in your folder" in page
    assert "<script>" not in page


def test_the_portal_and_spaces_are_served_only_after_sign_in_and_on_the_local_host(site):
    atlas_web.Handler.site = site
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    cookie = {"Cookie": f"atlas_token={site.token}", "Host": "127.0.0.1"}
    try:
        with pytest.raises(urllib.error.HTTPError) as refused:
            OPENER.open(f"{base}/home", timeout=5)
        assert refused.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as wrong_host:
            OPENER.open(urllib.request.Request(f"{base}/home", headers={**cookie, "Host": "evil.example"}), timeout=5)
        assert wrong_host.value.code == 403
        form = urllib.parse.urlencode({"name": "Home", "words": "boiler lease"}).encode()
        with pytest.raises(urllib.error.HTTPError) as added:
            POSTER.open(urllib.request.Request(f"{base}/spaces/add", data=form, headers=cookie, method="POST"), timeout=5)
        assert added.value.code == 303 and "Space%20added" in added.value.headers["Location"]
        view = OPENER.open(urllib.request.Request(f"{base}/spaces/view?name=Home", headers=cookie), timeout=5).read().decode()
        assert "3 documents" in view
        home = OPENER.open(urllib.request.Request(f"{base}/home", headers=cookie), timeout=5).read().decode()
        assert "Home</a>: 3 documents" in home
    finally:
        server.shutdown()
        server.server_close()
