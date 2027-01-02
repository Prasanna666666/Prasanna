"""Clicking a document on the Documents page opens that document, also from a folder inside the documents folder. Synthetic files."""

import types

import atlas_library_web as library


def _site(docs, monkeypatch):
    monkeypatch.setattr(library.chat_web, "_documents_allowed", lambda _link: True)
    return types.SimpleNamespace(docs=docs, core_link=None, folder_unchanged=lambda: True)


def test_a_document_in_a_sub_folder_is_opened_as_itself(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / "2026" / "tax").mkdir(parents=True)
    (docs / "2026" / "tax" / "Return 2025.pdf").write_bytes(b"%PDF-1.4 synthetic")
    body, kind, headers = library.original(_site(docs, monkeypatch), "Return 2025.pdf")
    assert body.startswith(b"%PDF") and kind == "application/pdf" and headers["Content-Disposition"].startswith("inline")


def test_nothing_outside_the_folder_hidden_or_linked_is_opened(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / ".atlas-cache").mkdir(parents=True)
    (tmp_path / "secret.txt").write_text("outside")
    (docs / ".atlas-cache" / "kept.txt").write_text("hidden")
    (docs / "link.txt").symlink_to(tmp_path / "secret.txt")
    (docs / "page.html").write_text("<script></script>")
    site = _site(docs, monkeypatch)
    for name in ("secret.txt", "../secret.txt", "kept.txt", "link.txt", "page.html", "missing.pdf"):
        assert library.original(site, name) is None, name
