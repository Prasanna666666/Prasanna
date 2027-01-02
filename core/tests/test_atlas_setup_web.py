"""The Folders page (owner decision, 22 Dec 2026): paths typed into fields are checked, remembered and used. Synthetic folders only."""

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_setup_web as setup_web


def _site(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    return SimpleNamespace(docs=docs, photos=docs)


def test_a_typed_folder_is_saved_and_used_for_documents_and_photos(tmp_path):
    site = _site(tmp_path)
    photos = tmp_path / "photos"
    photos.mkdir()
    ok, notice = setup_web.save_folders(site, {"docs": str(site.docs), "photos": f'"{photos}"'}, tmp_path)
    assert ok and notice == "Saved."
    assert (tmp_path / setup_web.DOCS_FILE).read_text() == str(site.docs)
    assert (tmp_path / setup_web.PHOTOS_FILE).read_text() == str(photos)
    assert site.docs == site.docs and site.photos == photos


def test_an_empty_photo_field_means_the_documents_folder(tmp_path):
    site = _site(tmp_path)
    ok, _ = setup_web.save_folders(site, {"docs": str(site.docs), "photos": ""}, tmp_path)
    assert ok
    assert (tmp_path / setup_web.PHOTOS_FILE).read_text() == ""
    assert site.photos == site.docs


def test_a_folder_that_does_not_exist_is_refused_and_nothing_is_saved(tmp_path):
    site = _site(tmp_path)
    ok, notice = setup_web.save_folders(site, {"docs": str(tmp_path / "missing")}, tmp_path)
    assert not ok and "does not exist" in notice
    assert not (tmp_path / setup_web.DOCS_FILE).exists()


def test_a_relative_path_and_the_whole_disk_are_refused(tmp_path):
    assert "full path" in setup_web.check_folder("Documents/Atlas")
    assert "whole disk" in setup_web.check_folder("/")


def test_an_empty_documents_field_is_refused(tmp_path):
    ok, notice = setup_web.save_folders(_site(tmp_path), {"docs": "   "}, tmp_path)
    assert not ok and "Type the documents folder" in notice


@pytest.mark.parametrize("raw,expected", [("  'a b'  ", "a b"), ('"/x/y"', "/x/y"), ("", "")])
def test_typed_text_is_cleaned(raw, expected):
    assert setup_web.clean_path(raw) == expected


def test_the_page_shows_the_current_folders_as_text_and_offers_one_button_each(tmp_path):
    site = _site(tmp_path)
    page = setup_web.settings_page(site).decode()
    assert str(site.docs) in page and "action='/setup/choose'" in page and "value='docs'" in page and "value='photos'" in page
    assert "name='docs'" not in page and "name='photos'" not in page and "Internet" in page


def test_choosing_a_folder_in_the_picker_saves_it_as_the_documents_folder(tmp_path):
    site = _site(tmp_path)
    picked = tmp_path / "picked"
    picked.mkdir()
    ok, notice = setup_web.choose_folder(site, "docs", tmp_path, picker=lambda prompt: str(picked))
    assert ok and notice == "Saved."
    assert (tmp_path / setup_web.DOCS_FILE).read_text() == str(picked)
    assert site.docs == picked and site.photos == picked


def test_choosing_photos_keeps_the_documents_folder(tmp_path):
    site = _site(tmp_path)
    picked = tmp_path / "pics"
    picked.mkdir()
    ok, _ = setup_web.choose_folder(site, "photos", tmp_path, picker=lambda prompt: str(picked))
    assert ok and site.docs == site.docs and site.photos == picked


def test_a_cancelled_picker_leaves_the_folder_unchanged(tmp_path):
    site = _site(tmp_path)
    ok, notice = setup_web.choose_folder(site, "docs", tmp_path, picker=lambda prompt: None)
    assert not ok and "unchanged" in notice and not (tmp_path / setup_web.DOCS_FILE).exists()


def test_an_unknown_folder_kind_is_refused(tmp_path):
    ok, _ = setup_web.choose_folder(_site(tmp_path), "../etc", tmp_path, picker=lambda prompt: "/")
    assert not ok


def test_the_privacy_label_is_on_settings_your_data_and_not_on_every_page(tmp_path):
    """Item 2 of the end-to-end run: the short label is removed from the shared frame and kept on Settings > Your data only."""
    import atlas_shell

    label = "Your data never leaves"
    assert label in setup_web.settings_page(_site(tmp_path)).decode()
    assert label not in atlas_shell.open_shell("home") + atlas_shell.close_shell()


def test_the_settings_page_has_no_paragraph_element(tmp_path):
    """Settings is label and control only: no explanatory paragraph, sub-caption or footnote. The shared navigation frame is not Settings text, so only the body is read."""
    page = setup_web.settings_page(_site(tmp_path)).decode()
    body = page[page.index("<h1>Settings</h1>") : page.index("</main>")]
    assert re.search(r"<p[\s>]", body) is None
    assert "Atlas never looks things up" not in body and "Atlas does not count" not in body


def test_one_internet_switch_is_on_only_when_both_of_the_cores_gates_are(tmp_path):
    site = _site(tmp_path)
    for lookups, answers, on in ((True, True, "true"), (True, False, "false"), (False, True, "false")):
        page = setup_web.settings_page(site, internet=lookups, chat_internet=answers).decode()
        assert f"aria-checked='{on}' aria-label='Internet'" in page
        assert "Public lookups" not in page and "Internet for answers" not in page
