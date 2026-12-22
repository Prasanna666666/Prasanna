"""Atlas, local website. Search your own documents with exact excerpts and page locators. No AI model is used: results are the passages that match.

Serves on 127.0.0.1 only. Sign-in is a random token printed at start; open the printed link once and the browser keeps it in a cookie.
Your documents stay in a folder on this machine (default ./atlas-docs); the search reads the files each time and keeps no index of documents (photo data is saved only in `.atlas-cache/` inside the documents folder, sealed with a key from the Mac's Keychain, and `--no-index` turns that off).
Run from the repository root:  python3 core/tools/atlas_web.py [--docs FOLDER] [--save-topics]
"""

from __future__ import annotations

import argparse
import contextlib
import html
import re
import secrets
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_apple_web as apple_web  # noqa: E402
import atlas_cache_box  # noqa: E402
import atlas_chat_web as chat_web  # noqa: E402
import atlas_consent_web as consent_web  # noqa: E402
import atlas_core_link  # noqa: E402
import atlas_finance_web as finance_web  # noqa: E402
import atlas_health_web as health_web  # noqa: E402
import atlas_home_web as home_web  # noqa: E402
import atlas_local_records  # noqa: E402
import atlas_mail_connect_web as mail_connect_web  # noqa: E402
import atlas_mail_gmail_web as mail_gmail_web  # noqa: E402
import atlas_mail_web as mail_web  # noqa: E402
import atlas_timeline_web as timeline_web  # noqa: E402
import atlas_travel_web as travel_web  # noqa: E402
import atlas_voice_web as voice_web  # noqa: E402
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
from atlas_photos import (  # noqa: E402
    PhotoResult,
    fast_content_search,
    fast_text_search,
)
from atlas_photos import albums as photo_albums  # noqa: E402
from atlas_photos import duplicates as photo_duplicates  # noqa: E402
from atlas_photos import events as photo_events  # noqa: E402
from atlas_photos import search as photo_search  # noqa: E402
from atlas_photos import thumbnail as photo_thumbnail  # noqa: E402
from atlas_query import MAX_QUERY_CHARS, QueryError, matches  # noqa: E402
from atlas_search import search as folder_search  # noqa: E402

from atlas_core.macos import KeychainError  # noqa: E402
from atlas_core.provider_mail_connect import ProviderMailConnect  # noqa: E402
from atlas_core.provider_mail_search import ProviderMailSearch  # noqa: E402
from atlas_core.provider_mail_session import ProviderMailSession  # noqa: E402
from atlas_core.speech import SpeechInput  # noqa: E402
from atlas_core.speech_mac import MacSpeechRecogniser  # noqa: E402

sys.path[:0] = [str(ROOT / "src"), str(ROOT.parent / "kit" / "src"), str(ROOT / "client"), str(ROOT / "tests")]
HOST, PORT = "127.0.0.1", 8765
# The only static files the site serves: the two fonts shipped in the repository. Nothing else under core/tools/static is reachable.
FONT_FILES = {
    "/static/fonts/inter-latin-wght.woff2": ROOT / "tools" / "static" / "fonts" / "inter-latin-wght.woff2",
    "/static/fonts/fraunces-latin-wght.woff2": ROOT / "tools" / "static" / "fonts" / "fraunces-latin-wght.woff2",
}
MAX_UPLOAD = 20 * 1024 * 1024
MAX_SHOWN_HITS = 200  # the page shows at most this many matching lines; the total is always stated
ALLOWED = {".txt", ".md", ".pdf", ".docx"}
COOKIE = "atlas_token"
PLAIN_FAILURE = b"Something went wrong inside Atlas. Nothing was changed. Try again, or restart Atlas if it keeps happening."


def safe_name(raw: str) -> str | None:
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(raw).name).strip(" .")
    return name if name and Path(name).suffix.lower() in ALLOWED else None


class Site:
    """The owner's document folder. Search reads the files each time (no index, no cache), so the folder is the only state."""

    def __init__(self, docs: Path, save_topics: bool = True) -> None:
        self.docs, self.lock, self.save_topics = docs, threading.Lock(), save_topics
        self.token = secrets.token_urlsafe(16)
        self.scan = ScanJob()
        self.speech: SpeechInput | None = None  # the on-device recogniser for voice input; None until one is available on this computer
        self.mail: mail_web.MailSite | None = None  # None until a mail source is connected on this computer
        self.core_fetch: Callable[[str], dict | None] | None = (
            None  # the signed Core API for Health, Finance and Travel; None until the owner signs this website in
        )
        self.core_post: Callable[[str, dict], dict | None] | None = None  # the signed Core API for sending a Travel comparison; None until signed in
        self.core_link: atlas_core_link.CoreLink | None = None  # the signed link for the consent page; None until the owner signs this website in

    def add(self, name: str, data: bytes) -> None:
        """Store a new document. An existing file of that name is never replaced: the exclusive create raises FileExistsError and the
        original bytes stay as they were (DOC-02)."""
        with self.lock, open(self.docs / name, "xb") as handle:
            handle.write(data)

    def files(self) -> list[str]:
        return sorted(p.name for p in self.docs.iterdir() if p.is_file() and safe_name(p.name))

    def search(self, query: str):
        with self.lock:
            return folder_search(self.docs, query)

    def close(self) -> None:
        return


def render_results(query: str, result) -> str:
    if result.state == "refused":
        return f"<h2>Results for “{html.escape(query)}”</h2><p role='alert'><strong>Search not run:</strong> {html.escape(result.reason)}</p>"
    shown = result.hits[:MAX_SHOWN_HITS]
    items = (
        "".join(
            f"<li><strong>{html.escape(h.file)}</strong>, {html.escape(h.where)} {html.escape(str(h.line))}<br>{html.escape(h.excerpt)}</li>" for h in shown
        )
        or "<li>No matches.</li>"
    )
    if len(result.hits) > MAX_SHOWN_HITS:
        items += f"<li><em>Showing the first {MAX_SHOWN_HITS} of {len(result.hits)} matching lines. Add words or use quotes to narrow the search.</em></li>"
    notes = ""
    if result.unreadable:
        notes += "<p><small>Could not read as text: " + html.escape(", ".join(result.unreadable)) + "</small></p>"
    if result.skipped:
        notes += "<p><small>Too large, skipped: " + html.escape(", ".join(result.skipped)) + "</small></p>"
    return f"<h2>Results for “{html.escape(query)}”</h2>{notes}<ul>{items}</ul>"


def render(site: Site, query: str, result: dict | None, notice: str, core_html: str | None = None) -> bytes:
    files = "".join(f"<li class='card'>{html.escape(n)}</li>" for n in site.files()) or "<li class='empty'>No documents yet. Add one below.</li>"
    shown = core_html if core_html is not None else (render_results(query, result) if result is not None else "")
    banner = f"<p class='card' role='status'>{html.escape(notice)}</p>" if notice else ""
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas</title><style>"
        + _CSS
        + "</style></head><body>"
        + open_shell("search")
        + "<h1>Search</h1><p class='lead'>Find the passages in your own documents, with where each one is. No AI model is used.</p>"
        f"{banner}<search><form method='get' action='/' role='search'><input type='search' name='q' value='{html.escape(query)}' aria-label='Search your documents' autofocus>"
        " <button type='submit'>Search</button></form></search>"
        f"{shown}<h2>Your documents</h2><ul class='list'>{files}</ul>"
        "<h2>Add a document</h2><div class='card'><p><small>Text, Markdown, PDF or Word, up to 20 MB.</small></p>"
        "<input type='file' id='f' accept='.txt,.md,.pdf,.docx' aria-label='Choose a document'> <button id='u'>Add</button> <span id='s' role='status'></span></div>"
        "<script>document.getElementById('u').onclick=async()=>{const f=document.getElementById('f').files[0],s=document.getElementById('s');"
        "if(!f){s.textContent='Choose a file first.';return}s.textContent='Adding...';"
        "const r=await fetch('/upload?name='+encodeURIComponent(f.name),{method:'POST',body:f});"
        "if(r.ok){location.href='/?added='+encodeURIComponent(f.name)}else{s.textContent='Could not add it: '+(await r.text())}};</script>"
        + close_shell()
        + "</body></html>"
    )
    return page.encode()


MAX_FORM_BYTES = 4096
PROPOSAL_PREVIEW = 8


def label_text(photo, labels: dict) -> str:
    own = labels.get(photo.digest, [])
    return f"<br>label: {html.escape(', '.join(own))}" if own else ""


def _all_photos(site) -> list:
    with site.lock:
        return photo_search(site.docs).photos


def read_form(handler) -> dict:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    if length <= 0 or length > MAX_FORM_BYTES:
        raise ValueError("The form is empty or too large.")
    return {k: v[0] for k, v in parse_qs(handler.rfile.read(length).decode("utf-8", "replace")).items()}


def time_left(seconds: int | None) -> str:
    """The scan's time estimate in words; no number is shown until the scan has measured enough to support one."""
    if seconds is None:
        return "Working out how long this will take."
    if seconds < 60:  # noqa: PLR2004  (one minute)
        return "Less than a minute left."
    minutes = round(seconds / 60)
    return f"About {minutes} minute{'s' if minutes != 1 else ''} left."


def render_index(site, notice: str = "") -> bytes:
    """Library page: scan status and controls, saved-data counts, proposed albums, owner labels."""
    job = site.scan.snapshot()
    running = job["status"] == "running"
    refresh = "<meta http-equiv='refresh' content='3'>" if running else ""
    status_html = (
        f"<p><strong>Scan: {html.escape(job['status'])}</strong>"
        f" · {job['done']} of {job['total']} photos checked · {job['computed']} worked on · {job['reused']} already saved"
        f" · unreadable {job['unreadable']} · too large {job['skipped']}</p>"
    )
    if running:
        status_html += f"<p role='status'>{html.escape(time_left(job['eta_seconds']))}</p>"
    if job["started"]:
        finished = f" · finished {html.escape(job['finished'])}" if job["finished"] else ""
        status_html += f"<p><small>Started {html.escape(job['started'])}{finished}</small></p>"
    if job["error"]:
        status_html += f"<p role='alert'>The scan stopped with an error: {html.escape(job['error'])}</p>"
    controls = (
        "<form method='post' action='/photos/stop'><button type='submit'>Stop scan</button></form>"
        if running
        else "<form method='post' action='/photos/scan'><button type='submit'>Scan all photos</button></form>"
    )
    photos = _all_photos(site)
    records = build_records(site.docs, photos)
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
            f"<small>{html.escape(', '.join(f.rsplit('/', 1)[-1] for f in p['files'][:PROPOSAL_PREVIEW]))}{' …' if len(p['files']) > PROPOSAL_PREVIEW else ''}</small></li>"
            for p in proposals
        )
        or "<li>No proposals yet.</li>"
    )
    notice_html = f"<p role='status'>{html.escape(notice)}</p>" if notice else ""
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"{refresh}<title>Atlas photo library</title><style>" + _CSS + "</style></head><body>" + open_shell("photos") + ""
        "<h1>Photo library</h1><p><a href='/photos'>Back to photo search</a></p>"
        f"{notice_html}{status_html}{controls}"
        f"<h2>Saved data</h2>{counts_html}"
        "<h2>Proposed albums</h2><p><small>Proposals only. Nothing is moved, copied or saved as an album.</small></p>"
        f"<ul>{proposal_html}</ul>"
        "<h2>Owner labels</h2>"
        "<form method='post' action='/photos/label'>"
        "<label>File name <input name='file' required placeholder='holiday/beach.jpg'></label> "
        "<label>Label <input name='label' maxlength='40' required placeholder='holiday'></label> "
        "<button name='action' value='add' type='submit'>Add label</button> "
        "<button name='action' value='remove' type='submit'>Remove label</button></form>" + close_shell() + "</body></html>"
    )
    return page.encode()


def render_photos(site, query: dict) -> bytes:
    def first(key: str) -> str:
        return query.get(key, [""])[0].strip()[:MAX_QUERY_CHARS]

    filters = {"since": first("since"), "until": first("until"), "kind": first("kind")}
    notes = ""
    try:
        result = photo_search(site.docs, first("q"), place_query=first("place"), **filters)
        if first("text"):
            found = fast_text_search(site.docs, first("text"), save=site.save_topics, **filters)
            result.photos = [p for p in result.photos if p.file in {f.file for f in found}]
        if first("what"):
            ranked = dict(fast_content_search(site.docs, first("what"), limit=20, save=site.save_topics, **filters))
            result.photos = sorted((p for p in result.photos if p.file in ranked), key=lambda p: ranked[p.file], reverse=True)
    except QueryError as error:
        result = PhotoResult("no_results", [], [], [])
        notes = f"<p role='alert'><strong>Search not run:</strong> {html.escape(str(error))}</p>"
    labels = load_labels(site.docs)
    if first("label"):
        result.photos = [p for p in result.photos if matches(first("label"), " ".join(labels.get(p.digest, [])))]
    sections = []
    for event, photos in photo_events(result.photos).items():
        cards = "".join(
            f"<figure><img src='/thumb?f={quote(p.file)}' alt='{html.escape(p.file)}' loading='lazy' width='120' height='120'>"
            f"<figcaption>{html.escape(p.file.rsplit('/', 1)[-1])}<br><small>{html.escape(p.source)} date{label_text(p, labels)}</small></figcaption></figure>"
            for p in photos
        )
        sections.append(f"<h2>Event: {html.escape(event)}</h2><div class='grid'>{cards}</div>")
    in_events = {p.file for group in photo_events(result.photos).values() for p in group}
    for album, album_photos in photo_albums(result.photos).items():
        shown_here = [p for p in album_photos if p.file not in in_events]
        if not shown_here:
            continue
        cards = "".join(
            f"<figure><img src='/thumb?f={quote(p.file)}' alt='{html.escape(p.file)}' loading='lazy' width='120' height='120'>"
            f"<figcaption>{html.escape(p.file.rsplit('/', 1)[-1])}<br><small>{html.escape(p.taken[:10])} · {html.escape(p.kind)}{' · ' + html.escape(p.place) if p.place else ''}{label_text(p, labels)}</small></figcaption></figure>"
            for p in shown_here
        )
        sections.append(f"<h2>{html.escape(album or 'Top folder')}</h2><div class='grid'>{cards}</div>")
    if first("what"):  # UC-026: a ranked guess from a picture model is labelled as inference wherever it is shown
        sections.insert(
            0,
            "<p role='note'><strong>Visual guess:</strong> these pictures are ranked by a picture model's guess of “"
            + html.escape(first("what"))
            + "”. The ranking is an inference, not a fact about the picture.</p>",
        )
    body = "".join(sections) or "<p>No photos match.</p>"
    dupes = photo_duplicates(result.photos)
    dupe_html = "<h2>Duplicates (same bytes)</h2><ul>" + "".join(f"<li>{html.escape(', '.join(group))}</li>" for group in dupes) + "</ul>" if dupes else ""
    if result.unreadable:
        notes += "<p><small>Could not read as images: " + html.escape(", ".join(result.unreadable)) + "</small></p>"
    if result.skipped:
        notes += "<p><small>Too large, skipped: " + html.escape(", ".join(result.skipped)) + "</small></p>"
    kinds = "".join(f"<option value='{k}'{' selected' if first('kind') == k else ''}>{k}</option>" for k in ("jpeg", "png", "gif", "webp"))
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas photos</title><style>" + _CSS + "</style></head><body>" + open_shell("photos") + ""
        '<h1>Photos</h1><p><a href="/photos/index">Library, scan and albums</a> · <a href="/photos/timeline">Timeline by month</a></p><p><em>Search by file name and date, by words written inside pictures (AND, OR, -exclude, "exact phrase", (groups), word*), and by a ranked guess of what a picture shows.</em></p>'
        f"<form method='get' action='/photos'><input name='q' value='{html.escape(first('q'))}' aria-label='File name' placeholder='File name, e.g. beach OR holiday -2019'>"
        f"<input name='place' value='{html.escape(first('place'))}' aria-label='Place' placeholder='Place (nearest city)'>"
        f"<input name='text' value='{html.escape(first('text'))}' aria-label='Words written in the picture' placeholder='Words in picture, e.g. boiler service OR invoice'>"
        f"<input name='label' value='{html.escape(first('label'))}' aria-label='Owner label' placeholder='Label, e.g. holiday OR family'>"
        f"<input name='what' value='{html.escape(first('what'))}' aria-label='What the picture shows' placeholder='What it shows (ranked guess)'>"
        f"<input type='date' name='since' value='{html.escape(first('since'))}' aria-label='From date'>"
        f"<input type='date' name='until' value='{html.escape(first('until'))}' aria-label='To date'>"
        f"<select name='kind' aria-label='File type'><option value=''>Any type</option>{kinds}</select>"
        "<button type='submit'>Find</button></form>"
        f"{notes}{body}{dupe_html}<p><a href='/'>Back to search</a></p>" + close_shell() + "</body></html>"
    )
    return page.encode()


def thumb_response(site, query: dict) -> tuple[int, bytes, str]:
    try:
        return 200, photo_thumbnail(site.docs, query.get("f", [""])[0]), "image/jpeg"
    except (ValueError, OSError):
        return 404, b"Not found", "text/plain"


class Handler(BaseHTTPRequestHandler):
    site: Site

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
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _cookie_ok(self) -> bool:
        jar = self.headers.get("Cookie", "")
        return any(part.strip() == f"{COOKIE}={self.site.token}" for part in jar.split(";"))

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def _domain_page(self, path: str) -> bytes:
        if path == "/health":
            return health_web.health_page(health_web.health_summary(self.site.core_fetch))
        if path == "/travel":
            return travel_web.travel_page({}, None, connected=self.site.core_post is not None)
        return finance_web.finance_page(finance_web.finance_summary(self.site.core_fetch))

    def _chat_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The question is too large or not valid.", "text/plain")
        task_id = chat_web.start(self.site.core_link, str(form.get("q", "")))
        if task_id is None:
            return self._send(303, b"", "text/plain", {"Location": "/?" + urlencode({"notice": "The Core did not take the question."})})
        self._send(303, b"", "text/plain", {"Location": "/?" + urlencode({"task": task_id})})

    def _index_run_post(self) -> None:
        link = self.site.core_link
        reply = link.post("/v1/index/run", {}) if link is not None else None
        text = "Indexing started. New and changed files appear as it runs." if reply is not None else "The Core did not start indexing."
        self._send(303, b"", "text/plain", {"Location": "/home?notice=" + quote(text)})

    def _consent_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        link = self.site.core_link
        source = str(form.get("source", ""))
        reply = link.enable(source, consent_web.new_nonce()) if link is not None else None
        result = "ok" if reply is not None else "refused"
        self._send(303, b"", "text/plain", {"Location": "/consent?notice=" + result})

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

    def _travel_post(self) -> None:
        try:
            form = read_form(self)
        except ValueError:
            return self._send(400, b"The form is too large or not valid.", "text/plain")
        values, result = travel_web.compare(self.site.core_post, {key: str(value) for key, value in form.items()})
        self._send(200, travel_web.travel_page(values, result, connected=self.site.core_post is not None))

    def _get(self) -> None:  # noqa: C901, PLR0911, PLR0912  (one return per route; each is a refusal or a page)
        if not self._host_ok():
            return self._send(403, b"Forbidden", "text/plain")
        parts = urlsplit(self.path)
        if parts.path in FONT_FILES:
            return self._send(200, FONT_FILES[parts.path].read_bytes(), "font/woff2")
        query = parse_qs(parts.query)
        if query.get("token", [""])[0] == self.site.token:
            return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": f"{COOKIE}={self.site.token}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._cookie_ok():
            return self._send(403, b"Open the sign-in link printed in the terminal.", "text/plain")
        if parts.path in ("/photos", "/photos/index"):
            page = render_index(self.site, query.get("notice", [""])[0][:200]) if parts.path == "/photos/index" else render_photos(self.site, query)
            return self._send(200, page)
        if parts.path == "/apple":
            return self._send(200, apple_web.apple_page(self.site.core_link is not None, docs=self.site.docs))
        if parts.path == "/photos/timeline":
            return self._send(200, timeline_web.timeline_page(timeline_web.timeline_report(self.site.core_fetch)))
        if parts.path in ("/health", "/finance", "/travel"):
            return self._send(200, self._domain_page(parts.path))
        if parts.path == "/home":
            return self._send(200, home_web.home_page(self.site, query.get("notice", [""])[0][:200]))
        if parts.path == "/mail":
            return self._send(200, mail_web.search_page(self.site.mail, query))
        if parts.path == "/mail/connect":
            return self._send(200, mail_connect_web.connect_page(self.site.mail_connect, query.get("notice", [""])[0][:200]))
        if parts.path == "/voice":
            return self._send(200, voice_web.voice_page(self.site.speech))
        if parts.path == "/mail/gmail":
            return self._send(200, mail_gmail_web.search_page(self.site.mail_connect, query))
        if parts.path == "/mail/gmail/read":
            return self._send(200, mail_gmail_web.read_page(self.site.mail_connect, query))
        if parts.path == "/mail/drafts":
            return self._send(200, mail_web.drafts_page(self.site.mail, query.get("notice", [""])[0][:200], query.get("id", [""])[0][:80]))
        if parts.path == "/thumb":
            status, body, kind = thumb_response(self.site, query)
            return self._send(status, body, kind)
        if parts.path == "/consent":
            link = self.site.core_link
            state = link.fetch(atlas_core_link.CONSENT_PATH) if link is not None else None
            notice = {"ok": "Turned on.", "refused": "The Core did not turn that on."}.get(query.get("notice", [""])[0], "")
            return self._send(200, consent_web.page(state, link is not None, notice).encode())
        if parts.path != "/":
            return self._send(404, b"Not found", "text/plain")
        text = query.get("q", [""])[0].strip()[:300]
        added = query.get("added", [""])[0]
        notice = f"Added {safe_name(added) or 'your document'}." if added else ""
        core_html = None
        task_id = query.get("task", [""])[0]
        if task_id and self.site.core_link is not None and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id):
            core_html = chat_web.block(self.site.core_link, task_id, page="/?task=" + task_id)
        local = self.site.search(text) if text and core_html is None else None
        self._send(200, render(self.site, text, local, notice, core_html))

    def _post(self) -> None:  # noqa: C901, PLR0911, PLR0912  (one return per route; each is a refusal or a page)
        if not self._host_ok() or not self._cookie_ok():
            return self._send(403, b"Forbidden", "text/plain")
        parts = urlsplit(self.path)
        if parts.path in ("/photos/scan", "/photos/stop", "/photos/label"):
            return self.photos_post(parts.path)
        if parts.path in ("/mail/draft", "/mail/propose", "/mail/approve"):
            return self.mail_post(parts.path)
        if parts.path == "/mail/connect":
            return self._mail_connect_post()
        if parts.path == "/voice/listen":
            return self._voice_listen()
        if parts.path == "/voice/review":
            status, answer = voice_web.review(self.site.speech, read_form(self))
            return self._send(status, voice_web.read_json((status, answer)), "application/json")
        if parts.path == "/travel/compare":
            return self._travel_post()
        if parts.path in ("/apple/reminder", "/apple/note", "/apple/undo", "/apple/done", "/apple/append"):
            return self._apple_post(parts.path)
        if parts.path == "/consent/enable":
            return self._consent_post()
        if parts.path == "/index/run":
            return self._index_run_post()
        if parts.path == "/chat":
            return self._chat_post()
        if parts.path != "/upload":
            return self._send(404, b"Not found", "text/plain")
        name = safe_name(parse_qs(parts.query).get("name", [""])[0])
        if name is None:
            return self._send(400, b"That file type is not supported.", "text/plain")
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > MAX_UPLOAD:
            return self._send(413, b"The file is empty or larger than 20 MB.", "text/plain")
        try:
            self.site.add(name, self.rfile.read(length))
        except FileExistsError:
            return self._send(409, b"A document with this name is already in your folder. Nothing was changed; rename the file to add it.", "text/plain")
        self._send(200, b"ok", "text/plain")

    def _voice_listen(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > voice_web.MAX_AUDIO_BYTES:
            return self._send(413, voice_web.read_json((413, {"status": "type_instead", "code": "audio_too_long"})), "application/json")
        status, answer = voice_web.listen(self.site.speech, self.rfile.read(length))
        self._send(status, voice_web.read_json((status, answer)), "application/json")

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
        if path == "/mail/propose":
            return self._send(200, mail_web.propose_page(self.site.mail, form.get("draft", "")[:80]))
        if path == "/mail/approve":
            notice = mail_web.approve(self.site.mail, form.get("approval", "")[:80])
            return self._send(200, mail_web.drafts_page(self.site.mail, notice))
        notice = mail_web.save_draft(self.site.mail, form)
        return self._send(200, mail_web.drafts_page(self.site.mail, notice, form.get("id", "")[:80]))

    def photos_post(self, path: str) -> None:
        def back(notice: str) -> None:
            self._send(303, b"", "text/plain", {"Location": "/photos/index?notice=" + quote(notice[:200])})

        if path == "/photos/scan":
            started = start_scan(self.site.docs, self.site.scan, use_clip=self.site.save_topics)
            return back("Scan started. It saves as it goes and can be stopped." if started else "A scan is already running.")
        if path == "/photos/stop":
            self.site.scan.stop_requested.set()
            return back("Stopping after the current chunk. Finished work is kept.")
        try:
            form = read_form(self)
            change_label(self.site.docs, form.get("file", ""), form.get("label", ""), add=form.get("action") == "add")
        except (LabelError, ValueError) as error:
            return back(str(error))
        back("Label saved." if form.get("action") == "add" else "Label removed.")


def _mac_speech() -> SpeechInput | None:
    """The Mac's on-device recogniser when this computer has one and the owner has allowed speech recognition; otherwise None (typing only)."""
    if sys.platform != "darwin":
        return None
    try:
        recogniser = MacSpeechRecogniser()
    except Exception:  # noqa: BLE001 - no framework or no permission means typing only; nothing is shown
        return None
    return SpeechInput(recogniser) if recogniser.on_device else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--docs", default="atlas-docs", help="folder for your documents (created if missing)")
    parser.add_argument("--no-index", action="store_true", help="do not save visual and text-in-picture data (every search reads the photos again)")
    parser.add_argument("--records", help="the folder of exported Health and Finance files (plain-records, from scripts/export_local_records.py)")
    parser.add_argument("--core-socket", help="the Core's local socket: Health, Finance and Travel read the Core through it (needs --core-key)")
    parser.add_argument("--core-key", help="the owner's private key file for the Core (mode 600; created when the owner enrols this website)")
    options = parser.parse_args()
    if bool(options.core_socket) != bool(options.core_key):
        parser.error("--core-socket and --core-key go together")
    docs = Path(options.docs).resolve()
    docs.mkdir(parents=True, exist_ok=True)
    site = Site(docs, save_topics=not options.no_index)
    site.speech = _mac_speech()
    site.mail_connect = ProviderMailConnect(ProviderMailSession(ProviderMailSearch()))
    try:  # SEC-06: saved photo data and owner labels are sealed with a key from the Keychain; without it they stay off
        atlas_cache_box.activate(atlas_cache_box.key_from_keychain())
    except (KeychainError, OSError, ValueError):
        print("Owner labels and saved photo data are off: the website's Keychain key is not available on this computer.")
    local = atlas_local_records.open_exports(Path(options.records).resolve() if options.records else None)
    site.core_fetch, site.core_post = local.fetch, local.post  # Health and Finance: from the exported files; Travel: always
    if options.core_socket:
        try:
            link = atlas_core_link.connect(Path(options.core_socket), Path(options.core_key))
        except atlas_core_link.LinkError as error:
            parser.error(str(error))
        site.core_fetch, site.core_post, site.core_link = link.fetch, link.post, link
    Handler.site = site
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Atlas is running. Open this link once:  http://{HOST}:{PORT}/?token={site.token}\nYour documents folder: {docs}\nStop with Ctrl-C.")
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
