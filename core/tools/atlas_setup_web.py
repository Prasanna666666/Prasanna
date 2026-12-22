"""The Setup page: the owner types or pastes the documents folder and the photo folder into fields, and Atlas remembers them.

Owner decision (22 Dec 2026): no Terminal prompts for folders. The page checks that each path is an existing folder, then saves
it to the owner's home folder (~/.atlas_docs_folder and ~/.atlas_photos_folder, the same files the Mac launcher reads) and
switches the website to it. The chat's document index is set when the Core starts, so the page says to restart for the chat.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

DOCS_FILE = ".atlas_docs_folder"
PHOTOS_FILE = ".atlas_photos_folder"


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def clean_path(raw: str) -> str:
    """The typed path with surrounding spaces and quotes removed, and ~ expanded. Empty when nothing was typed."""
    text = raw.strip().strip('"').strip("'").strip()
    return str(Path(text).expanduser()) if text else ""


def check_folder(path: str) -> str | None:
    """None when `path` is an existing folder Atlas may use; otherwise the reason it is refused."""
    candidate = Path(path)
    if not candidate.is_absolute():
        return "Type the full path, starting with / (or ~ for your home folder)."
    if candidate == Path("/"):
        return "The whole disk cannot be used. Choose a folder."
    if not candidate.is_dir():
        return f"That folder does not exist: {path}"
    return None


def save_folders(site: Any, form: dict[str, str], home: Path) -> tuple[bool, str]:
    """Check both fields and, when both are fine, remember them and switch the website to them."""
    docs = clean_path(form.get("docs", ""))
    photos = clean_path(form.get("photos", ""))
    problem = check_folder(docs) if docs else "Type the documents folder."
    if problem is None and photos:
        problem = check_folder(photos)
    if problem is not None:
        return False, problem
    (home / DOCS_FILE).write_text(docs, encoding="utf-8")
    (home / PHOTOS_FILE).write_text(photos, encoding="utf-8")  # an empty file means: use the documents folder for photos
    site.docs = Path(docs)
    site.photos = Path(photos) if photos else Path(docs)
    return True, "Saved. The website now uses these folders. Restart Atlas so the chat reads the new documents folder."


def setup_page(site: Any, notice: str = "") -> bytes:
    alert = f"<p role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    body = (
        "<h1>Folders</h1>"
        "<p>Type or paste the full path, or drag the folder into the field. Your files stay on this computer.</p>"
        f"{alert}"
        "<form method='post' action='/setup/save'>"
        "<p><label>Documents folder (statements, reports, documents)<br>"
        f"<input name='docs' size='70' required value='{_e(site.docs)}' placeholder='/Users/you/Documents/Atlas'></label></p>"
        "<p><label>Photo folder (may be on an external drive; leave empty to use the documents folder)<br>"
        f"<input name='photos' size='70' value='{'' if site.photos == site.docs else _e(site.photos)}' placeholder='/Volumes/My HDD/Photos'></label></p>"
        "<p><button type='submit'>Save folders</button></p>"
        "</form>"
    )
    html_page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas folders</title></head><body style='font-family:system-ui;max-width:48rem;margin:2rem auto;padding:0 1rem'>"
        f"{body}<p><a href='/home'>Back to home</a></p></body></html>"
    )
    return html_page.encode()
