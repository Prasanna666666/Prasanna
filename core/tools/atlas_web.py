"""Atlas, local website. Search your own documents with exact excerpts and page locators. No AI model is used: results are the passages that match.

Serves on 127.0.0.1 only. Sign-in is a random token printed at start; open the printed link once and the browser keeps it in a cookie.
Your documents stay in a folder on this machine (default ./atlas-docs); the search reads the files each time and keeps no index of documents (photo data is saved only in `.atlas-cache/` inside the documents folder, sealed with a key from the Mac's Keychain, and `--no-index` turns that off).
Run from the repository root:  python3 core/tools/atlas_web.py [--docs FOLDER] [--save-topics]
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import email
import hmac
import html
import json
import os
import re
import secrets
import signal
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, date, datetime
from email.policy import default as email_default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from atlas_shell import FAVICON, FAVICON_LINK, FAVICON_PATH, close_shell, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_apple_web as apple_web  # noqa: E402
import atlas_attach_web as attach_web  # noqa: E402
import atlas_attachment_web  # noqa: E402
import atlas_briefing_web  # noqa: E402
import atlas_cache_box  # noqa: E402
import atlas_calendar_web as calendar_web  # noqa: E402
import atlas_chat_web as chat_web  # noqa: E402
import atlas_compare_web as compare_web  # noqa: E402
import atlas_connections_web as connections_web  # noqa: E402
import atlas_consent_web as consent_web  # noqa: E402
import atlas_core_link  # noqa: E402
import atlas_desktop_web  # noqa: E402
import atlas_emergency_web  # noqa: E402
import atlas_finance_review_web as finance_review_web  # noqa: E402
import atlas_finance_web as finance_web  # noqa: E402
import atlas_goal_web  # noqa: E402
import atlas_goals_web  # noqa: E402
import atlas_health_dossier_web as health_dossier_web  # noqa: E402
import atlas_health_history_web as health_history_web  # noqa: E402
import atlas_health_web as health_web  # noqa: E402
import atlas_home_keep  # noqa: E402
import atlas_home_web as home_web  # noqa: E402
import atlas_host_plan  # noqa: E402
import atlas_host_web  # noqa: E402
import atlas_household_web  # noqa: E402
import atlas_independent_web  # noqa: E402
import atlas_letter_web  # noqa: E402
import atlas_library_web  # noqa: E402
import atlas_local_records  # noqa: E402
import atlas_mail_connect_web as mail_connect_web  # noqa: E402
import atlas_mail_gmail_web as mail_gmail_web  # noqa: E402
import atlas_mail_web as mail_web  # noqa: E402
import atlas_memory_web  # noqa: E402
import atlas_next_workspaces  # noqa: E402
import atlas_occasions_web  # noqa: E402
import atlas_page_web  # noqa: E402
import atlas_photo_curator  # noqa: E402
import atlas_photos  # noqa: E402
import atlas_practice_web  # noqa: E402
import atlas_radar_web  # noqa: E402
import atlas_recovery_web  # noqa: E402
import atlas_rehearsal_web  # noqa: E402
import atlas_say_web  # noqa: E402
import atlas_screen_web  # noqa: E402
import atlas_setup_web  # noqa: E402
import atlas_source_web  # noqa: E402
import atlas_speech_playback_web as playback_web  # noqa: E402
import atlas_task_activity_web  # noqa: E402
import atlas_tasks_web  # noqa: E402
import atlas_timeline_web as timeline_web  # noqa: E402
import atlas_travel_web as travel_web  # noqa: E402
import atlas_trip_packet_web  # noqa: E402
import atlas_voice_web as voice_web  # noqa: E402
import atlas_week_web  # noqa: E402
from atlas_index import (  # noqa: E402
    LabelError,
    ScanJob,
    build_records,
    change_label,
    load_labels,
    propose_albums,
    start_scan,
    summarize,
)
from atlas_photos import thumbnail as photo_thumbnail  # noqa: E402

from atlas_core import (  # noqa: E402
    chat_plan,
    mail_search,
    speech_playback,
)
from atlas_core.chat_plan import ToolRequest  # noqa: E402
from atlas_core.gate import ModelUnavailable  # noqa: E402
from atlas_core.macos import KeychainError  # noqa: E402
from atlas_core.mlx_runtime import PLAN_INSTRUCTIONS, allowed_sources  # noqa: E402
from atlas_core.policy import load_rules  # noqa: E402
from atlas_core.provider_mail_connect import ProviderMailConnect  # noqa: E402
from atlas_core.provider_mail_search import ProviderMailSearch  # noqa: E402
from atlas_core.provider_mail_session import ProviderMailSession  # noqa: E402
from atlas_core.speech import SpeechInput  # noqa: E402
from atlas_core.speech_mac import MacSpeechRecogniser  # noqa: E402
from atlas_core.speech_playback import SpeechPlayback  # noqa: E402

sys.path[:0] = [str(ROOT / "src"), str(ROOT.parent / "kit" / "src"), str(ROOT / "client"), str(ROOT / "tests")]
HOST, PORT = "127.0.0.1", 8765
# The only static files the site serves: the two fonts shipped in the repository. Nothing else under core/tools/static is reachable.
FONT_FILES = {
    "/static/fonts/inter-latin-wght.woff2": ROOT / "tools" / "static" / "fonts" / "inter-latin-wght.woff2",
    "/static/fonts/fraunces-latin-wght.woff2": ROOT / "tools" / "static" / "fonts" / "fraunces-latin-wght.woff2",
}
MAX_UPLOAD = 20 * 1024 * 1024
ALLOWED = {".txt", ".md", ".pdf", ".docx"}
COOKIE = "atlas_token"
INLINE_SCRIPT = re.compile(rb"<script\b(?![^>]*\ssrc\s*=)([^>]*)>", re.IGNORECASE)  # F2: a script tag without src
PLAIN_FAILURE = b"Something went wrong inside Atlas. Nothing was changed. Try again, or restart Atlas if it keeps happening."


MAX_FORM_BYTES = 4096
STATEMENT_UPLOAD_LIMIT = finance_web.MAX_STATEMENT_BYTES + 4096  # the raw statement plus the multipart framing
HTTP_OK = 200
INTERNET_PATH = "/v1/settings/public-research"  # the Core's public-search setting (API 1.1)
# The public search service is not in the code. The owner sets it with ATLAS_SEARCH_TEMPLATE (one https URL with {query} once).
SEARCH_FILE = Path.home() / "Library" / "Application Support" / "Atlas" / "Core" / "search-service"  # the same address, saved for the Core


def _search_service() -> str:
    if chosen := os.environ.get("ATLAS_SEARCH_TEMPLATE", "").strip():
        return chosen
    try:
        return SEARCH_FILE.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


INTERNET_SEARCH_TEMPLATE = _search_service()
PROPOSAL_PREVIEW = 8
CSV_UPLOAD_LIMIT = 1024 * 1024  # a readings CSV from the Health page
# HLT-02 / UC-018: the website's Health forms and the Core route each one is sent to (the Core applies the owner's grant and validates)
HEALTH_CORE_PATHS = {
    "/health/import-csv": "/v1/health/import-csv",
    "/health/import/apple-export": "/v1/health/import/apple-export",
    "/health/readings": "/v1/health/readings",
    "/health/medication-log": "/v1/health/medication-log",
    "/health/medication-log/remove": "/v1/health/medication-log/remove",
}
CALENDAR_CREATE = "/calendar/create"
PHOTO_PAGES = {  # UC-026: the photo manager's pages and their titles
    "/photos/view": "Photo",
    "/photos/duplicates": "Compare duplicates",
    "/photos/places": "Photo places",
    "/photos/curator": "Photo curator",
    "/photos/trash": "Photo trash",
    "/photos/changes": "Recent photo changes",
}
WORKSPACE_PAGES = frozenset({*PHOTO_PAGES, "/photos/image", atlas_library_web.ROUTE})
WORKSPACE_POSTS = frozenset({"/photos/act", atlas_library_web.COLLECTION_PATH})


def safe_name(raw: str) -> str | None:
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(raw).name).strip(" .")
    return name if name and Path(name).suffix.lower() in ALLOWED else None


class FolderMoved(OSError):
    """DOC-02: the documents path no longer names the folder that was chosen; nothing is written."""


class Site:
    """The owner's document folder. Search reads the files each time (no index, no cache), so the folder is the only state."""

    def __init__(self, docs: Path, save_topics: bool = True, photos: Path | None = None) -> None:
        self.docs, self.lock, self.save_topics = docs, threading.Lock(), save_topics
        self._pinned: tuple[int, tuple[int, int]] | None = None  # DOC-02: the chosen folder's descriptor and identity
        if docs.is_dir():
            self._pin()  # pinned at start, so a later move of the path cannot change which folder receives uploads
        self.photos = photos or docs  # the photo folder (may hold sub-folders); the documents folder when none is given
        self.token = secrets.token_urlsafe(16)
        self.home_kept = atlas_home_keep.Kept(docs)  # SCR-01: the open conversation and unsent words
        self.scan = ScanJob()
        self.browsing = compare_web.Comparisons()  # BRW-03: the sample product comparison, in memory only
        self.sites = compare_web.signed_sites(docs)  # BRW-01..04: owner sign-in to sites; off unless ATLAS_SITE_SIGN_IN=1
        self.speech: SpeechInput | None = None  # the on-device recogniser for voice input; None until one is available on this computer
        self.playback: SpeechPlayback | None = None  # UC-060: the host-qualified local renderer for one current answer; None (no playback) until qualified
        self.mail: mail_web.MailSite | None = None  # drafts only as launched (main); None when the Keychain key is not available
        self.mail_connect: ProviderMailConnect | None = None  # the Gmail sign-in of this website; main() sets it
        self.mail_picks: mail_gmail_web.Picks = {}  # MAIL-09: the listed Gmail results the owner may ask about, in memory only
        self.core_fetch: Callable[[str], dict | None] | None = (
            None  # the signed Core API for Health, Finance and Travel; None until the owner signs this website in
        )
        self.core_post: Callable[[str, dict], dict | None] | None = None  # the signed Core API for sending a Travel comparison; None until signed in
        self.core_link: atlas_core_link.CoreLink | None = None  # the signed link for the consent page; None until the owner signs this website in
        # CHAT-01: (question, tool catalogue) -> the local model's reply; main() sets it when the Core lists an installed model; None leaves the fixed rules
        self.tool_model: Callable[[str, str], str] | None = None
        self.host_contact = atlas_host_web.HostContact()
        self.host_plan: atlas_host_plan.HostPlan | None = None
        self.recovery_verification = atlas_recovery_web.Verification()
        self.trip_packet = atlas_trip_packet_web.Workflow()
        self.emergency = atlas_emergency_web.Workflow()  # UC-045: one transient reviewed snapshot
        self.old_pages_closed = False  # the website the owner starts sets it (main)
        self.staged = attach_web.Staged()  # DOC-02: files attached to a question not yet asked, in memory only
        self.comparisons: dict[str, dict[str, Any]] = {}  # SRC-07: the last few Home comparisons, in memory only
        self.photo_reviews: dict[str, dict] = {}  # single-use reviews of a move, copy, rename or trash, in memory only
        self.photo_change = atlas_photos.ChangeJob()  # UC-026: the one reviewed photo change now running
        self.practice = atlas_practice_web.Practice()  # UC-064: the rehearsal and its notes, in memory only
        self.screen = atlas_screen_web.ScreenPage()  # UC-036: off until the owner turns it on; one capture per request
        self.tasks = atlas_tasks_web.Tasks.from_environment()  # UC-061 / UC-062: both off unless the owner switches them on
        self.lookups: dict[str, tuple[str, Future[str]]] = {}  # PRD-Q05: task id to (documents grant, what an Ask read just now), in memory only

    def _pin(self) -> None:
        """DOC-02: open the chosen folder once and keep its identity (device and inode). Later writes go through this descriptor."""
        fd = os.open(self.docs, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        info = os.fstat(fd)
        self._pinned = (fd, (info.st_dev, info.st_ino))

    def add(self, name: str, data: bytes) -> None:
        """Store a new document. An existing file of that name is never replaced: the exclusive create raises FileExistsError and the
        original bytes stay as they were (DOC-02). The folder is pinned: if the path no longer names the folder that was chosen (moved,
        or replaced by a link), FolderMoved is raised and nothing is written. The file is created inside the pinned folder without
        following a link at its name (O_NOFOLLOW), so a redirected write cannot leave the folder."""
        with self.lock:
            if self._pinned is None:
                self._pin()
            fd, identity = self._pinned
            now = os.stat(self.docs)
            if (now.st_dev, now.st_ino) != identity:
                raise FolderMoved("The documents folder is no longer the folder you chose.")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            handle_fd = os.open(name, flags, 0o666, dir_fd=fd)
            with os.fdopen(handle_fd, "wb") as handle:
                handle.write(data)

    def folder_unchanged(self) -> bool:
        """DOC-02 / DOC-03: the documents path still names the chosen folder, so a direct search reads that folder and no other."""
        with self.lock:
            if self._pinned is None:
                if not self.docs.is_dir():
                    return False
                self._pin()
            try:
                now = os.stat(self.docs)
            except OSError:
                return False
            return self._pinned is not None and (now.st_dev, now.st_ino) == self._pinned[1]

    def files(self) -> list[str]:
        return sorted(p.name for p in self.docs.iterdir() if p.is_file() and safe_name(p.name))

    def close(self) -> None:
        self.browsing.close()
        self.tasks.close()
        self.recovery_verification.close()
        self.trip_packet.close()
        self.emergency.close()
        if self._pinned is not None:
            os.close(self._pinned[0])
            self._pinned = None


def label_text(photo, labels: dict) -> str:
    own = labels.get(photo.digest, [])
    return f"<br>label: {html.escape(', '.join(own))}" if own else ""


def _photo_catalogue(site):
    with site.lock:
        if site.scan.snapshot()["status"] == "running":
            return atlas_photos.saved_catalogue(site.photos)  # never block foreground on the scan lock
        return atlas_photos.catalogued(site.photos)


def _all_photos(site) -> list:
    return _photo_catalogue(site).photos


def _today() -> date:
    return datetime.now().astimezone().date()


def read_form(handler, limit: int = MAX_FORM_BYTES, keep_blank: bool = False) -> dict:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0 or length > limit:
        raise ValueError("The form is empty or too large.")
    return {k: v[0] for k, v in parse_qs(handler.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=keep_blank).items()}


def time_left(seconds: int | None) -> str:
    """The scan's time estimate in words; no number is shown until the scan has measured enough to support one."""
    if seconds is None:
        return "Working out how long this will take."
    if seconds < 60:  # noqa: PLR2004  (one minute)
        return "Less than a minute left."
    minutes = round(seconds / 60)
    return f"About {minutes} minute{'s' if minutes != 1 else ''} left."


def photo_coverage(result) -> str:
    """How much of the folder the photo wall shows, in one line; nothing when it is complete."""
    parts = [
        f"{result.waiting} new photo(s) are not in the catalogue yet. Scan all photos to add them." if result.waiting else "",
        f"{len(result.unreadable)} file(s) could not be read as a picture." if result.unreadable else "",
        f"{len(result.skipped)} file(s) are too large." if result.skipped else "",
        "Only a bounded/partial portion was checked. Other files may remain." if not result.coverage_complete else "",
        f"{result.saved_only} existing saved record(s) were not rechecked on this visit; review current files before changes." if result.saved_only else "",
        result.catalogue_notice,
    ]
    return f"<p role='status'>{html.escape(' '.join(p for p in parts if p))}</p>" if any(parts) else ""


def _last_photo_change(site) -> str:
    change = getattr(site, "photo_change", None)
    if change is not None and change.running:
        return "<p role='status'>A photo change is still running. <a href='/photos/changes'>See its progress</a></p>"
    try:
        return atlas_photos.last_change(site.photos)
    except atlas_photos.WorkspaceError as error:
        return f"<p role='alert'>{html.escape(str(error))}</p>"


def render_index(site, notice: str = "", view: dict[str, str] | None = None) -> bytes:
    """Photos page: the photo wall and its actions, then the scan, saved-data counts, proposed albums and owner labels."""
    job = site.scan.snapshot()
    running = job["status"] == "running"
    refresh = "<meta http-equiv='refresh' content='3'>" if running else ""
    status_html = (
        f"<p><strong>Scan: {html.escape(job['status'])}</strong>"
        f" · {job['done']} of {job['total']} photos checked · {job['computed']} worked on · {job['reused']} already saved"
        f" · unreadable {job['unreadable']} · too large {job['skipped']}</p>"
    )
    if running and job["phase"] == "catalogue":
        status_html = f"<p role='status'>Scan: running · {job['visited']} directory entries visited. Total is not known yet; Stop works during discovery.</p>"
    elif running and job["phase"] == "metadata":
        status_html = f"<p role='status'>Scan: running · {job['metadata_done']} of {job['metadata_total']} new or changed photo metadata records read. Stop works between files.</p>"
    elif running:
        status_html += f"<p role='status'>{html.escape(time_left(job['eta_seconds']))}</p>"
    if job["status"] == "partial" or (job["status"] == "stopped" and (job["remaining_known"] or not job["coverage_complete"])):
        status_html += f"<p role='status'>Scan incomplete; {job['remaining_known']} discovered photos still waiting, and unvisited entries may remain.</p>"
    if job["started"]:
        finished = f" · finished {html.escape(job['finished'])}" if job["finished"] else ""
        status_html += f"<p><small>Started {html.escape(job['started'])}{finished}</small></p>"
    if job["error"]:
        # PRD-Q12: the owner sees a plain sentence; the diagnostic text (it can name a path) is never shown on the page
        status_html += "<p role='alert'>The scan stopped with an error. Finished work is kept. Scan again to continue.</p>"
    controls = (
        "<form method='post' action='/photos/stop'><button type='submit'>Stop scan</button></form>"
        if running
        else "<form method='post' action='/photos/scan'><button type='submit'>Scan all photos</button></form>"
    )
    with site.lock:
        library = atlas_photos.saved_catalogue(site.photos) if running else atlas_photos.catalogued(site.photos)
    if library.legacy_more and not running:
        controls = "<form method='post' action='/photos/import-catalogue'><button type='submit'>Load next saved historical catalogue batch</button></form><p>Use saved rows first before starting a full scan.</p>"
    photos = library.photos
    records = build_records(site.photos, photos)
    counts = summarize(records, photos, job["unreadable"], job["skipped"])
    proposals = propose_albums(photos, records)
    if not records:
        counts_html = "<p>No photos in the folder yet.</p>"
    else:
        shown = [
            ("Photos", counts["photos"]),
            ("With words in the picture", counts["with_text"]),
            ("With a place from GPS", counts["with_place"]),
            ("Events (same day and place)", counts["events"]),
            ("Labelled", counts["labelled"]),
            ("Duplicates (same bytes)", counts["duplicates"]),
            ("Low detail (soft or plain)", counts["soft"]),
            ("Unreadable", counts["unreadable"]),
        ]
        rows = "".join(f"<tr><th scope='row'>{html.escape(k)}</th><td>{v}</td></tr>" for k, v in shown)
        years = ", ".join(f"{y}: {n}" for y, n in counts["years"].items())
        kinds = ", ".join(f"{k}: {n}" for k, n in counts["kinds"].items())
        places = ", ".join(f"{k}: {n}" for k, n in counts["places"].items()) or "none"
        counts_html = (
            f"<table><tbody>{rows}</tbody></table>"
            f"<p><small>Years: {html.escape(years)}<br>Types: {html.escape(kinds)}<br>Places: {html.escape(places)}</small></p>"
        )
        if not any(r.width for r in records):
            counts_html += "<p><small>Run a scan to save what the pictures contain, their sizes and sharpness.</small></p>"
    proposal_html = (
        "".join(
            f"<li><strong>{html.escape(p['title'])}</strong> ({len(p['files'])}) · {html.escape(p['reason'])}<br>"
            f"<small>{html.escape(', '.join(f.rsplit('/', 1)[-1] for f in p['files'][:PROPOSAL_PREVIEW]))}{' …' if len(p['files']) > PROPOSAL_PREVIEW else ''}</small>"
            f"<form method='post' action='/photos/act'><label>Album name <input name='album' maxlength='40' value='{html.escape(p['title'].split(': ', 1)[-1][:40], quote=True)}'></label>"
            + "".join(f"<input type='hidden' name='f' value='{html.escape(f, quote=True)}'>" for f in p["files"])
            + "<button name='action' value='album-add'>Save this album</button></form></li>"
            for p in proposals
        )
        or "<li>No proposals yet.</li>"
    )
    notice_html = f"<p role='status'>{html.escape(notice)}</p>" if notice else ""
    if library.state == "unavailable":
        wall = "<div class='card'><h2>Your photos folder is not connected</h2><p>Connect its drive, then open this page again. Nothing was changed.</p></div>"
    else:
        # The photo wall (its one segmented control) comes first under the header; the coverage note and the last change follow it.
        wall = atlas_photos.grid(site.photos, photos, load_labels(site.photos), view) + photo_coverage(library) + _last_photo_change(site)
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"{refresh}<title>Atlas photo library</title><style>" + _CSS + "</style></head><body>" + open_shell("photos") + ""
        "<h1>Photo library</h1>"
        f"{notice_html}{wall}<h2>Catalogue</h2>{status_html}{controls}"
        f"<h2>Saved data</h2>{counts_html}<p><a class='btn ghost' href='/photos/timeline'>Timeline</a></p>"
        "<h2>Proposed albums</h2><p><small>Proposals only. Nothing is saved until you press Save this album, and no file is moved.</small></p>"
        f"<ul>{proposal_html}</ul>"
        "<h2>Owner labels</h2>"
        "<form method='post' action='/photos/label'>"
        "<label>File name <input name='file' required placeholder='holiday/beach.jpg'></label> "
        "<label>Label <input name='label' maxlength='40' required placeholder='holiday'></label> "
        "<button name='action' value='add' type='submit'>Add label</button> "
        "<button name='action' value='remove' type='submit'>Remove label</button></form>" + close_shell() + "</body></html>"
    )
    return page.encode()


UNREADABLE_REASON_TEXT = {
    "unsupported_format": "Unsupported format",
    "encrypted": "Password protected",
    "corrupt": "Damaged file",
    "too_large": "Too large to read",
    "timeout": "Took too long to read",
    "ocr_required": "Needs text recognition (a scan)",
    "unread_document_parts": "Some parts could not be read",
    "extraction_failed": "Could not be read",
}


# UC-L24: why new items are not being taken in; the memory and disk reasons are never worded as each other
_PAUSED_TEXT = {
    "disk_pressure": " Taking in new items is paused: the disk is nearly full.",
    "memory_pressure": " Taking in new items is paused: the computer is low on memory.",
}


def _queue(status: dict) -> str:
    """UC-L03: the document queue (items waiting to be indexed) and the coverage per source (indexed of total), from the Core's index status.
    Counts only; a source the Core did not report is listed as not reported, never guessed."""
    waiting = sum(int(row.get("pending") or 0) for row in status.get("sources") or [] if isinstance(row, dict))
    rows = []
    for row in status.get("sources") or []:
        if not isinstance(row, dict):
            continue
        newest = row.get("newest_indexed") or "none"
        if row.get("indexing_off"):
            rows.append(
                f"<li>{html.escape(str(row.get('source_type')))}: not indexed automatically (you have not pressed Index now), "
                f"{html.escape(str(row.get('indexed')))} item(s) kept from before.</li>"
            )
            continue
        rows.append(
            f"<li>{html.escape(str(row.get('source_type')))}: {html.escape(str(row.get('state')))}, "
            f"{html.escape(str(row.get('indexed')))} of {html.escape(str(row.get('total')))} indexed, "
            f"{html.escape(str(row.get('pending')))} waiting; newest indexed: {html.escape(str(newest))}</li>"
        )
    listed = f"<ul>{''.join(rows)}</ul>" if rows else "<p><small>No source is reported by the index yet.</small></p>"
    paused = _PAUSED_TEXT.get(str(status.get("paused")), "")
    return f"<h2>Document queue</h2><p role='status'>Waiting: {waiting}. Indexed: {html.escape(str(status.get('indexed')))} of {html.escape(str(status.get('total')))}.{paused}</p>{listed}"


def index_panel(status: dict | None, unreadable: dict | None) -> str:
    """UC-039 / UC-L04: the document index's progress, and each file it could not read with its actual reason code. Empty when the Core did not answer."""
    if status is None and unreadable is None:
        return ""
    parts = []
    if status is not None:
        failed = "".join(
            f"<li>{html.escape(UNREADABLE_REASON_TEXT.get(str(row.get('reason_code')), 'Could not be read'))} "
            f"({html.escape(str(row.get('reason_code')))}): {html.escape(str(row.get('count')))}</li>"
            for row in status.get("failed") or []
            if isinstance(row, dict)
        )
        parts.append(
            f"<h2>Index</h2><p role='status'>Documents: {html.escape(str(status.get('state')))}. "
            f"{html.escape(str(status.get('indexed')))} of {html.escape(str(status.get('total')))} indexed.</p>" + (f"<ul>{failed}</ul>" if failed else "")
        )
        parts.append(_queue(status))
    if unreadable is not None:
        rows = "".join(
            f"<li>{html.escape(UNREADABLE_REASON_TEXT.get(str(row.get('reason_code')), 'Could not be read'))} "
            f"({html.escape(str(row.get('reason_code')))}) · {html.escape(str(row.get('format')))} · "
            f"{html.escape(str(row.get('size_bytes')))} bytes</li>"
            for row in unreadable.get("files") or []
            if isinstance(row, dict)
        )
        more = "<p><small>More files are not listed.</small></p>" if unreadable.get("truncated") else ""
        parts.append(f"<h2>Files not read</h2>{f'<ul>{rows}</ul>' if rows else '<p>No file was left unread.</p>'}{more}")
    return "".join(parts)


def thumb_response(site, query: dict, size: int = atlas_photos.THUMB_SIZE) -> tuple[int, bytes, str]:
    try:
        return 200, photo_thumbnail(site.photos, query.get("f", [""])[0], size), "image/jpeg"
    except atlas_photos.UNREADABLE:
        return 404, b"Not found", "text/plain"


FIXED_RULES = "<p><small>Fallback: fixed search rules read this question; the local model did not choose the lookups.</small></p>"
# CHAT-01: a source withdrawn during an Ask refuses the whole answer; the notice names no source
LOOK_SECONDS = 6.0  # how long a finished question waits for the documents read beside it
_WITHDRAWN = "<p role='alert'>A source you allowed was withdrawn or changed while Atlas was looking, so no answer is shown.</p>"


def _fold(title: str, html_block: str) -> str:
    """A collapsed section; nothing at all when there is nothing to show."""
    return f"<details><summary>{html.escape(title)}</summary>{html_block}</details>" if html_block else ""


REQUEST_TIMEOUT_SECONDS = 30  # R2: a connection that stops sending is closed after this, so no thread waits on it forever
MAX_REQUEST_THREADS = 32  # R2: at most this many connections are served at once; the next one is answered 503 at once


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """A threaded server with a fixed number of request threads. A connection beyond the limit is refused with 503 instead of starting a thread."""

    daemon_threads = True

    def __init__(self, address, handler, max_threads: int = MAX_REQUEST_THREADS) -> None:
        self._slots = threading.BoundedSemaphore(max_threads)
        super().__init__(address, handler)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            with contextlib.suppress(OSError):
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def _install_stop_signal(server: ThreadingHTTPServer) -> None:
    """SIGTERM stops the server, on the main thread only (Python allows signal handlers there and nowhere else)."""
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: _request_stop(server))


def _request_stop(server: ThreadingHTTPServer) -> None:
    """SIGTERM: stop serving. The main loop then closes the server and the site, as Ctrl-C does. Called from a thread, because shutdown() waits for the loop."""
    threading.Thread(target=server.shutdown, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    site: Site
    timeout = REQUEST_TIMEOUT_SECONDS  # socket timeout for each request (BaseHTTPRequestHandler applies it)

    def log_message(self, *args):  # nothing about documents or searches is logged
        return

    def _safely(self, route: Callable[[], None]) -> None:
        """PRD-Q12: an unexpected failure shows the owner a plain sentence, never a stack trace; the developer log gets only the error's type."""
        try:
            route()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as error:  # noqa: BLE001 - the page must not show internals; the type alone is logged
            print(f"atlas_web: internal error ({type(error).__name__})", file=sys.stderr)
            with contextlib.suppress(OSError):
                self._send(500, PLAIN_FAILURE, "text/plain; charset=utf-8")

    def do_GET(self) -> None:
        self._safely(self._get)

    def do_POST(self) -> None:
        self._safely(self._post)

    def _send(self, status: int, body: bytes, kind: str = "text/html; charset=utf-8", extra: dict | None = None) -> None:
        nonce = secrets.token_urlsafe(16)  # F2: a fresh nonce for every response; only inline scripts that carry it run
        if kind.startswith("text/html"):
            body = self._typed_in_chat(body)
            body = body.replace(b"</head>", FAVICON_LINK + b"</head>", 1)
            body = INLINE_SCRIPT.sub(lambda tag: b'<script nonce="' + nonce.encode() + b'"' + tag.group(1) + b">", body)
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", f"default-src 'self'; style-src 'unsafe-inline'; script-src 'self' 'nonce-{nonce}'; frame-ancestors 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _typed_in_chat(self, body: bytes) -> bytes:
        """CMP-01: no page but Chat has a place to type, wherever the Core is there to be told in Chat."""
        if getattr(self.site.core_link, "task_plan", None) is None or not atlas_say_web.applies(urlsplit(self.path).path):
            return body
        return atlas_say_web.rewrite(body.decode("utf-8", "replace")).encode("utf-8")

    def _same_token(self, given: str) -> bool:
        """F4: a constant-time comparison. Both sides are bytes, so a header with odd characters cannot raise."""
        return hmac.compare_digest(given.encode("utf-8", "replace"), self.site.token.encode("utf-8"))

    def _cookie_ok(self) -> bool:
        jar = self.headers.get("Cookie", "")
        return any(self._same_token(part.strip().removeprefix(f"{COOKIE}=")) for part in jar.split(";") if part.strip().startswith(f"{COOKIE}="))

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def _origin_ok(self) -> bool:
        """F3: a browser sends Origin on a cross-site POST. An Origin must be this server's own; with no Origin the POST must carry the token."""
        origin = self.headers.get("Origin")
        if origin is None:
            return self._cookie_ok()
        return origin == f"http://{HOST}:{self.server.server_port}"

    def _index_panel(self) -> str:
        """UC-039: index progress and unreadable files from the Core; nothing when the Core is not connected."""
        link = self.site.core_link
        if link is None:
            return ""
        return index_panel(link.fetch("/v1/index/status"), link.fetch("/v1/index/unreadable"))

    def _home(
        self,
        query: dict,
        block: str | None = None,
        draft: str = "",
        filters: dict[str, str] | None = None,
        lookup: str = "",
        ask_error: str = "",
    ) -> None:
        """The home page: the chat block for a task (if one is named), the Internet switch and the index panel (UC-039)."""
        core_html = block
        task_id = query.get("task", [""])[0]
        if task_id and self.site.core_link is not None and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id):
            core_html = chat_web.block(self.site.core_link, task_id, page="/home?task=" + task_id, playback=self.site.playback)
            core_html += chat_web.recommendation_block(self.site.core_link, self.site.docs, task_id)  # PRD-P09
            core_html = self._kept_lookup(task_id) + core_html + (block or "")
        chosen = query.get("file", [""])[0]
        attached, ticked, held_draft, trouble = self._attachment(query.get("attached", [""])[0], chosen)
        self.site.home_kept.attached = query.get("attached", [""])[0] if attached else ""
        compare = query.get("compare", [""])[0]
        if compare:  # BRW-03: the sample comparison's progress and result
            core_html = self.site.browsing.block(compare[:40])
        link = self.site.core_link
        state = link.fetch(INTERNET_PATH) if link is not None else None
        internet = bool(state.get("enabled")) if state is not None else None
        model = link.fetch("/v1/model-choice") if link is not None else None  # PRD-4-06: Auto or the owner's eligible model
        # UC-L07: an optional public lookup, beside (never instead of) the local answer
        panel = lookup + (home_web.lookup_controls(task_id) if internet else "")
        practice_state = link.fetch(atlas_rehearsal_web.CORE_PATH) if link is not None else None
        answer = (
            link.task(task_id, "answer")
            if link is not None and chat_web.TASK_ID.fullmatch(task_id) and practice_state and practice_state.get("state") == "idle"
            else None
        )
        practice, practicing = atlas_rehearsal_web.remote_card(practice_state, answer, task_id)
        if practicing:
            core_html = (core_html or "") + practice
        else:
            panel += _fold("Practice a conversation", practice) if "practice" in query else ""  # opened from Settings; the chat itself stays clear
        if not draft:  # UC-013: accepted speech, put in the editable question box. A draft the owner sent back (a model switch) is the latest words
            draft = query["draft"][0][:2000] if "draft" in query else held_draft
        record = link.task(task_id, "") if link is not None and chat_web.TASK_ID.fullmatch(task_id) else None
        follow, temporary = (task_id, bool(record.get("temporary"))) if record is not None else ("", False)
        if follow:
            self.site.home_kept.keep(task="" if temporary else follow)
        notice = " ".join(part for part in (query.get("notice", [""])[0][:200], trouble) if part)
        ticked = ticked or bool(query.get("temporary"))
        self._send(
            200,
            home_web.home_page(
                self.site,
                notice,
                core_html,
                internet,
                panel,
                draft,
                filters,
                follow=follow,
                temporary=temporary,
                attached=attached,
                tick_temporary=ticked,
                model_choice=model,
                ask_error=ask_error,
            ),
        )

    def _where_left(self, query: dict) -> dict:
        """SCR-01: a plain visit to Home returns to the conversation and unsent words left there; New chat lets them go."""
        kept = self.site.home_kept
        if "new" in query:
            kept.clear()
            return {key: value for key, value in query.items() if key != "new"}
        if query:
            return query
        state = {key: [value] for key, value in kept.get().items()}
        if kept.attached and self.site.staged.get(kept.attached) is not None:
            state["attached"] = [kept.attached]
        return state

    def _attachment(self, token: str, name: str) -> tuple[str, bool, str, str]:
        """DOC-02: the file on the question as (its place in the composer, its kept Temporary tick, its kept draft, a problem to show)."""
        if name and Path(name).suffix.lower() in attach_web.PICTURE_SUFFIXES and name in atlas_library_web.pictures(self.site):
            if not chat_web._documents_allowed(self.site.core_link):
                return "", False, "", "Documents are not allowed, so no file was read."
            try:  # a picture's words are shown for checking before the question, so it is read now
                token = self.site.staged.put(attach_web.from_folder(self.site, name))
            except ValueError as error:
                return "", False, "", str(error)
        elif name:
            return attach_web.folder_chip(self.site, name), False, "", ""
        if not token:
            return "", False, "", ""
        item = self.site.staged.get(token)
        if item is None:
            return "", False, "", "The attached file is no longer held. Attach it again."
        return attach_web.chip(token, item, self.site.docs is not None), item.temporary, item.draft, ""

    def _attach_post(self, path: str) -> None:
        """DOC-02: put a file on the question, take it off, or save it. The words already typed stay in the box."""
        name, data, refused = "", b"", ""
        try:
            if path == "/attach":
                form, name, data = attach_web.upload_form(self.headers, self.rfile)
            else:
                form = {key: str(value) for key, value in read_form(self, attach_web.MAX_FORM).items()}
        except ValueError as error:
            form, refused = {}, str(error)
        token, draft = form.get("attached", ""), form.get("q", "")[:2000]
        query = {key: [form[key]] for key in ("task", "temporary") if form.get(key)}
        if chat_web.TASK_ID.fullmatch(form.get("follow", "")):
            query["task"] = [form["follow"]]
        held = self.site.staged.get(token)
        if held is not None:
            held.draft, held.temporary = draft, bool(form.get("temporary"))
        if refused:
            query["notice"] = [refused]
        elif path == "/attach/document":
            query["file"] = [form.get("pick", "")]
            self.site.staged.drop(token)
        elif path == "/attach/remove":
            self.site.staged.drop(token)
        elif path == "/attach/save":
            query |= {"attached": [token], "notice": [self._attach_save(held, form)]}
        else:
            try:
                item = attach_web.attach(name, data)
            except ValueError as error:
                query |= {"notice": [str(error)]} | ({"attached": [token]} if held else {})
            else:
                item.draft, item.temporary = draft, bool(form.get("temporary"))
                self.site.staged.drop(token)  # one file on a question: a new one replaces it
                where = {"attached": self.site.staged.put(item)} | ({"task": query["task"][0]} if "task" in query else {})
                return self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode(where)})
        self._home(query, None, draft)

    def _attach_save(self, held: attach_web.Attached | None, form: dict[str, str]) -> str:
        if held is None:
            return "Nothing was saved."
        if held.picture and "attached_text" in form:
            held.corrected = form["attached_text"].replace("\r\n", "\n")
        return attach_web.save(self.site, held, safe_name)

    def _ask_attached(self, question: str, form: dict[str, str]) -> None:
        """DOC-02: the question about the attached file, in this turn. Answered, the file is let go; otherwise it stays with the question."""
        token, name = form.get("attached", ""), form.get("file", "")
        follow = form.get("follow", "")
        query = {"task": [follow]} if chat_web.TASK_ID.fullmatch(follow) else {}
        query |= {key: [form[key]] for key in ("attached", "file", "temporary") if form.get(key)}
        if bool(form.get("temporary")) != bool(form.get("follow_temporary")):
            follow = ""  # PRD-P05: a temporary chat and an ordinary one never continue each other
        item, block = self.site.staged.get(token) if token else None, ""
        if name and not token:
            if self.site.core_link is None:
                block = "<p role='alert'>Connect the Core to ask a question about this document. Nothing was read.</p>"
            elif not chat_web._documents_allowed(self.site.core_link):
                block = "<p role='alert'>Documents are not allowed, so no file was read.</p><p><a href='/consent'>Your data</a></p>"
            else:
                try:
                    item = attach_web.from_folder(self.site, name) if name in self.site.files() else None
                    block = "" if item else "<p role='alert'>That document is not in your documents folder.</p>"
                except ValueError as error:
                    block = f"<p role='alert'>{html.escape(str(error))}</p>"
        if item is None:
            return self._home(query, block or None, question)
        if item.picture and not item.from_folder and (about := attach_web.seen(item, form.get("attached_text"))):
            return self._ask_picture(token, item, question, about, {"follow": follow, "temporary": bool(form.get("temporary"))}, query)
        block, answered = attach_web.answer(self.site.core_link, item, question, form.get("attached_text"), follow)
        if answered:
            self.site.staged.drop(token)
            query.pop("attached", None)
            query.pop("file", None)
            item.draft = ""
        else:
            item.draft = question
        self._home(query, block, "" if answered else question)

    def _ask_picture(self, token: str, item: attach_web.Attached, question: str, about: str, chat: dict[str, Any], query: dict[str, list[str]]) -> None:
        """CHAT-03: a question with a picture is an ordinary chat question; the picture is let go once the Core has the question."""
        item.draft = question
        if chat_web.no_source_connected(self.site.core_link):
            return self._home(query, "<p role='status'>No source is connected yet.</p>", question)
        task_id = chat_web.start(self.site.core_link, question.strip() or "What is in this photo?", photo=about, **chat)
        if task_id is None:
            return self._home(query, "<p role='alert'>The Core did not take the question. The picture is still attached.</p>", question)
        self.site.staged.drop(token)
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"task": task_id})})

    def _today_document(self, path: str, content_sha256: str) -> attach_web.Reading:
        """The exact original the Core named for a Today line, read only while documents are allowed and the chosen folder is unchanged."""
        if not chat_web._documents_allowed(self.site.core_link):
            raise ValueError("Documents are not allowed now, so no file was read.")
        return attach_web.original_reading(self.site, path, content_sha256)

    def _today(self, step: str = "") -> None:
        """Today: what matters now from the owner's records, then the briefing and project panels, each read on this visit."""
        link = self.site.core_link
        extra = finance_web.watch_notice(self.site.core_fetch)  # FIN-02: the watcher's notice stays in the open
        extra += atlas_goals_web.today_line(link)  # UC-051: the goal step that matters most now
        extra += "<p class='more-links'><a href='/projects'>Projects and career</a></p>"
        extra += "<p class='more-links'><a href='/today/decision'>Compare a decision</a> · <a href='/news'>News briefing</a> · <a href='/today/rewind'>Life Rewind</a></p>"
        if link is not None:  # UC-014 / UC-029: the daily briefing, read on each visit
            extra += _fold("Daily briefing", atlas_briefing_web.panel(link.fetch(atlas_briefing_web.BRIEFING)))
        if link is not None:  # WRK-01: the connected work service's project status, read on each visit
            extra += _fold("Work projects", home_web.projects_panel(link.fetch(home_web.PROJECTS_PATH)))
        self._send(200, atlas_briefing_web.today_page(link, datetime.now().astimezone().date(), extra, step))

    def _settings(self, query: dict) -> None:
        link = self.site.core_link
        state = link.fetch(INTERNET_PATH) if link is not None else None
        internet = bool(state.get("enabled")) if state is not None else None
        backup = link.fetch("/v1/backup") if link is not None else None
        storage = link.fetch("/v1/storage") if link is not None else None
        index = link.fetch("/v1/index/status") if link is not None else None
        places = link.fetch("/v1/location-triggers") if link is not None else None
        self._send(
            200,
            atlas_setup_web.settings_page(self.site, query.get("notice", [""])[0][:200], internet, backup, storage, index, places, sources=self._index_panel()),
        )

    def _places_status(self) -> None:
        link = self.site.core_link
        current = link.fetch("/v1/location-triggers") if link is not None else None
        active = current is not None and current.get("wants_location") is True
        self._send(200 if current is not None else 503, b'{"wants_location":true}' if active else b'{"wants_location":false}', "application/json")

    def _places_post(self, path: str) -> None:
        """UC-037: one place-reminder form, or one position from the Settings page; the Core makes every check."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        fix = path == "/places/fix"
        body = atlas_setup_web.fix_body(form) if fix else atlas_setup_web.place_body(form)
        link = self.site.core_link
        target = "/v1/location-triggers/fix" if fix else "/v1/location-triggers/settings"
        reply = link.post(target, body) if link is not None and body is not None else None
        if fix:
            return self._send(204 if reply is not None and reply.get("wants_location") is True else 409, b"", "text/plain")
        text = "Saved." if reply is not None else "The Core did not change the place reminder."
        self._send(303, b"", "text/plain", {"Location": "/settings?notice=" + quote(text)})

    def _rebuild_cache_post(self) -> None:
        """UC-044: the owner asks the Core to queue one source's cache rebuild; the Core's signed route makes every check."""
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        reply = link.post("/v1/storage/rebuild-index", {"source_type": str(form.get("source_type", ""))}) if link is not None else None
        text = "The Core did not queue the rebuild."
        if reply is not None:
            text = "Rebuild requested. It runs when there is enough free disk space and memory."
        self._send(303, b"", "text/plain", {"Location": "/settings?notice=" + quote(text)})

    def _consent_page(self, query: dict) -> None:
        link = self.site.core_link
        state = link.fetch(atlas_core_link.CONSENT_PATH) if link is not None else None
        notice = {"ok": "Turned on.", "refused": "The Core did not turn that on."}.get(query.get("notice", [""])[0], "")
        self._send(200, consent_web.page(state, link is not None, notice).encode())

    def _domain_page(self, path: str, trip: str = "", query: dict | None = None) -> bytes:
        if path == "/health":
            return self._health_page(query=query)
        if path == "/travel":
            return travel_web.overview(self.site.core_fetch if self.site.core_post is not None else None, trip)
        if path == finance_review_web.ROUTE:  # SCR-04: exceptions, sources and scenarios
            return finance_review_web.handle(path, {}, self.site.core_post, datetime.now().astimezone().date())
        return finance_web.finance_screen(
            self.site.core_fetch, can_write=self.site.core_post is not None, panels=self.site.core_fetch, post=self.site.core_post
        )

    def _fetch(self) -> Callable[[str], dict | None]:
        """The signed Core read, or a read that answers nothing when the website is not signed in."""
        return self.site.core_fetch or (lambda _path: None)

    def _health_page(self, receipt: dict | None = None, asked: str = "", query: dict | None = None, goal_said: str = "", review: dict | None = None) -> bytes:
        """HLT-02 / UC-018: the Health page. Forms are shown only when the website is signed in to the Core (writes need it)."""
        fetch, post = self._fetch(), self.site.core_post
        summary, log, history = health_web.health_summary(fetch), fetch(health_history_web.MEDICATIONS), ""
        if summary is not None and summary.get("state") == "ready" and post is not None:
            choice = health_history_web.choose(query or {}, summary["measures"], datetime.now(UTC).date())
            read = health_history_web.read(post, choice) if choice is not None else None
            if choice is not None and read is not None:
                original = health_history_web.original_for(post, read, choice)  # UC-018: the chosen reading's original, checked now
                history = health_history_web.section(read, choice, summary["measures"], log, health_history_web.calendar_records(fetch), original)
        goals = health_web.goals_section(summary, fetch(health_web.GOALS), goal_said, review)  # SCR-03
        writable = self.site.core_link is not None
        trend = atlas_page_web.core_visuals(fetch, "health", atlas_page_web.TREND_PREFIX)  # the Core's 30-day trend, drawn on Health
        return health_web.health_page(summary, trend=trend, medications=log, receipt=receipt, writable=writable, asked=asked, history=history, goals=goals)

    def _health_dossier(self, path: str, form: dict[str, str]) -> None:
        """UC-018 / SCR-03: the appointment dossier, reviewed by the owner before the browser saves it. Atlas keeps and sends nothing."""
        fetch = self._fetch()
        body, headers = health_dossier_web.respond(path, form, health_web.health_summary(fetch), fetch, self.site.core_post, datetime.now(UTC).date())
        self._send(200, body, extra=headers)

    def _agent_post(self, question: str, chat: dict[str, Any]) -> None:
        """UC-030: the owner asks Atlas to work through the request in steps."""
        task_id = chat_web.start(self.site.core_link, question, agent=True, **chat)
        where = {"task": task_id} if task_id else {"notice": "The Core did not take the request."}
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode(where)})

    def _keep_draft(self) -> None:
        """SCR-01: the unsent words on Home, sent by the page as the owner types or leaves."""
        try:
            form = read_form(self, 16 * 1024, keep_blank=True)
        except ValueError:
            return self._send(400, b"The draft is too large or not valid.", "text/plain")
        self.site.home_kept.keep(draft=str(form.get("draft", "")))
        self._send(204, b"", "text/plain")

    def _chat_post(self) -> None:  # noqa: C901, PLR0911, PLR0912  (one branch per way of asking)
        try:
            # keep_blank: an emptied words box is submitted as attached_text= and must clear the saved correction, not vanish as an absent field (PRD-4-06)
            form = read_form(self, attach_web.MAX_FORM, keep_blank=True)
        except ValueError:
            return self._send(400, b"The question is too large or not valid.", "text/plain")
        question = str(form.get("q", ""))
        self.site.home_kept.keep(draft="")  # sent: the words are no longer unsent
        filters, refusal = chat_web.filters_from_form(form)  # SRC-08: with a filter, the Core searches instead of writing an answer
        asking = not (refusal or filters or form.get("search_only"))
        if asking:  # no length refusal in the chat (the Core decides); default sources are asked for on first use, each on its own
            chat_web.grant_defaults(self.site.core_link)
        if asking and (form.get("attached") or form.get("file")):  # DOC-02: the question is about the file on it
            return self._ask_attached(question, {key: str(value) for key, value in form.items()})
        if asking and form.get("attach"):  # a file was chosen but not yet attached (no script): nothing is asked without it
            return self._home({"notice": ["Press Attach file first, then ask. Nothing was asked."]}, None, question)
        if not asking:
            if refusal:
                block = f"<p role='alert'>{html.escape(refusal)}</p>"
            elif not filters:  # SRC-02 / DOC-03: documents are read from disk now, with the query language
                block = chat_web.direct_only_search(self.site.core_link, self.site, question)
            elif question.strip() and (reason := chat_web.query_refusal(question)):
                block = chat_web.refused(reason)
            elif chat_web.has_operators(question):
                block = chat_web.refused("Operators cannot be combined with filters. Clear the filters or use plain words.")
            else:
                block = chat_web.filtered_search(self.site.core_link, question, filters)
            kept = {key: [str(form[key])] for key in ("attached", "file") if form.get(key)}
            return self._home(kept, block, question, {name: str(form.get(name, "")) for name in chat_web.FILTER_FIELDS})
        temporary = bool(form.get("temporary"))
        follow = str(form.get("follow", ""))
        if temporary and not form.get("follow_temporary"):
            follow = ""  # PRD-P05 temporary chat: a temporary chat never continues an ordinary one
        chat: dict[str, Any] = {"follow": follow, "temporary": temporary}
        if form.get("agent"):  # a temporary chat stays temporary when worked through in steps
            return self._agent_post(question, chat)
        if compare_web.wants(question):  # BRW-03: the isolated browser reads two synthetic pages; the Core and Gmail are not asked
            return self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"compare": self.site.browsing.start()})})
        if self._looked_up(question, form, chat):
            return None
        if chat_web.no_source_connected(self.site.core_link):  # the Mac's rule: said only when nothing is granted, before any Core call
            return self._home({}, "<p role='status'>No source is connected yet.</p>", question)
        task_id = chat_web.start(self.site.core_link, question, **chat)
        if task_id is None:
            return self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"notice": "The Core did not take the question."})})
        self._look_in_documents(task_id, question)
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"task": task_id})})

    def _looked_up(self, question: str, form: dict[str, str], chat: dict[str, Any]) -> bool:
        """True when this Ask was answered by live lookups instead of a Core task."""
        ticked = bool(form.get("also_gmail"))
        if form.get("also_web"):  # PRD-Q05: the owner's opt-in for this one Ask only
            self._research_ask(question, gmail=ticked)
            return True
        # An ordinary question is one Core task: it plans, searches every permitted source and streams its answer. Only live mail, which the Core does
        # not hold, is looked up here, and only when the owner ticked it for this question.
        return (ticked and self._tool_ask(question, ticked=ticked, chat=chat)) or self._fixed_rules(question, ticked=ticked, chat=chat)

    def _fixed_rules(self, question: str, *, ticked: bool, chat: dict[str, Any]) -> bool:
        """The fallback without a model-chosen lookup. False when no fixed rule applies, so the usual Core task answers."""
        # TRIP-DEST: "my trip to Lisbon is 14 March" sets that trip's destination; any other sentence passes on untouched
        if (trip_reply := travel_web.trip_destination_reply(self.site.core_link, question)) is not None:
            self._home({}, f"<p role='status'>{html.escape(trip_reply)}</p>", question)
            return True
        # MAIL-01 / MAIL-02: a clear mail request is answered from the connected mail by fixed rules, never by a model
        request = mail_search.parse_request(question)
        if request is not None and mail_gmail_web.connected(self.site.mail_connect):
            self._mail_request(question, request, ticked=ticked, chat=chat)
            return True
        # the question's words go to the provider only with the owner's tick on this Ask
        if ticked and question.strip() and mail_gmail_web.connected(self.site.mail_connect):
            indexed = self._indexed_counts()
            if indexed is not None and not indexed[0]:
                self._on_demand_ask(question, records=indexed[1] > 0, chat=chat)
                return True
        return False

    def _planned(self, text: str, offered: list[str]) -> chat_plan.Plan | None:
        """The local model's checked plan over the offered source names, from the question alone; None without a model or an accepted plan."""
        model = self.site.tool_model
        if model is None or not offered:
            return None
        names = allowed_sources(offered)
        prompt = f"{PLAN_INSTRUCTIONS}\n\nSources the owner allows: {names}\n\nQUESTION: {text}\n\nJSON:"
        try:
            reply = model(text, prompt)
        except (OSError, ValueError, RuntimeError, ModelUnavailable):
            return None
        plan = chat_plan.validate(reply, offered, text)
        return plan if plan.proposed else None

    def _offered(self, *, gmail: bool) -> list[str]:
        offered = []
        if gmail and mail_gmail_web.connected(self.site.mail_connect):
            offered.append("mail")
        if chat_web._documents_allowed(self.site.core_link) and self.site.folder_unchanged():
            offered.append("documents")
        return offered

    def _tool_ask(self, question: str, *, ticked: bool, chat: dict[str, Any]) -> bool:
        """CHAT-01 / PRD-Q05: the local model plans one query per source this Ask permits (live mail, the documents folder), with the Core's
        planning instructions; chat_plan.validate checks the reply before anything is read, exactly as the Core checks its zero-literal plan.
        The model sees only the question and the source names, once, so nothing it reads can start another call. An unaccepted plan, no
        model or nothing permitted: False, and the labelled fixed rules answer instead."""
        link = self.site.core_link
        if self.site.tool_model is None or not question.strip():
            return False
        offered = self._offered(gmail=ticked)
        text = " ".join(question.split())
        plan = self._planned(text, offered)
        if plan is None:
            return False
        how = "<p>The local model planned one read-only lookup for each source; Atlas checked the plan before running it. Nothing was indexed or saved.</p>"
        reads: list[tuple[Callable[[], bool], str]] = []  # each source's permission check and its section, without an answer
        lines: list[Any] = []  # the exact lines of every source that was read, for one cited answer
        words: list[str] = []
        if "mail" in offered:
            request = ToolRequest("mail_search", chat_plan.search_words(plan.queries["mail"]))
            mail = mail_gmail_web.tool_read(self.site.mail_connect, request, question)
            reads.append((mail.permitted, mail.html))
            lines += mail.lines
            words += mail.words
        if "documents" in offered:
            docs = chat_web.read_documents(link, self.site, list(chat_plan.search_words(plan.queries["documents"])))
            reads.append((docs.permitted, f"{docs.heading}{docs.body}"))
            lines += docs.hits if docs.read else []
            words += docs.words
        words = list(dict.fromkeys(words))

        def still_permitted() -> bool:  # a source withdrawn at any point refuses the whole answer; nothing of it is shown or named
            return all(permitted() for permitted, _ in reads)

        if not still_permitted():
            block = _WITHDRAWN
        else:
            answer = (
                chat_web._model_answer(link, text, words, lines, of="sources") if lines else "<p class='reply' role='status'>I found nothing about that.</p>"
            )
            shown = answer + chat_web.folded(how + "".join(section for _, section in reads))
            block = shown if still_permitted() else _WITHDRAWN
        self._home({}, block + self._left_out(question, offered, chat=chat), question)
        return True

    def _research_ask(self, question: str, *, gmail: bool) -> None:
        """PRD-Q05: the owner ticked the public web for this one Ask. The model plans the lookups from the question alone; only words of the
        question itself can reach the public search, and only when the model planned a public lookup. One cited answer covers every source."""
        text = " ".join(question.split())
        if not text:
            return self._home({}, None, question, ask_error="Nothing was looked up: type a question.")
        offered = [*self._offered(gmail=gmail), "web"]
        plan = self._planned(text, offered)
        asked = mail_gmail_web.question_words(question)
        used: list[tuple[str, str]] = []
        found: list[chat_web.Found] = []
        words: list[str] = []

        def planned(source: str, label: str) -> list[str]:
            chosen = list(chat_plan.search_words(plan.queries[source])) if plan is not None else list(asked)
            if plan is not None:
                used.append((label, " ".join(chosen)))
            words.extend(word for word in chosen if word not in words)
            return chosen

        if "documents" in offered:
            found.append(chat_web.document_lines(self.site.core_link, self.site, planned("documents", "Documents")))
        if "mail" in offered:
            found.append(mail_gmail_web.research_lines(self.site.mail_connect, ToolRequest("mail_search", tuple(planned("mail", "Gmail")))))
        public = []
        if plan is not None and plan.queries["web"] != text:  # equal: the model planned no public lookup, so the question is not sent
            own = set(chat_plan.search_words(text)) | {word.casefold() for word in re.findall(r"[^\W_]+", text)}
            public = [word for word in chat_plan.search_words(plan.queries["web"]) if word in own]
        if public:
            used.append(("Public web", " ".join(public)))
            words.extend(word for word in public if word not in words)
            found.append(chat_web.public_lines(self.site.core_link, public))
        else:
            why = "no local model planned the public words" if plan is None else "no public words from your question were planned"
            found.append(chat_web.Found("Public web", [], f"not searched: {why}, and your question is not sent as it is.", False))
        self._home({}, chat_web.research_block(self.site.core_link, text, words, used, found), question)

    def _left_out(self, question: str, offered: list[str], *, chat: dict[str, Any]) -> str:
        """CHAT-01: every permitted source this live lookup did not read is named, and saved records are still asked through the usual task."""
        link = self.site.core_link
        permitted = set() if link is None else consent_web.active_sources(link.fetch(chat_web.CONSENT_PATH))
        left = [name.replace("_", " ") for name in sorted(permitted - set(offered))]
        if "mail" not in offered and mail_gmail_web.connected(self.site.mail_connect):
            left.append("Gmail (not ticked for this question)")
        note = f"<p role='status'>Not searched for this answer: {html.escape(', '.join(left))}.</p>" if left else ""
        indexed = None if link is None else self._indexed_counts()
        task_id = chat_web.start(link, question, **chat) if indexed and indexed[1] else None
        if task_id is not None:
            note += f"<p><a href='/home?task={quote(task_id)}'>See the answer from your saved records</a></p>"
        return note

    def _mail_request(self, question: str, request: mail_search.MailRequest, *, ticked: bool, chat: dict[str, Any]) -> None:
        """The mail page for one request. Unticked, nothing goes to Gmail; saved records can still be asked through the usual task."""
        block = mail_gmail_web.request_block(self.site.mail_connect, request, ticked, self.site.mail_picks, question, self._attachment_index())
        block += chat_web.folded(FIXED_RULES)
        indexed = None if ticked or request.problem or self.site.core_link is None else self._indexed_counts()
        task_id = chat_web.start(self.site.core_link, question, **chat) if indexed and indexed[1] else None
        if task_id is not None:
            block += f"<p><a href='/home?task={quote(task_id)}'>See the answer from your saved records</a></p>"
        self._home({}, block, question)

    def _look_in_documents(self, task_id: str, question: str) -> None:
        """PRD-Q05: an ordinary Ask with no file or mail indexed also reads the allowed documents folder now; kept for this task's page only."""
        link = self.site.core_link
        indexed = self._indexed_counts()
        words = mail_gmail_web.question_words(question)
        grant = chat_web.documents_grant(link)
        if indexed is None or indexed[0] or not words or not grant:
            return
        look: Future[str] = Future()  # read beside the task, so the question's page opens at once
        self.site.lookups[task_id] = (grant, look)

        def read() -> None:
            block = ""
            with contextlib.suppress(Exception):  # nothing extra is shown when the folder could not be read
                block = chat_web.on_demand_documents(link, self.site, words, question)
                if block:
                    block += chat_web.folded(
                        "<p>No file or mail is indexed, so your documents folder was read for this question. Nothing was indexed or saved.</p>",
                        "Looked up just now",
                    )
            look.set_result(block)

        threading.Thread(target=read, daemon=True, name="atlas-look").start()
        for old in list(self.site.lookups)[: -chat_web.KEPT_COMPARISONS]:
            self.site.lookups.pop(old, None)

    def _kept_lookup(self, task_id: str) -> str:
        """What was read for this task, only while the same documents permission stands and the folder is the same."""
        kept = self.site.lookups.get(task_id)
        if kept is None:
            return ""
        if chat_web.documents_grant(self.site.core_link) != kept[0] or not self.site.folder_unchanged():
            self.site.lookups.pop(task_id, None)
            return ""
        try:
            return kept[1].result(LOOK_SECONDS)
        except FutureTimeout:
            return ""

    def _indexed_counts(self) -> tuple[int, int] | None:
        """(indexed files and mail, indexed items of every kind); None when the Core did not say."""
        link = self.site.core_link
        if link is None:
            return 0, 0
        status = link.fetch("/v1/index/status")
        if not isinstance(status, dict):
            return None
        rows = [row for row in status.get("sources") or [] if isinstance(row, dict)]
        own = sum(row.get("indexed") or 0 for row in rows if row.get("source_type") in chat_web.SOURCES)
        return own, status.get("indexed") or 0

    def _on_demand_ask(self, question: str, *, records: bool, chat: dict[str, Any]) -> None:
        """PRD-Q05: no file or mail is indexed, so this Ask reads the documents folder and looks up the connected mail now. No index is made.
        Indexed records (finance, calendar and the like) are still answered by the usual task, linked from the page."""
        words = mail_gmail_web.question_words(question)
        block = ""
        task_id = chat_web.start(self.site.core_link, question, **chat) if records else None
        if task_id is not None:
            block += f"<p><a href='/home?task={quote(task_id)}'>See the answer from your saved records</a></p>"
        block += chat_web.on_demand_documents(self.site.core_link, self.site, words, question)
        block += mail_gmail_web.on_demand(self.site.mail_connect, words)
        block += chat_web.folded(
            FIXED_RULES + "<p>No file or mail is indexed, so these are exact passages found for your question's words.</p>", "Looked up just now"
        )
        self._home({}, block, question)

    def _lookup_post(self) -> None:
        """UC-L07: the owner's explicit public lookup, shown on Home with the answer that was there."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        task = form.get("task", "")
        self._home({"task": [task]}, lookup=home_web.lookup_block(self.site.core_link, form.get("lookup", "")))

    def _compute_post(self) -> None:
        """PRD-Q10: one exact calculation through the Core's signed route, shown on Home."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._home({}, home_web.compute_block(self.site.core_link, form))

    def _recommendation_post(self) -> None:
        """PRD-P09: the owner's click on a recommendation's proposal. The recommendation is rebuilt and checked again first."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._home({}, chat_web.act_on_recommendation(self.site.core_link, self.site.docs, form))

    def _compare_post(self, path: str) -> None:
        """SRC-07: review one chosen document, then compare the reviewed text with the Finance records."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link, name, question = self.site.core_link, form.get("file", ""), form.get("question", "")
        if path == "/compare/review":
            return self._home({}, chat_web.compare_review(link, self.site.docs, name, question))
        self._home({}, chat_web.compare_run(link, self.site.docs, name, form.get("digest", ""), question, self.site.comparisons))

    def _file_ask_post(self) -> None:
        """PRD-Q05: one question over one chosen document, with no index."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if not self.site.folder_unchanged():
            return self._send(409, b"The documents folder is no longer the folder you chose. Nothing was read.", "text/plain")
        self._home({}, chat_web.file_ask(self.site.core_link, self.site.docs, form.get("file", ""), form.get("question", "")))

    def _compared_source(self, query: dict) -> None:
        key, side, number = (query.get(name, [""])[0] for name in ("compare", "side", "n"))
        if not re.fullmatch(r"[0-9]{1,2}", number):
            return self._send(404, b"Not found", "text/plain")
        kept = self.site.comparisons.get(key)
        document = None
        if kept is not None:
            with contextlib.suppress(ValueError, OSError):
                document = chat_web.document_text(self.site.docs, kept["file"])
        self._send(200, atlas_source_web.compared(kept, side, int(number), chat_web._grants(self.site.core_link), document))

    def _internet_post(self, connect: bool) -> None:
        link = self.site.core_link
        if connect and not INTERNET_SEARCH_TEMPLATE:
            return self._send(303, b"", "text/plain", {"Location": "/home?notice=" + quote("No search service is set. Set ATLAS_SEARCH_TEMPLATE and restart.")})
        body = {"template": INTERNET_SEARCH_TEMPLATE if connect else None}
        reply = link.post(INTERNET_PATH, body) if link is not None else None
        if reply is None:
            text = "The Core did not change the Internet setting."
        else:
            text = "Internet connected: public searches can now run." if connect else "Internet disconnected: no public searches run."
        self._send(303, b"", "text/plain", {"Location": "/home?notice=" + quote(text)})

    def _model_choice_post(self) -> None:
        """PRD-4-06: the owner chooses Auto or one eligible local model for the next question. The Core checks eligibility; a refused choice changes nothing.
        The question box and a picture's corrected words are kept with the file on the question, so a switch of model loses neither."""
        try:
            # keep_blank: an emptied words box is submitted as attached_text= and must clear the correction, not vanish as an absent field
            form = read_form(self, attach_web.MAX_FORM, keep_blank=True)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        choice = str(form.get("choice", ""))
        held = self.site.staged.get(str(form.get("attached", ""))) if form.get("attached") else None
        if held is not None:
            held.draft = str(form.get("draft", ""))[:2000]
            held.temporary = bool(form.get("temporary"))
            if held.picture and "attached_text" in form:
                cleaned = str(form["attached_text"]).replace("\r\n", "\n").replace("\x00", "").strip()
                held.corrected = None if cleaned == held.reading.text.strip() else cleaned
        link = self.site.core_link
        reply = link.post("/v1/model-choice", {"choice": choice}) if link is not None and re.fullmatch(r"auto|[A-Za-z0-9._:-]{1,64}", choice) else None
        if reply is None:
            text = "The Core did not change the model. Only a model it lists as available can be chosen."
        else:
            text = f"The next question will use {'Auto' if choice == 'auto' else 'model ' + choice}."
        # PRD-4-06: the same conversation, attachment, typed question and Temporary tick come back with the page
        self._send(303, b"", "text/plain", {"Location": home_web.model_return(form, text)})

    def _index_run_post(self) -> None:
        link = self.site.core_link
        reply = link.post("/v1/index/run", {}) if link is not None else None
        text = "Indexing started. New and changed files appear as it runs." if reply is not None else "The Core did not start indexing."
        self._send(303, b"", "text/plain", {"Location": "/home?notice=" + quote(text)})

    def _core_poster(self):
        link = self.site.core_link
        return link.post if link is not None else None

    def _memory_post(self, path: str) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        return self._send(200, atlas_memory_web.handle(path, form, self._core_poster(), self._fetch()))

    def _goal_post(self, path: str) -> None:
        try:
            form = read_form(self, atlas_goal_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        return self._send(200, atlas_goal_web.handle(path, {key: str(value) for key, value in form.items()}, self.site.core_link))

    def _goals_post(self, path: str) -> None:
        """UC-051: one form of the Goals page."""
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        return self._send(200, atlas_goals_web.handle(path, {key: str(value) for key, value in form.items()}, self.site.core_link))

    def _letter_post(self, path: str) -> None:
        try:
            form = read_form(self, atlas_letter_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        today = datetime.now().astimezone().date()
        return self._send(200, atlas_letter_web.handle(path, {key: str(value) for key, value in form.items()}, self.site.core_link, today))

    def _practice_post(self, path: str) -> None:
        link = self.site.core_link
        try:
            form = read_form(self, atlas_rehearsal_web.MAX_FORM_BYTES)
        except ValueError:
            return self._home({}, block="<p role='alert'>That practice input was not understood; nothing changed.</p>")
        task_id = str(form.get("home_task", ""))
        query = {"practice": ["1"], **({"task": [task_id]} if chat_web.TASK_ID.fullmatch(task_id) else {})}
        try:
            body = atlas_rehearsal_web.wire_post(path, form)
        except (ValueError, KeyError, TypeError):
            return self._home(query, block="<p role='alert'>That practice input was not understood; nothing changed.</p>")
        result = link.post(atlas_rehearsal_web.CORE_PATH, body) if link is not None else None
        notice = (
            "" if result is not None else "<p role='alert'>Practice could not be updated. Check the local model or current selected sources and try again.</p>"
        )
        return self._home(query, block=notice)

    def _home_record_post(self, path: str) -> None:
        """UC-005 mark as seen; UC-031 search, pin, archive and delete past questions."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._send(200, home_web.handle(path, form, self.site.core_link, self.site.docs))

    def _tasks_post(self, path: str) -> None:
        try:
            form = read_form(self, atlas_tasks_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, self.site.tasks.page(self.site, "That form is empty or too large; nothing changed."))
        return self._send(200, self.site.tasks.handle(path, form, self.site))

    def _radar_or_practice_post(self, path: str) -> None:
        """UC-058 / UC-064: one Radar or Practice form."""
        limit = atlas_practice_web.MAX_FORM_BYTES if path == "/practice/notes" else MAX_FORM_BYTES
        try:
            form = {key: str(value) for key, value in read_form(self, limit).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if path in atlas_radar_web.POST_PATHS:
            return self._send(200, atlas_radar_web.handle(path, form, self.site.core_link, self.site.docs))
        return self._send(200, atlas_practice_web.handle(path, form, self.site.practice, self.site.core_link))

    def _briefing_post(self, path: str) -> None:
        """UC-014, UC-L25, UC-038: one briefing, notification or watched-source form, sent to the Core."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._send(200, atlas_briefing_web.handle(path, form, self.site.core_link, load_rules().mail_index_source))

    def _consent_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        sources = consent_web.chosen(form)
        reply = link.enable_group(sources, consent_web.new_nonce()) if link is not None else None
        result = "ok" if reply is not None else "refused"
        self._send(303, b"", "text/plain", {"Location": "/consent?notice=" + result})

    def _update_post(self) -> None:
        """UC-038: Update now for one source, or stop and start the morning update of mail or of notes."""
        try:
            asked = atlas_setup_web.update_requests(read_form(self))
        except ValueError:
            asked = []
        if not asked:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        done = [link.post(f"{atlas_briefing_web.WATCHERS}/settings", body) for body in asked] if link is not None else []
        if not any(done):  # a source that is not here (no mailbox) has nothing to change
            return self._send(303, b"", "text/plain", {"Location": "/setup?notice=" + quote("That did not work. Try again.")})
        self._send(303, b"", "text/plain", {"Location": "/setup"})

    def _notify_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        body, link = {"category": str(form.get("category", "")), "on": form.get("on") == "yes"}, self.site.core_link
        known = body["category"] in atlas_briefing_web.CATEGORY_NAMES
        done = known and link is not None and link.post(f"{atlas_briefing_web.NOTIFICATIONS}/preferences", body) is not None
        self._send(303, b"", "text/plain", {"Location": "/setup" if done else "/setup?notice=" + quote("That did not work. Try again.")})

    def _apple_docs(self) -> Path | None:
        """APL-01: the synced Reminders and Notes are read only while the owner has the documents source on (the Core's consent state)."""
        link = self.site.core_link
        granted = link is not None and "documents" in consent_web.active_sources(link.fetch(atlas_core_link.CONSENT_PATH))
        return self.site.docs if granted else None

    def _apple_post(self, path: str) -> None:
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        if path == "/apple/undo":
            notice = apple_web.undo(None if link is None else link.undo, form)
        elif path in ("/apple/done", "/apple/append"):
            notice = apple_web.change(None if link is None else link.apple_action, path.removeprefix("/apple/"), form)
        else:
            notice = apple_web.add(None if link is None else link.apple_action, path.removeprefix("/apple/"), form)
        self._send(200, apple_web.apple_page(link is not None, notice, self.site.docs))

    def _attachment_call(self):
        link = self.site.core_link
        return None if link is None else link.attachment

    def _selected_attachment_post(self) -> None:
        """MAIL-03 / PRD-O04: one button of the selected-attachment page."""
        try:
            form = read_form(self, atlas_attachment_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._send(200, atlas_attachment_web.selected_post(self._attachment_call(), form))

    def _travel_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        entered = {key: str(value) for key, value in form.items()}
        values, result = travel_web.compare(self.site.core_post, entered)
        if result is None and self.site.core_link is not None:  # SCR-05 / SCR-06: the Core was lost; the same arithmetic runs here, keeping nothing
            values, result = travel_web.compare(atlas_local_records.ExportedRecords(None, None).post, entered)
        self._send(200, travel_web.travel_page(values, result, connected=self.site.core_post is not None))

    def _travel_action(self, path: str) -> None:
        """The owner's own tick or undo on a saved trip (Travel checklist). Every change goes through the Core's Action Gateway."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if path not in (travel_web.TICK_PATH, travel_web.UNDO_PATH):
            return self._send(*travel_web.trip_action(self.site.core_link, path, form))
        handle = travel_web.tick if path == travel_web.TICK_PATH else travel_web.undo
        self._send(*handle(self.site.core_link, form))

    def _booking_post(self) -> None:
        """TRV-02: show one quoted booking offer. Read only; nothing is booked or paid."""
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        status, body = travel_web.booking(self.site.core_post, {key: str(value) for key, value in form.items()})
        self._send(status, body)

    def _get(self) -> None:  # noqa: C901, PLR0911, PLR0912, PLR0915  (one return per route; each is a refusal or a page)
        if not self._host_ok():
            return self._send(403, b"Forbidden", "text/plain")
        parts = urlsplit(self.path)
        if parts.path == "/healthz":  # liveness only: {"ok": true}, no sign-in and no content (the Health page stays at /health)
            return self._send(200, b'{"ok": true}', "application/json")
        if parts.path in FONT_FILES:
            return self._send(200, FONT_FILES[parts.path].read_bytes(), "font/woff2")
        if parts.path == FAVICON_PATH:  # the logo only; like the fonts, it needs no sign-in
            return self._send(200, FAVICON, "image/svg+xml")
        query = parse_qs(parts.query)
        if self._same_token(query.get("token", [""])[0]):
            home = "/settings" if parts.path == "/settings" else "/"  # the first-run link opens Settings (start_atlas.command --setup)
            return self._send(303, b"", "text/plain", {"Location": home, "Set-Cookie": f"{COOKIE}={self.site.token}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._cookie_ok():
            return self._send(403, b"Open the sign-in link printed in the terminal.", "text/plain")
        if self.site.old_pages_closed and parts.path in atlas_say_web.OLD_PAGES:  # an old bookmark opens the screen that took its place
            return self._send(303, b"", "text/plain", {"Location": atlas_say_web.OLD_PAGES[parts.path]})
        if parts.path == compare_web.SITES_PATH:
            return self._sites_page(compare_web.sites_block(self.site.sites))
        if parts.path == "/occasions":
            return self._send(200, atlas_occasions_web.page(self.site.core_post, self.site.core_fetch))
        if parts.path == "/attachments/review":  # UC-L05: owner review of recognised document text (Core drafts)
            query = (parse_qs(parts.query).get("q") or [""])[0][: atlas_attachment_web.QUERY_LIMIT].strip()
            drafts = atlas_attachment_web.find(self.site.core_post, query) if self.site.core_post and query else None
            return self._send(200, atlas_attachment_web.render(query, drafts if self.site.core_post else None))
        if parts.path == atlas_attachment_web.SELECTED_ROUTE:  # MAIL-03 / PRD-O04: one picked message's attachments; a visit reads nothing
            return self._send(200, atlas_attachment_web.selected_page(self._attachment_call(), query))
        if parts.path in ("/settings", "/setup"):
            return self._settings(query)
        if parts.path in atlas_page_web.REPLACED and not parts.query:  # one screen for each part of life: the earlier address opens it
            return self._send(303, b"", "text/plain", {"Location": atlas_page_web.REPLACED[parts.path]})
        if self.site.old_pages_closed and parts.path in ("/finance", "/health") and "view" in query:
            return self._send(303, b"", "text/plain", {"Location": f"{parts.path}?import=1"})
        if self.site.old_pages_closed and parts.path in ("/finance", "/health"):
            return self._import_page("money" if parts.path == "/finance" else "health")
        if parts.path == "/photos":
            return self._send(303, b"", "text/plain", {"Location": "/pages/photos"})  # the Photos nav opens the Photos page (scan is one button there)
        if parts.path.startswith("/pages/") and parts.path[len("/pages/") :] in atlas_page_web.PAGE_NAMES:  # PAGE-01: visuals read from the Core
            name = parts.path[len("/pages/") :]
            running = name == "photos" and self.site.scan.snapshot()["status"] == "running"
            photos = _all_photos(self.site) if name in ("photos", "today", "travel") else ()
            return self._send(
                200, atlas_page_web.page(self.site.core_link, name, running=running, photos=photos, locate=atlas_photos.place_coordinates, docs=self.site.docs)
            )
        if parts.path == "/photos/index":
            return self._send(200, render_index(self.site, query.get("notice", [""])[0][:200], self._photo_query(query)))
        if parts.path == "/apple":
            return self._send(200, apple_web.apple_page(self.site.core_link is not None, docs=self._apple_docs()))
        if parts.path == "/photos/timeline":
            return self._send(200, timeline_web.timeline_page(timeline_web.timeline_report(self.site.core_fetch, query.get("cursor", [""])[0][:80])))
        if parts.path == "/purchases":  # UC-023
            return self._send(200, home_web.purchases_page())
        if parts.path in ("/health", "/finance", "/travel", finance_review_web.ROUTE):
            return self._send(200, self._domain_page(parts.path, query.get("trip", [""])[0][:120], query))
        if parts.path == "/home":
            return self._home(self._where_left(query))
        if parts.path == atlas_briefing_web.TODAY_PATH:
            return self._today(query.get("step", [""])[0][:64])
        if parts.path == atlas_briefing_web.TODAY_SOURCE:
            return self._send(200, atlas_briefing_web.today_source(self.site.core_link, query, self._today_document, self.site.docs))
        if parts.path == "/mail":
            if mail_gmail_web.connected(self.site.mail_connect):  # MAIL-01, MAIL-03: the connected Gmail, searched when the owner presses Search
                return self._send(200, mail_gmail_web.mail_page(self.site.mail_connect, query, self.site.mail_picks, self._attachment_index()))
            return self._send(200, mail_web.search_page(self.site.mail, query))  # MAIL-01: the search page with its operators
        if parts.path == "/mail/connect":
            return self._send(200, mail_connect_web.connect_page(self.site.mail_connect, query.get("notice", [""])[0][:200]))
        if parts.path == "/chat/live":  # the open chat reads the running answer from here; the page itself is never fetched again for it
            reading = chat_web.live(self.site.core_link, str(parse_qs(parts.query).get("task", [""])[0]))
            return self._send(200 if reading else 404, json.dumps(reading or {"done": True, "now": "", "text": ""}).encode(), "application/json")
        if parts.path == "/voice":
            return self._send(200, voice_web.voice_page(self.site.speech))
        if parts.path == "/mail/gmail":
            return self._send(303, b"", "text/plain", {"Location": "/home"})  # owner decision (22 Dec 2026): no search pages
        if parts.path == "/mail/gmail/read":
            return self._send(200, mail_gmail_web.read_page(self.site.mail_connect, query))
        if parts.path == "/mail/gmail/ask":  # MAIL-09: one picked result; the answer itself is a POST
            values = {key: value[0] for key, value in query.items()}
            return self._send(200, mail_gmail_web.ask_page(self.site.mail_connect, self.site.core_link, self.site.mail_picks, values))
        if parts.path == "/mail/drafts":
            return self._send(200, mail_web.drafts_page(self.site.mail, query.get("notice", [""])[0][:200], query.get("id", [""])[0][:80]))
        if parts.path == "/thumb":
            status, body, kind = thumb_response(self.site, query)
            return self._send(status, body, kind)
        if parts.path == "/consent":
            return self._consent_page(query)
        if parts.path == "/source" and "compare" in query:
            return self._compared_source(query)
        if parts.path == "/source":
            task_id, number = query.get("task", [""])[0], query.get("n", [""])[0]
            if not (re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id) and re.fullmatch(r"[0-9]{1,4}", number)):
                return self._send(404, b"Not found", "text/plain")
            return self._send(200, atlas_source_web.page(self.site.core_link, task_id, int(number)))
        if parts.path == "/memory":
            return self._send(200, atlas_memory_web.page(self._core_poster(), self._fetch()))
        if parts.path == "/goal":
            return self._send(200, atlas_goal_web.page(self.site.core_link))
        if parts.path == atlas_letter_web.ROUTE:  # UC-025
            return self._send(200, atlas_letter_web.page(self.site.core_link, query.get("record", [""])[0][:40]))
        if parts.path == "/changes":  # UC-005
            return self._send(200, home_web.changes_page(self.site.core_link, self.site.docs, query.get("cursor", [""])[0][:80]))
        if parts.path == "/history":  # UC-031
            return self._send(200, home_web.history_page(self.site.core_link))
        if parts.path == "/house":  # HOM-01, UC-019, UC-052
            return self._send(
                200,
                home_web.house_page(
                    self.site.core_link, query.get("tariff", [""])[0][:12], compare_tariff=query.get("compare", [""])[0][:12], energy_query=query
                ),
            )
        if parts.path == "/capabilities":  # UC-032
            return self._send(200, home_web.capabilities_page(self.site.core_link))
        if parts.path == atlas_radar_web.ROUTE:  # UC-058
            return self._send(200, atlas_radar_web.page(self.site.core_link, self.site.docs))
        if parts.path == atlas_screen_web.ROUTE:  # UC-036
            return self._send(200, atlas_screen_web.page(self.site.screen))
        if parts.path == atlas_desktop_web.ROUTE:  # DSK-02
            return self._send(200, atlas_desktop_web.page(self.site.core_link, query.get("notice", [""])[0][:120]))
        if parts.path == atlas_tasks_web.ROUTE:  # UC-061, UC-062
            return self._send(200, self.site.tasks.page(self.site))
        if parts.path == atlas_practice_web.ROUTE:  # UC-064
            return self._send(200, atlas_practice_web.page(self.site.practice, self.site.core_link))
        if parts.path in atlas_briefing_web.GET_PAGES:
            return self._send(200, atlas_briefing_web.get(parts.path, query, self.site.core_link))
        if (
            atlas_independent_web.get(self, parts.path, query)
            or atlas_next_workspaces.get(self, parts.path, query)
            or self._household_get(parts.path, query)
            or self._wired_get(parts.path, query)
        ):
            return None
        if parts.path != "/":
            return self._send(404, b"Not found", "text/plain")
        return self._send(
            303, b"", "text/plain", {"Location": "/home" + ("?" + parts.query if parts.query else "")}
        )  # no document search page: the chat is the home page

    def _setup_save(self) -> None:
        """Setup: save the folders; when the documents folder changes, the chat's index moves to it now, with no restart."""
        before = Path(self.site.docs).resolve()
        ok, notice = atlas_setup_web.save_folders(self.site, read_form(self), Path.home())
        if ok and self.site.core_link is not None and Path(self.site.docs).resolve() != before:  # an unchanged folder must not purge the index
            moved = self.site.core_link.post("/v1/index/documents-folder", {"folder": str(self.site.docs)})  # owner-only Core route
            if moved is None:
                notice = "Saved, but the chat could not switch folders now. Check that Atlas is connected, then save again."
        self._send(303, b"", "text/plain", {"Location": "/settings?notice=" + quote(notice[:200])})

    def _setup_choose(self) -> None:
        form = read_form(self)
        kind = str(form.get("kind", ""))
        ok, notice = atlas_setup_web.choose_folder(self.site, kind, Path.home())
        if ok and self.site.core_link is not None:  # the chat's index moves to a new documents folder now, as the typed save did
            moved = self.site.core_link.post("/v1/index/documents-folder", {"folder": str(self.site.docs)})
            if moved is None:
                notice = "Saved, but the chat could not switch folders now. Check that Atlas is connected, then choose again."
        self._send(303, b"", "text/plain", {"Location": "/settings?notice=" + quote(notice[:200])})

    def _gmail_post(self, path: str) -> None:
        if path == "/mail/connect":
            return self._mail_connect_post()
        if path == "/mail/gmail/ask":
            return self._mail_ask_post()
        if path == "/mail/gmail/answers":
            return self._mail_answers_post()
        return self._send(303, b"", "text/plain", {"Location": "/mail/connect?notice=" + quote(self._drop_gmail()[:200])})

    def _drop_gmail(self) -> str:
        """MAIL-09, UC-027: the owner drops the Gmail sign-in, the picked results and any attachment text kept from it. Only ever removes access."""
        notice = mail_connect_web.disconnect(self.site.mail_connect)
        self.site.mail_picks.clear()
        index = self.site.mail.index if self.site.mail is not None else None
        try:
            if index is not None:
                index.clear()
        except OSError:
            notice = "Gmail is disconnected, but the attachment text kept here could not be deleted. Delete it from the Mail page."
        if not mail_gmail_web.core_sign_out(self.site.core_link):  # the Core's sign-in for answers goes too
            notice = "The website dropped its Gmail sign-in, but the Core's sign-in for answers could not be dropped. Stop Atlas to drop it."
        return notice

    def _attachment_index(self) -> mail_search.AttachmentIndex | None:
        """MAIL-04: the encrypted attachment text, only while it is qualified and the documents folder that holds it is the chosen one."""
        mail = self.site.mail
        return mail.index if mail is not None and mail.index is not None and self.site.folder_unchanged() else None

    def _connections_post(self, path: str) -> None:
        """CON-01, UC-027: one step of the owner on the Connections page, then the page with the state read again."""
        length = int(self.headers.get("Content-Length", "0") or 0)
        if not 0 <= length <= connections_web.MAX_FORM_BYTES:
            return self._send(413, b"The form is too large.", "text/plain")
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        if path == connections_web.GMAIL_DISCONNECT:
            receipt = connections_web.gmail_receipt(self._drop_gmail())
        elif path == connections_web.GMAIL_CORE_DISCONNECT:  # UC-027: only the Core's sign-in for answers; the website sign-in is unchanged
            dropped = mail_gmail_web.core_sign_out(self.site.core_link)
            receipt = connections_web.gmail_receipt(
                "The Core's Gmail sign-in for answers is dropped. The website sign-in is unchanged."
                if dropped
                else "The Core's Gmail sign-in for answers could not be dropped. Stop Atlas to drop it."
            )
        elif path == connections_web.GMAIL_FORGET:  # UC-027: clears the stored website check time; a connected sign-in is not changed
            receipt = connections_web.gmail_receipt(mail_connect_web.forget_history(self.site.mail_connect))
        else:
            receipt = connections_web.handle(path, form, self.site.core_link)
        self._send(200, connections_web.page(self.site.core_link, self._gmail_view(), receipt))

    def _post(self) -> None:  # noqa: C901, PLR0911, PLR0912, PLR0915  (one return per route; each is a refusal or a page)
        if not self._host_ok() or not self._cookie_ok() or not self._origin_ok():
            return self._send(403, b"Forbidden", "text/plain")
        parts = urlsplit(self.path)
        if atlas_independent_web.post(self, parts.path, read_form) or atlas_next_workspaces.post(self, parts.path, read_form):
            return None
        if parts.path in ("/photos/scan", "/photos/stop", "/photos/label", "/photos/import-catalogue"):
            return self.photos_post(parts.path)
        if parts.path in WORKSPACE_POSTS:
            return self._workspace_post(parts.path)
        if parts.path in ("/mail/draft", "/mail/propose", "/mail/approve"):
            return self.mail_post(parts.path)
        if parts.path in ("/mail/connect", "/mail/disconnect", "/mail/gmail/ask", "/mail/gmail/answers"):
            return self._gmail_post(parts.path)
        if parts.path == "/attachments/review":  # UC-L05: confirm one recognised draft through the Core
            if self.site.core_post is None:
                return self._send(200, atlas_attachment_web.render("", None, "Sign in to the Core to confirm text."))
            try:
                form = read_form(self, atlas_attachment_web.MAX_FORM_BYTES)
            except ValueError:
                return self._send(400, atlas_attachment_web.render("", None, "That form is too large."))
            notice = atlas_attachment_web.review_post(self.site.core_post, form)
            return self._send(200, atlas_attachment_web.render("", None, notice))
        if parts.path == atlas_attachment_web.SELECTED_ROUTE:
            return self._selected_attachment_post()
        if parts.path in atlas_occasions_web.POST_PATHS:
            try:  # a draft is up to 10000 characters, so its form is larger than the other forms
                form = read_form(self, atlas_occasions_web.MAX_FORM_BYTES)
            except ValueError:
                return self._send(400, atlas_occasions_web.too_large_page(self.site.core_post, self.site.core_fetch), "text/html; charset=utf-8")
            status, body = atlas_occasions_web.handle(parts.path, form, self.site.core_post, self.site.core_fetch)
            return self._send(status, body)
        if parts.path in atlas_memory_web.PATHS:
            return self._memory_post(parts.path)
        if parts.path in atlas_goal_web.POST_PATHS:
            return self._goal_post(parts.path)
        if parts.path in atlas_goals_web.POST_PATHS:
            return self._goals_post(parts.path)
        if parts.path in atlas_letter_web.POST_PATHS:
            return self._letter_post(parts.path)
        if parts.path in atlas_briefing_web.POST_PATHS:
            return self._briefing_post(parts.path)
        if parts.path in connections_web.POST_PATHS:
            return self._connections_post(parts.path)
        if parts.path in atlas_rehearsal_web.POST_PATHS:
            return self._practice_post(parts.path)
        if parts.path in atlas_tasks_web.POST_PATHS:  # UC-061, UC-062
            return self._tasks_post(parts.path)
        if parts.path in atlas_radar_web.POST_PATHS | atlas_practice_web.POST_PATHS:
            return self._radar_or_practice_post(parts.path)
        if parts.path in home_web.POST_PATHS:
            return self._home_record_post(parts.path)
        if parts.path == "/voice/listen":
            return self._voice_listen()
        if parts.path == "/voice/review":
            return self._voice_review()
        if parts.path == "/voice/discard":
            return self._voice_discard()
        if parts.path in (playback_web.PLAY, playback_web.STOP):  # UC-060: owner-selected playback of one current answer
            return self._playback_post(parts.path)
        if parts.path == "/compute":  # PRD-Q10
            return self._compute_post()
        if parts.path == "/recommendation/act":  # PRD-P09
            return self._recommendation_post()
        if parts.path == atlas_desktop_web.SESSION_POST:  # DSK-02
            return self._desktop_post()
        if parts.path in atlas_screen_web.POST_PATHS:  # UC-036
            return self._send(200, atlas_screen_web.handle(parts.path, self.site.screen))
        if parts.path == "/chat/stop":
            return self._chat_stop()
        if parts.path in ("/chat/pause", "/chat/resume"):  # UC-004
            return self._chat_hold(parts.path.removeprefix("/chat/"))
        if parts.path == "/chat/reply":
            return self._chat_reply()
        if parts.path in (compare_web.STOP_PATH, compare_web.DRAFT_PATH):
            return self._browsing_post(parts.path)
        if parts.path in compare_web.SITES_POSTS:
            return self._sites_post(parts.path)
        if parts.path == "/travel/compare":
            return self._travel_post()
        if parts.path == travel_web.BOOKING_PATH:
            return self._booking_post()
        if parts.path in travel_web.ACTION_PATHS:
            return self._travel_action(parts.path)
        if parts.path in ("/apple/reminder", "/apple/note", "/apple/undo", "/apple/done", "/apple/append"):
            return self._apple_post(parts.path)
        if parts.path == "/settings/rebuild-cache":
            return self._rebuild_cache_post()
        if parts.path in ("/places", "/places/fix"):
            return self._places_post(parts.path)
        if parts.path == "/setup/save":
            return self._setup_save()
        if parts.path == "/setup/choose":  # Settings: one folder button, the Mac's picker chooses it
            return self._setup_choose()
        if parts.path == "/consent/enable":
            return self._consent_post()
        if parts.path == "/setup/notify":  # NOT-01: one kind of notice on or off, kept by the Core
            return self._notify_post()
        if parts.path == "/setup/update":
            return self._update_post()
        if parts.path == "/documents/upload":  # DOC-02: the owner's own upload control (multipart), same rules as /upload
            return self._documents_upload()
        if parts.path == "/index/run":
            return self._index_run_post()
        if parts.path == "/model-choice":
            return self._model_choice_post()
        if parts.path in ("/internet/connect", "/internet/disconnect"):
            return self._internet_post(parts.path == "/internet/connect")
        if parts.path == "/chat":
            return self._chat_post()
        if parts.path == "/home/draft":
            return self._keep_draft()
        if parts.path == "/lookup":
            return self._lookup_post()
        if parts.path == "/file/ask" and self.site.docs is not None:
            return self._file_ask_post()
        if parts.path in ("/compare/review", "/compare/run"):
            return self._compare_post(parts.path)
        if self._wired_post(parts.path):
            return None
        if parts.path != "/upload":
            return self._send(404, b"Not found", "text/plain")
        self._upload(parts.query)

    def _upload(self, query: str) -> None:
        """A document upload: an allowed type, at most 20 MB, a complete body, and a new name (an existing file is never replaced)."""
        name = safe_name(parse_qs(query).get("name", [""])[0])
        if name is None:
            return self._send(400, b"That file type is not supported.", "text/plain")
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > MAX_UPLOAD:
            return self._send(413, b"The file is empty or larger than 20 MB.", "text/plain")
        data = self.rfile.read(length)
        if len(data) != length:  # the body ended early (the client closed): a short file is never published
            return self._send(400, b"The upload was cut short. Nothing was changed; try again.", "text/plain")
        try:
            self.site.add(name, data)
        except FileExistsError:
            return self._send(409, b"A document with this name is already in your folder. Nothing was changed; rename the file to add it.", "text/plain")
        except OSError:  # DOC-02: the folder moved or was replaced by a link; nothing was written
            return self._send(
                409, b"The documents folder is no longer the folder you chose. Nothing was changed; restart Atlas and choose it again.", "text/plain"
            )
        self._send(200, b"ok", "text/plain")

    def _documents_upload(self) -> None:
        """DOC-02: an upload from the Documents page. The same rules as /upload: an allowed type, at most 20 MB, a new name, and a folder that is still the one chosen."""
        try:
            filename, data = uploaded_file(self, "file", MAX_UPLOAD)
        except IncompleteUpload:  # the body ended early: a short file is never published
            return self._send(400, b"The upload was cut short. Nothing was changed; try again.", "text/plain")
        except ValueError:
            return self._send(413, b"The file is empty or larger than 20 MB.", "text/plain")
        name = safe_name(filename)
        if name is None:
            return self._send(400, b"That file type is not supported.", "text/plain")
        try:
            self.site.add(name, data)
        except FileExistsError:
            return self._send(409, b"A document with this name is already in your folder. Nothing was changed; rename the file to add it.", "text/plain")
        except OSError:
            return self._send(
                409, b"The documents folder is no longer the folder you chose. Nothing was changed; restart Atlas and choose it again.", "text/plain"
            )
        self._send(303, b"", "text/plain", {"Location": "/documents?" + urlencode({"notice": f"Added {name} to your documents folder."})})

    def _voice_review(self) -> None:
        """UC-013: an accepted transcript opens the Home composer with the text in it; a refusal answers JSON as before."""
        try:
            form = read_form(self, voice_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, b"The form is too large or not valid. Nothing was used.", "text/plain")
        status, answer = voice_web.review(self.site.speech, form)
        if status == HTTP_OK and self.headers.get("Accept") != "application/json":
            return self._home({}, draft=str(answer["text"]))
        self._send(status, voice_web.read_json((status, answer)), "application/json")

    def _playback_post(self, path: str) -> None:
        try:
            form = read_form(self, voice_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        handler = playback_web.stop_response if path == playback_web.STOP else playback_web.prepare_response
        status, body, kind = handler(self.site.playback, form)
        self._send(status, body, kind)

    def _voice_discard(self) -> None:
        try:
            form = read_form(self, voice_web.MAX_FORM_BYTES)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        status, answer = voice_web.discard(self.site.speech, form)
        self._send(status, voice_web.read_json((status, answer)), "application/json")

    def _desktop_post(self) -> None:
        """DSK-02: the owner turns the desktop session on, pauses, resumes or stops it."""
        notice = atlas_desktop_web.change(self.site.core_link, read_form(self))
        where = atlas_desktop_web.ROUTE + ("?" + urlencode({"notice": notice}) if notice else "")
        self._send(303, b"", "text/plain", {"Location": where})

    def _chat_hold(self, action: str) -> None:
        """UC-004: pause or resume an agent run, then return to its block."""
        task_id = read_form(self).get("task", "")
        link = self.site.core_link
        if link is not None and link.agent_pause(task_id, action):
            return self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"task": task_id})})
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"notice": f"The Core did not {action} the task."})})

    def _chat_stop(self) -> None:
        """UC-009: ask the Core to stop a task at its next safe boundary, then return to the task's block."""
        task_id = read_form(self).get("task", "")
        if chat_web.stop(self.site.core_link, task_id):
            return self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"task": task_id})})
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"notice": "The Core did not stop the task."})})

    def _chat_reply(self) -> None:
        """UC-030: the owner answers a waiting run's question, then returns to the run's block."""
        form = read_form(self)
        task_id = str(form.get("task", ""))
        done = chat_web.reply(self.site.core_link, task_id, str(form.get("q", ""))[:400])
        where = {"task": task_id} if done else {"notice": "The Core did not take that."}
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode(where)})

    def _browsing_post(self, path: str) -> None:
        """BRW-03: stop the sample comparison, or show a review-only draft of one option. Neither sends anything anywhere."""
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        job = str(form.get("job", ""))[:40]
        if path == compare_web.DRAFT_PATH:
            return self._home({}, self.site.browsing.draft(job, str(form.get("option", ""))))
        self.site.browsing.stop(job)
        self._send(303, b"", "text/plain", {"Location": "/home?" + urlencode({"compare": job})})

    def _sites_page(self, block: str) -> None:
        head = "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
        page = f"{head}<title>Atlas signed-in sites</title><style>{_CSS}</style></head><body>{open_shell('settings')}{block}{close_shell()}</body></html>"
        self._send(200, page.encode())

    def _sites_post(self, path: str) -> None:
        """BRW-01: the owner adds, signs in to, reads or signs out of a site."""
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._sites_page(compare_web.sites_post(self.site.sites, path, form))

    def _voice_listen(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > voice_web.MAX_AUDIO_BYTES:
            return self._send(413, voice_web.read_json((413, {"status": "type_instead", "code": "audio_too_long"})), "application/json")
        status, answer = voice_web.listen(self.site.speech, self.rfile.read(length))
        self._send(status, voice_web.read_json((status, answer)), "application/json")

    def _gmail_view(self) -> connections_web.Gmail:
        """UC-027: both Gmail sign-ins (this website's, and the Core's for answers). A local check: nothing is sent to Google."""
        connect, mail = self.site.mail_connect, self.site.mail
        owner, provider = mail_gmail_web.OWNER, mail_gmail_web.PROVIDER
        core_checked, core_account, core_unsaved = mail_gmail_web.core_check(self.site.core_link)
        return connections_web.Gmail(
            core_last_check=core_checked,
            core_account=core_account,
            history_unsaved=core_unsaved or (connect is not None and not connect.history_saved()),
            site="unavailable" if connect is None else connect.status(owner, provider, owner_current=lambda: True),
            core=mail_gmail_web.core_state(self.site.core_link),
            last_check=(None, False) if connect is None else connect.last_check(owner, provider),
            account=None if connect is None else connect.account(owner, provider),
            checked_for=None if connect is None else connect.last_check_account(owner, provider),
            attachment_text=self._attachment_index() is not None,
            can_send=mail is not None and mail.gateway is not None,
        )

    def _mail_ask_post(self) -> None:
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The question is too large or not valid.", "text/plain")
        self._send(200, mail_gmail_web.ask_post(self.site.mail_connect, self.site.core_link, self.site.mail_picks, form))

    def _mail_answers_post(self) -> None:
        """MAIL-09: the owner's click that starts the Core's own Gmail sign-in; Google's page opens in this tab."""
        url = mail_gmail_web.core_sign_in(self.site.core_link)
        if url:
            return self._send(303, b"", "text/plain", {"Location": url})
        self._send(303, b"", "text/plain", {"Location": "/mail/connect?notice=" + quote("The Core did not start the Gmail sign-in.")})

    def _mail_connect_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        url, notice = mail_connect_web.start(self.site.mail_connect, form)
        if url:
            return self._send(303, b"", "text/plain", {"Location": url})
        self._send(303, b"", "text/plain", {"Location": "/mail/connect?notice=" + quote(notice[:200])})

    def mail_post(self, path: str) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if self._drafts_folder_moved():
            return
        if path == "/mail/propose":
            return self._send(200, mail_web.propose_page(self.site.mail, form.get("draft", "")[:80]))
        if path == "/mail/approve":
            notice = mail_web.approve(self.site.mail, form.get("approval", "")[:80])
            return self._send(200, mail_web.drafts_page(self.site.mail, notice))
        notice = mail_web.save_draft(self.site.mail, form)
        return self._send(200, mail_web.drafts_page(self.site.mail, notice, form.get("id", "")[:80]))

    def _drafts_folder_moved(self) -> bool:
        """DOC-02: the drafts kept inside the documents folder are not written or deleted once that path names another folder."""
        mail = self.site.mail
        if mail is None or mail.messages is not None or self.site.folder_unchanged():
            return False
        self._send(409, b"The documents folder is no longer the folder you chose. No draft was changed.", "text/plain")
        return True

    def _wired_get(self, path: str, query: dict) -> bool:
        """The GET routes of the workspaces, Calendar, Actions and mail attachment pages. Returns False for any other path."""
        if path == "/goals":  # UC-051
            self._send(200, atlas_goals_web.page(self.site.core_link, task_id=query.get("task", [""])[0][:64]))
            return True
        if path in WORKSPACE_PAGES:
            self._workspace_get(path, query)
        elif path == "/places/status":
            self._places_status()
        elif path == health_dossier_web.ROUTE:
            self._health_dossier(path, health_dossier_web.from_query(query))
        elif path == attach_web.PREVIEW:
            item = self.site.staged.get(query.get("id", [""])[0])
            found = item is not None and item.picture
            self._send(200 if found else 404, item.picture if item is not None and found else b"Not found", "image/jpeg" if found else "text/plain")
        elif path == atlas_library_web.PICTURE_PATH:
            picture = atlas_library_web.picture(self.site, query.get("f", [""])[0])
            self._send(200 if picture else 404, picture or b"Not found", "image/jpeg" if picture else "text/plain")
        elif path == "/calendar":
            flat = {key: values[0] for key, values in query.items() if values}
            self._send(200, calendar_web.view(flat, self._fetch(), datetime.now().astimezone()))
        elif path == "/actions":
            self._actions_get(query)
        elif path == connections_web.ROUTE:  # CON-01, UC-027
            self._send(200, connections_web.page(self.site.core_link, self._gmail_view()))
        elif path == "/mail/attachment":
            if "ticket" in query:  # MAIL-03: an attachment of a Gmail result
                self._send(200, mail_gmail_web.attachment_page(self.site.mail_connect, self._attachment_index(), query))
                return True
            message_id, name = query.get("id", [""])[0], query.get("name", [""])[0]
            self._send(200, mail_web.attachment_preview(self.site.mail, message_id, name))
        else:
            return False
        return True

    def _wired_post(self, path: str) -> bool:
        """The POST routes of the Health, Finance, Calendar, mail and Actions pages. Returns False for any other path."""
        if path in attach_web.PATHS:
            self._attach_post(path)
        elif path in finance_web.ASK_PATHS:
            self._domain_ask_post(path)
        elif path in home_web.PURCHASE_PATHS:
            self._purchase_post(path)
        elif path in atlas_household_web.POSTS or path.removeprefix(atlas_week_web.ROUTE + "/") in atlas_week_web.OPS:
            self._household_post(path)
        elif path in HEALTH_CORE_PATHS or path in health_dossier_web.PATHS or path in health_web.GOAL_PATHS:
            self._health_post(path)
        elif path in finance_web.POST_PATHS | finance_web.DUPLICATE_PATHS | finance_web.PORTFOLIO_PATHS | finance_web.MONTH_PATHS:
            self._finance_post(path)
        elif path in finance_review_web.POST_PATHS:
            self._finance_review_post(path)
        elif path == CALENDAR_CREATE:
            self._calendar_post(path)
        elif path == "/mail/purge":
            self._send(200, mail_web.drafts_page(self.site.mail, mail_web.purge_attachment_text(self.site.mail)))
        elif path == "/mail/draft/delete":
            self._mail_delete_post()
        elif path in ("/actions/undo", "/actions/approve", "/actions/decline", "/actions/decisions", atlas_task_activity_web.STOP_PATH) or path.startswith(
            "/actions/bulk/"
        ):
            self._actions_post(path)
        else:
            return False
        return True

    def _household_get(self, path: str, query: dict[str, list[str]]) -> bool:
        """UC-065 / UC-066: the week and the household page. False for any other path."""
        if path == atlas_week_web.ROUTE:
            said = atlas_week_web.DONE.get(query.get("done", [""])[0], "")
            self._send(200, atlas_week_web.page(self.site.core_link, _today(), said, query.get("open", [""])[0][:20]))
        elif path == atlas_household_web.ROUTE:
            self._send(200, atlas_household_web.page(self.site.core_link, self._document_names(), _today()))
        else:
            return False
        return True

    def _document_names(self) -> list[str]:
        """The names in the documents folder, to link a receipt, a manual or a quote. No file is opened."""
        return self.site.files() if self.site.docs is not None and self.site.folder_unchanged() else []

    def _household_document(self, name: str) -> attach_web.Attached:
        """One explicitly selected original, read only under the current Documents permission."""
        if not chat_web._documents_allowed(self.site.core_link):
            raise ValueError("Documents are not allowed now, so no original was read.")
        if name not in self._document_names():
            raise ValueError("The selected original is no longer in your documents folder.")
        item = attach_web.from_folder(self.site, name)
        if not chat_web._documents_allowed(self.site.core_link):
            raise ValueError("Documents permission was withdrawn; no original is shown.")
        return item

    def _household_post(self, path: str) -> None:
        """UC-065 / UC-066: one owner change to the week, an item, the shopping list or a project."""
        try:
            form = {key: str(value) for key, value in read_form(self, atlas_household_web.MAX_FORM).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if path in atlas_household_web.POSTS:
            return self._send(200, atlas_household_web.handle(path, form, self.site.core_link, self._document_names(), _today(), read=self._household_document))
        body, target = atlas_week_web.handle(path, form, self.site.core_link, _today())
        if target:
            return self._send(303, b"", "text/plain", {"Location": target})
        self._send(200, body)

    def _domain_ask_post(self, path: str) -> None:
        """PRD-O02: one Finance or Health question over the owner's reviewed lines; the page shows the Core's answer."""
        try:
            form = {key: str(value) for key, value in read_form(self, finance_web.MAX_ASK_FORM).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        post, fetch = self.site.core_post, self.site.core_fetch
        if post is None or fetch is None:
            return self._send(200, self._domain_page("/health" if path == "/health/ask" else "/finance"))
        if path == "/health/ask":
            return self._send(200, self._health_page(asked=finance_web.ask_result("health", form, post)))
        self._send(200, finance_web.ask_screen(path, form, post, fetch))

    def _purchase_post(self, path: str) -> None:
        """UC-023: compare options, work out one purchase's dates, or save the reviewed dates to the inventory."""
        try:
            form = {key: str(value) for key, value in read_form(self, home_web.MAX_PURCHASE_FORM).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._send(200, home_web.handle_purchase(path, form, self.site.core_link))

    def _health_post(self, path: str) -> None:
        """HLT-02 / UC-018: one Health form, sent to the Core. The page shows the Core's answer as the receipt."""
        try:
            form = self._health_form(path)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if path in health_dossier_web.PATHS:
            return self._health_dossier(path, form)
        if path in health_web.GOAL_PATHS:
            return self._health_goal(path, form)
        body = _health_body(path, form)
        answer = self.site.core_post(HEALTH_CORE_PATHS[path], body) if body is not None and self.site.core_post is not None else None
        receipt = {"status": "not_confirmed"} if answer is None else answer
        if self.site.old_pages_closed and path == "/health/import-csv":
            return self._import_page("health", health_web.import_receipt(receipt))
        self._send(200, self._health_page(receipt))

    def _import_page(self, name: str, said: str = "") -> None:
        """The file import behind the "+" of Finance and Health, with what the last import saved."""
        summary = finance_web.finance_summary(self.site.core_fetch) if name == "money" and self.site.core_fetch is not None else None
        currency = str((summary or {}).get("currency") or "EUR")
        self._send(200, atlas_page_web.import_page(name, said, currency))

    def _health_goal(self, path: str, form: dict[str, str]) -> None:
        """SCR-03: save, remove or review nutrition and fitness goals; the Core holds them."""
        summary = health_web.health_summary(self.site.core_fetch)
        said, review = health_web.change_goal(path, form, self.site.core_link, summary)
        self._send(200, self._health_page(goal_said=said, review=review))

    def _health_form(self, path: str) -> dict[str, str]:
        if path != "/health/import-csv":
            limit = health_dossier_web.MAX_FORM if path in health_dossier_web.PATHS else MAX_FORM_BYTES
            return {key: str(value) for key, value in read_form(self, limit).items()}
        return {"csv": _upload_field(self, "file", CSV_UPLOAD_LIMIT)}

    def _finance_post(self, path: str) -> None:
        """FIN-02 / FIN-03: one Finance form, validated and sent by the Finance screen module (it needs the Core and the Core's summary)."""
        try:
            if path == finance_web.STATEMENT_PATH:
                form = statement_form(self)
            else:
                limit = finance_web.MAX_LISTS_BYTES + 1024 if path == "/finance/reconcile" else MAX_FORM_BYTES
                if path in finance_web.PORTFOLIO_PATHS:  # a URL-encoded character is at most three bytes; the Core limits the document itself
                    limit = 3 * finance_web.MAX_SNAPSHOT_BYTES + 1024
                form = {key: str(value) for key, value in read_form(self, limit).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if self.site.old_pages_closed and path == finance_web.STATEMENT_PATH:
            return self._import_page("money", finance_web.import_file(self.site.core_post, form))
        status, body = finance_web.handle(path, form, self.site.core_post, self.site.core_fetch, panels=self.site.core_fetch)
        self._send(status, body)

    def _finance_review_post(self, path: str) -> None:
        """SCR-04: the review's dates, one decision or one scenario; the Core computes and saves."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        self._send(200, finance_review_web.handle(path, form, self.site.core_post, datetime.now().astimezone().date()))

    def _calendar_post(self, path: str) -> None:
        """CAL-01: the create form. The Core's calendar.create is the only write; without a Core connection nothing is saved."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        act = link.calendar_act if link is not None else (lambda _name, _payload: None)
        status, body = calendar_web.handle(path, form, self._fetch(), act, datetime.now().astimezone())
        self._send(status, body)

    def _mail_delete_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        if self._drafts_folder_moved():
            return
        notice = mail_web.delete_draft(self.site.mail, str(form.get("id", "")))
        self._send(200, mail_web.drafts_page(self.site.mail, notice))

    def _actions_get(self, query: dict) -> None:
        """UC-015: the receipts page, one Core page at a time (cursor from the page's own links)."""
        link = self.site.core_link
        cursor, receipt = query.get("cursor", [""])[0][:64], query.get("receipt", [""])[0][:16]  # one named receipt, when linked to
        receipts = None if link is None else link.receipts_page("", receipt) if receipt else link.receipts_page(cursor)
        self._actions_send(receipts, query.get("notice", [""])[0][:200], selected_task=query.get("task", [""])[0][:64], view=query.get("view", [""])[0])

    def _actions_send(
        self, receipts: dict | None, notice: str = "", bulk: dict | None = None, search: str = "", selected_task: str = "", view: str = ""
    ) -> None:
        """The Actions page: the approval queue (PRD-4-01), the receipts, the decision history and the bulk forms."""
        link = self.site.core_link
        approvals = home_web.approvals_panel(link) if link is not None else ""
        decisions = home_web.decisions_panel(link, search) if link is not None and (search or view == "decisions") else ""
        bulk = {} if view == "bulk" and bulk is None else bulk
        tasks = atlas_task_activity_web.panel(link, selected_task)
        self._send(200, home_web.actions_page(link is not None, receipts, notice, bulk, approvals, decisions, tasks=tasks))

    def _actions_post(self, path: str) -> None:
        """UC-015 undo, and the UC-035 bulk steps. Each is one signed Core call; the page then shows the Core's answer."""
        try:
            form = {key: str(value) for key, value in read_form(self).items()}
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        if path == atlas_task_activity_web.STOP_PATH:
            task = form.get("task", "")[:64]
            text = atlas_task_activity_web.stop(link, task)
            return self._send(303, b"", "text/plain", {"Location": "/actions?" + urlencode({"task": task, "notice": text})})
        if path in ("/actions/approve", "/actions/decline"):
            text = home_web.decide(link, form, approve=path == "/actions/approve")
            return self._send(303, b"", "text/plain", {"Location": "/actions?" + urlencode({"notice": text})})
        if path == "/actions/decisions":
            receipts = link.receipts_page() if link is not None else None
            return self._actions_send(receipts, search=form.get("query", "").strip()[:120])
        if path == "/actions/undo":
            reply = link.undo(form.get("action_id", "")) if link is not None else None
            done = reply is not None and reply.get("status") == "done"
            text = "Undone." if done else "Not undone: the Core refused it or it cannot be undone now."
            return self._send(303, b"", "text/plain", {"Location": "/actions?" + urlencode({"notice": text})})
        op = path.removeprefix("/actions/bulk/")
        body = home_web.bulk_body(op, form) if op in home_web.BULK_OPS else None
        reply = link.bulk(home_web.BULK_OPS[op], body) if link is not None and body is not None else None
        receipts = link.receipts_page() if link is not None else None
        self._actions_send(receipts, "" if reply is not None else "The Core did not run that. Nothing was changed.", reply, view="bulk")

    def _workspace_get(self, path: str, query: dict) -> None:
        if path == atlas_library_web.ROUTE:
            return self._send(200, atlas_library_web.browser_page(self.site, query))
        if path == "/photos/image":  # UC-026: the selected photo, large
            return self._send(*thumb_response(self.site, query, atlas_photos.LARGE_SIZE))
        self._photo_page(path, view={**self._photo_query(query), "f": query.get("f", [""])[0]}, notice=query.get("notice", [""])[0][:200])

    @staticmethod
    def _photo_query(query: dict) -> dict[str, str]:
        """The album, year, place, folder, event and page the owner is browsing."""
        return {key: query[key][0][:200] for key in atlas_photos.VIEW_KEYS if key in query}

    def _workspace_post(self, path: str) -> None:
        if path == "/photos/act":
            return self._photo_act()
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > atlas_library_web.MAX_SELECTION_BYTES:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        self._send(303, b"", "text/plain", {"Location": atlas_library_web.collection_post(self.site, form)})

    def _photo_page(self, path: str, body: str = "", view: dict[str, str] | None = None, notice: str = "") -> None:
        site, title = self.site, PHOTO_PAGES.get(path, "Review the exact files")
        refresh = "<meta http-equiv='refresh' content='2'>" if path == "/photos/changes" and site.photo_change.running else ""
        try:
            if path == "/photos/trash":
                body = atlas_photos.trash_view(site.photos)
            elif path == "/photos/changes":
                body = atlas_photos.changes_view(site.photos, site.photo_change)
            elif path == "/photos/duplicates":
                library = _photo_catalogue(site)
                body = photo_coverage(library) + atlas_photos.duplicates_view(library.photos, load_labels(site.photos), view)
            elif path == "/photos/places":
                library = _photo_catalogue(site)
                body = photo_coverage(library) + atlas_photo_curator.places(library.photos)
            elif path == "/photos/curator":
                library = _photo_catalogue(site)
                body = photo_coverage(library) + atlas_photo_curator.curator(
                    site.photos, library.photos, {k: v for k, v in (view or {}).items() if k in ("album", "year", "place", "folder", "event")}
                )
            elif path == "/photos/view":
                body = atlas_photos.photo_view(site.photos, _all_photos(site), load_labels(site.photos), view or {})
        except atlas_photos.WorkspaceError as error:
            body = f"<p role='alert'>{html.escape(str(error))}</p>"
        body = (f"<p role='status'>{html.escape(notice)}</p>" if notice else "") + body
        back = "" if path == "/photos/view" and "class='viewer'" in body else "<p><a href='/photos/index'>Back to photos</a></p>"
        page = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"{refresh}<title>Atlas {title.lower()}</title><style>{_CSS}</style></head><body>{open_shell('photos')}<h1>{title}</h1>"
            f"{back}{body}{close_shell()}</body></html>"
        )
        self._send(200, page.encode())

    def _photo_act(self) -> None:
        """One workspace action. A move, copy, rename or trash is only reviewed here; a second, single-use confirmation does it."""
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > atlas_library_web.MAX_SELECTION_BYTES:
            return self._send(400, b"The form is empty or too large.", "text/plain")
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        if self.site.scan.snapshot()["status"] == "running":
            return self._send(409, b"A photo scan is running. Stop it or wait, then try again. Nothing was changed.", "text/plain")
        photos = _all_photos(self.site)
        try:
            with self.site.lock:
                notice, review = atlas_photos.act(self.site.photos, photos, self.site.photo_reviews, form, self.site.photo_change)
        except (atlas_photos.WorkspaceError, LabelError) as error:
            notice, review = str(error), ""
        except OSError:
            notice, review = "The file could not be changed. Check the trash page: nothing was deleted.", ""
        if review:
            return self._photo_page("/photos/act", review)
        file = form.get("f", [""])[0]
        if self.site.photo_change.running:
            back = "/photos/changes?"
        elif form.get("from") == ["view"] and (self.site.photos / file).is_file():  # stay on the open photo while it is still there
            back = "/photos/view?f=" + quote(file) + "&"
        else:
            back = "/photos/index?"
        self._send(303, b"", "text/plain", {"Location": back + "notice=" + quote(notice[:200])})

    def photos_post(self, path: str) -> None:  # noqa: PLR0911 (one exit per refusal or redirect)
        def back(notice: str) -> None:
            self._send(303, b"", "text/plain", {"Location": "/photos/index?notice=" + quote(notice[:200])})

        def photos_page() -> None:  # the scan's one button lives on the Photos page, so a scan returns there
            self._send(303, b"", "text/plain", {"Location": "/pages/photos"})

        if path == "/photos/import-catalogue":
            if self.site.scan.snapshot()["status"] == "running" or self.site.photo_change.running:
                return back("Wait for the current photo job before loading a saved catalogue batch.")
            return back(atlas_photos.import_legacy(self.site.photos))
        if path == "/photos/scan":
            if atlas_photos.legacy_has_more(self.site.photos):
                return back("Use the remaining saved historical catalogue batches before starting a full scan.")
            if self.site.photo_change.running:
                return back("A photo change is still running. Wait for it, then scan.")
            start_scan(self.site.photos, self.site.scan, use_clip=self.site.save_topics)  # a scan already running is left running
            return photos_page()
        if path == "/photos/stop":
            self.site.scan.stop_requested.set()
            return photos_page()
        try:
            form = read_form(self)
            change_label(self.site.photos, form.get("file", ""), form.get("label", ""), add=form.get("action") == "add")
        except (LabelError, ValueError) as error:
            return back(str(error))
        back("Label saved." if form.get("action") == "add" else "Label removed.")


def _upload_field(handler, field: str, limit: int) -> str:
    """The text of one file field of a multipart form. Refused (ValueError) when the body is empty or larger than `limit`."""
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0 or length > limit:
        raise ValueError("The file is empty or too large.")
    raw = handler.rfile.read(length)
    head = b"Content-Type: " + (handler.headers.get("Content-Type", "") or "").encode("ascii", "replace") + b"\r\n\r\n"
    message = email.message_from_bytes(head + raw, policy=email_default)
    for part in message.iter_parts():
        if part.get_param("name", header="content-disposition") == field:
            return part.get_payload(decode=True).decode("utf-8", "replace")
    return ""


class IncompleteUpload(ValueError):
    """The request body ended before its declared length: the client closed early, so nothing is saved."""


def uploaded_file(handler, field: str, limit: int) -> tuple[str, bytes]:
    """One file field of a multipart form: its file name as sent and its bytes. Refused (ValueError) when the body is empty or larger than `limit`, and (IncompleteUpload) when it ends early."""
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0 or length > limit:
        raise ValueError("The file is empty or too large.")
    raw = handler.rfile.read(length)
    if len(raw) != length:
        raise IncompleteUpload("The upload was cut short.")
    head = b"Content-Type: " + (handler.headers.get("Content-Type", "") or "").encode("ascii", "replace") + b"\r\n\r\n"
    message = email.message_from_bytes(head + raw, policy=email_default)
    for part in message.iter_parts():
        if part.get_param("name", header="content-disposition") == field:
            payload = part.get_payload(decode=True)
            return str(part.get_filename() or ""), payload if isinstance(payload, bytes) else b""
    raise ValueError("No file was sent.")


def multipart_parts(handler, limit: int) -> dict[str, bytes]:
    """Every field of a multipart form as bytes, keyed by field name. Refused (ValueError) when the body is empty or larger than `limit`."""
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0 or length > limit:
        raise ValueError("The form is empty or too large.")
    raw = handler.rfile.read(length)
    head = b"Content-Type: " + (handler.headers.get("Content-Type", "") or "").encode("ascii", "replace") + b"\r\n\r\n"
    message = email.message_from_bytes(head + raw, policy=email_default)
    parts: dict[str, bytes] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if isinstance(name, str):
            parts[name] = part.get_payload(decode=True) or b""
    return parts


def statement_form(handler) -> dict[str, str]:
    """FIN-03: the bank statement form. The chosen file (or the pasted text) becomes content_base64; the file's bytes are never echoed."""
    parts = multipart_parts(handler, STATEMENT_UPLOAD_LIMIT)
    content = parts.get("file") or parts.get("paste", b"")
    form = {key: value.decode("utf-8", "replace") for key, value in parts.items() if key not in ("file", "paste")}
    form["content_base64"] = base64.b64encode(content).decode("ascii") if content else ""
    return form


def _health_body(path: str, form: dict[str, str]) -> dict[str, Any] | None:
    """The Core's request body for one Health form. Ids are fresh per submission, so a repeat is a new record the Core checks."""
    if path == "/health/import-csv":
        return {"csv": form.get("csv", "")}
    if path == "/health/import/apple-export":
        return {"path": form.get("path", ""), "first": form.get("first", ""), "last": form.get("last", "")}
    if path == "/health/readings":
        keys = ("observed_at", "measure", "unit", "value")
        return {"id": "hlt-" + secrets.token_hex(12), **{key: form.get(key, "") for key in keys}, "basis": form.get("basis", "measured")}
    if path == "/health/medication-log":
        return {"id": "med-" + secrets.token_hex(12), "recorded_at": form.get("recorded_at", ""), "name": form.get("name", ""), "note": form.get("note", "")}
    if path == "/health/medication-log/remove":
        return {"id": form.get("id", "")}
    return None


def _mac_speech() -> SpeechInput | None:
    """The Mac's on-device recogniser when this computer has one and the owner has allowed speech recognition; otherwise None (typing only)."""
    if sys.platform != "darwin":
        return None
    try:
        recogniser = MacSpeechRecogniser()
    except Exception:  # noqa: BLE001 - no framework or no permission means typing only; nothing is shown
        return None
    return SpeechInput(recogniser) if recogniser.on_device else None


def _drafts(docs: Path) -> mail_web.MailSite | None:
    """MAIL-04 to MAIL-06: encrypted drafts, and the encrypted attachment text store only once it is qualified (G-O18; off now). No mail is read
    here. Sending needs `mail_web.SENDER`, which is None. Off without the Keychain key."""
    try:
        mail = mail_web.drafts_only(docs / ".atlas-drafts", sender=mail_web.SENDER)
        mail.index = mail_web.attachment_index(docs / ".atlas-attachment-text")
        return mail
    except (KeychainError, OSError, ValueError):
        print("Mail drafts are off: the website's Keychain key is not available on this computer.")
        return None


def _existing_host_plan(options, docs: Path, photos: Path | None) -> atlas_host_plan.HostPlan | None:
    """Review-only plan from the existing local Core link; never installs anything."""
    socket = Path(options.core_socket).resolve()
    key = Path(options.core_key).resolve()
    if socket.name != "core.sock" or key != socket.parent / "website.key":
        return None
    return atlas_host_plan.HostPlan(Path(sys.executable).absolute(), socket.parent, Path(__file__).resolve(), docs, photos)


def _open_sign_in_link(options, link: str) -> None:
    if options.open:  # the Mac launcher opens the site in the browser, so the owner does not copy the link
        import webbrowser

        webbrowser.open(link.replace("/?token=", "/settings?token=") if options.setup else link)


def main() -> int:  # noqa: PLR0915 - the start-up steps in order
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--docs", default="atlas-docs", help="folder for your documents (created if missing)")
    parser.add_argument("--no-index", action="store_true", help="do not save visual and text-in-picture data (every search reads the photos again)")
    parser.add_argument("--records", help="the folder of sealed Health and Finance exports (plain-records, from scripts/export_local_records.py)")
    parser.add_argument("--core-socket", help="the Core's local socket: Health, Finance and Travel read the Core through it (needs --core-key)")
    parser.add_argument("--core-key", help="the owner's private key file for the Core (mode 600; created when the owner enrols this website)")
    parser.add_argument("--open", action="store_true", help="open the sign-in link in the browser when the site starts")
    parser.add_argument("--setup", action="store_true", help="open the Setup page (folders) instead of the home page")
    parser.add_argument("--photos", help="the photo folder, which may hold sub-folders (default: the documents folder)")
    options = parser.parse_args()
    if bool(options.core_socket) != bool(options.core_key):
        parser.error("--core-socket and --core-key go together")
    docs = Path(options.docs).resolve()
    docs.mkdir(parents=True, exist_ok=True)
    photos = Path(options.photos).resolve() if options.photos else None
    if photos is not None:
        photos.mkdir(parents=True, exist_ok=True)
    site = Site(docs, save_topics=not options.no_index, photos=photos)
    site.old_pages_closed = True
    site.speech = _mac_speech()
    # UC-060: playback only from a host-qualified installed offline renderer for this platform; otherwise None and Hear stays disabled
    site.playback, _ = speech_playback.qualify(speech_playback.PROFILES, sys.platform, playback_web.answer_resolver(lambda: site.core_link))
    try:  # SEC-06: saved photo data and owner labels are sealed with a key from the Keychain; without it they stay off
        atlas_cache_box.activate(atlas_cache_box.key_from_keychain())
    except (KeychainError, OSError, ValueError):
        print("Owner labels and saved photo data are off: the website's Keychain key is not available on this computer.")
    threading.Thread(target=atlas_photos.take_over_legacy, args=(site.photos,), daemon=True, name="atlas-earlier-photos").start()
    # UC-027: the time only, sealed in protected storage. Built after the key is activated, so existing sealed history loads on restart.
    kept = mail_connect_web.kept_sign_in(Path(options.core_socket).parent) if options.core_socket else None
    site.mail_connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch(), history=mail_connect_web.history_store()), sign_in=kept)
    if kept is not None:
        mail_connect_web.stay_connected(site.mail_connect)
    site.mail = _drafts(docs)
    local = atlas_local_records.open_exports(Path(options.records).resolve() if options.records else None)
    site.core_fetch, site.core_post = local.fetch, local.post  # Health and Finance: from the exported files; Travel: always
    if options.core_socket:
        try:
            link = atlas_core_link.connect(Path(options.core_socket), Path(options.core_key))
        except atlas_core_link.LinkError as error:
            parser.error(str(error))
        site.core_fetch, site.core_post, site.core_link = link.fetch, link.post, link
        site.host_plan = _existing_host_plan(options, docs, photos)
        site.tool_model = mail_gmail_web.local_tool_model(link)  # CHAT-01 / MAIL-09: the installed local model, when the Core lists one
    Handler.site = site
    server = BoundedThreadingHTTPServer((HOST, PORT), Handler)
    _install_stop_signal(server)
    link = f"http://{HOST}:{PORT}/?token={site.token}"
    print(f"Atlas is running. Open this link once:  {link}\nYour documents folder: {docs}\nStop with Ctrl-C.")
    _open_sign_in_link(options, link)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        site.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
