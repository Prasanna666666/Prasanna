"""Atlas, local website. Search your own documents with exact excerpts and page locators. No AI model is used: results are the passages that match.

Serves on 127.0.0.1 only. Sign-in is a random token printed at start; open the printed link once and the browser keeps it in a cookie.
Your documents stay in a folder on this machine (default ./atlas-docs); the search index lives in a temporary folder and is rebuilt at each start.
Run from the repository root:  python3 core/tools/atlas_web.py [--docs FOLDER] [--save-topics]
"""

from __future__ import annotations

import argparse
import html
import re
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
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
from atlas_query import MAX_QUERY_CHARS, QueryError  # noqa: E402
from atlas_search import search as folder_search  # noqa: E402

sys.path[:0] = [str(ROOT / "src"), str(ROOT.parent / "kit" / "src"), str(ROOT / "client"), str(ROOT / "tests")]
HOST, PORT = "127.0.0.1", 8765
MAX_UPLOAD = 20 * 1024 * 1024
ALLOWED = {".txt", ".md", ".pdf", ".docx"}
COOKIE = "atlas_token"


def safe_name(raw: str) -> str | None:
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(raw).name).strip(" .")
    return name if name and Path(name).suffix.lower() in ALLOWED else None


class Site:
    """The owner's document folder. Search reads the files each time (no index, no cache), so the folder is the only state."""

    def __init__(self, docs: Path, save_topics: bool = True) -> None:
        self.docs, self.lock, self.save_topics = docs, threading.Lock(), save_topics
        self.token = secrets.token_urlsafe(16)

    def add(self, name: str, data: bytes) -> None:
        with self.lock:
            (self.docs / name).write_bytes(data)

    def files(self) -> list[str]:
        return sorted(p.name for p in self.docs.iterdir() if p.is_file() and safe_name(p.name))

    def search(self, query: str):
        with self.lock:
            return folder_search(self.docs, query)

    def close(self) -> None:
        return


def render_results(query: str, result) -> str:
    if result.state == "refused":
        return f"<h2>Results for “{html.escape(query)}”</h2><p>Enter a shorter search (up to 300 characters).</p>"
    items = (
        "".join(f"<li><strong>{html.escape(h.file)}</strong>, {h.where} {h.line}<br>{html.escape(h.excerpt)}</li>" for h in result.hits)
        or "<li>No matches.</li>"
    )
    notes = ""
    if result.unreadable:
        notes += "<p><small>Could not read as text: " + html.escape(", ".join(result.unreadable)) + "</small></p>"
    if result.skipped:
        notes += "<p><small>Too large, skipped: " + html.escape(", ".join(result.skipped)) + "</small></p>"
    return f"<h2>Results for “{html.escape(query)}”</h2>{notes}<ul>{items}</ul>"


def render(site: Site, query: str, result: dict | None, notice: str) -> bytes:
    files = "".join(f"<li>{html.escape(n)}</li>" for n in site.files()) or "<li>No documents yet. Add one below.</li>"
    shown = render_results(query, result) if result is not None else ""
    banner = f"<p><mark>{html.escape(notice)}</mark></p>" if notice else ""
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas</title><style>body{font-family:system-ui,sans-serif;max-width:44rem;margin:2rem auto;padding:0 1rem;line-height:1.5}"
        "input[type=search]{width:75%;padding:.5rem}button{padding:.5rem 1rem}li{margin:.6rem 0}</style></head><body><h1>Atlas</h1>"
        "<p><em>Searches your own documents on this computer. It shows the passages that match, with where they are. No AI model is used.</em></p>"
        f"{banner}<form method='get' action='/'><input type='search' name='q' value='{html.escape(query)}' aria-label='Search your documents' autofocus>"
        " <button type='submit'>Search</button></form>"
        f"{shown}<h2>Your documents</h2><ul>{files}</ul>"
        "<h2>Add a document</h2><p><small>Text, Markdown, PDF or Word, up to 20 MB.</small></p>"
        "<input type='file' id='f' accept='.txt,.md,.pdf,.docx' aria-label='Choose a document'> <button id='u'>Add</button> <span id='s' role='status'></span>"
        "<script>document.getElementById('u').onclick=async()=>{const f=document.getElementById('f').files[0],s=document.getElementById('s');"
        "if(!f){s.textContent='Choose a file first.';return}s.textContent='Adding...';"
        "const r=await fetch('/upload?name='+encodeURIComponent(f.name),{method:'POST',body:f});"
        "if(r.ok){location.href='/?added='+encodeURIComponent(f.name)}else{s.textContent='Could not add it: '+(await r.text())}};</script>"
        "</body></html>"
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
    sections = []
    for event, photos in photo_events(result.photos).items():
        cards = "".join(
            f"<figure><img src='/thumb?f={quote(p.file)}' alt='{html.escape(p.file)}' loading='lazy' width='120' height='120'>"
            f"<figcaption>{html.escape(p.file.rsplit('/', 1)[-1])}<br><small>{html.escape(p.source)} date</small></figcaption></figure>"
            for p in photos
        )
        sections.append(f"<h2>Event: {html.escape(event)}</h2><div class='grid'>{cards}</div>")
    for album, photos in photo_albums(result.photos).items():
        cards = "".join(
            f"<figure><img src='/thumb?f={quote(p.file)}' alt='{html.escape(p.file)}' loading='lazy' width='120' height='120'>"
            f"<figcaption>{html.escape(p.file.rsplit('/', 1)[-1])}<br><small>{html.escape(p.taken[:10])} · {html.escape(p.kind)}{' · ' + html.escape(p.place) if p.place else ''}</small></figcaption></figure>"
            for p in photos
        )
        sections.append(f"<h2>{html.escape(album or 'Top folder')}</h2><div class='grid'>{cards}</div>")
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
        "<title>Atlas photos</title><style>body{font-family:system-ui,sans-serif;max-width:52rem;margin:1rem auto;padding:0 1rem;line-height:1.4}"
        "form{display:flex;flex-wrap:wrap;gap:.4rem}input,select,button{font-size:1rem;padding:.4rem}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:.6rem}figure{margin:0}figcaption{font-size:.85rem;word-break:break-all}"
        "img{width:100%;height:auto;object-fit:cover}</style></head><body>"
        '<h1>Photos</h1><p><em>Search by file name and date, by words written inside pictures (AND, OR, -exclude, "exact phrase", (groups), word*), and by a ranked guess of what a picture shows.</em></p>'
        f"<form method='get' action='/photos'><input name='q' value='{html.escape(first('q'))}' aria-label='File name' placeholder='File name, e.g. beach OR holiday -2019'>"
        f"<input name='place' value='{html.escape(first('place'))}' aria-label='Place' placeholder='Place (nearest city)'>"
        f"<input name='text' value='{html.escape(first('text'))}' aria-label='Words written in the picture' placeholder='Words in picture, e.g. boiler service OR invoice'>"
        f"<input name='what' value='{html.escape(first('what'))}' aria-label='What the picture shows' placeholder='What it shows (ranked guess)'>"
        f"<input type='date' name='since' value='{html.escape(first('since'))}' aria-label='From date'>"
        f"<input type='date' name='until' value='{html.escape(first('until'))}' aria-label='To date'>"
        f"<select name='kind' aria-label='File type'><option value=''>Any type</option>{kinds}</select>"
        "<button type='submit'>Find</button></form>"
        f"{notes}{body}{dupe_html}<p><a href='/'>Back to search</a></p></body></html>"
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

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._send(403, b"Forbidden", "text/plain")
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        if query.get("token", [""])[0] == self.site.token:
            return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": f"{COOKIE}={self.site.token}; HttpOnly; SameSite=Strict; Path=/"})
        if not self._cookie_ok():
            return self._send(403, b"Open the sign-in link printed in the terminal.", "text/plain")
        if parts.path == "/photos":
            return self._send(200, render_photos(self.site, query))
        if parts.path == "/thumb":
            status, body, kind = thumb_response(self.site, query)
            return self._send(status, body, kind)
        if parts.path != "/":
            return self._send(404, b"Not found", "text/plain")
        text = query.get("q", [""])[0].strip()[:300]
        added = query.get("added", [""])[0]
        notice = f"Added {safe_name(added) or 'your document'}." if added else ""
        self._send(200, render(self.site, text, self.site.search(text) if text else None, notice))

    def do_POST(self) -> None:
        if not self._host_ok() or not self._cookie_ok():
            return self._send(403, b"Forbidden", "text/plain")
        parts = urlsplit(self.path)
        if parts.path != "/upload":
            return self._send(404, b"Not found", "text/plain")
        name = safe_name(parse_qs(parts.query).get("name", [""])[0])
        if name is None:
            return self._send(400, b"That file type is not supported.", "text/plain")
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > MAX_UPLOAD:
            return self._send(413, b"The file is empty or larger than 20 MB.", "text/plain")
        self.site.add(name, self.rfile.read(length))
        self._send(200, b"ok", "text/plain")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--docs", default="atlas-docs", help="folder for your documents (created if missing)")
    parser.add_argument("--no-index", action="store_true", help="do not save visual and text-in-picture data (every search reads the photos again)")
    options = parser.parse_args()
    docs = Path(options.docs).resolve()
    docs.mkdir(parents=True, exist_ok=True)
    site = Site(docs, save_topics=not options.no_index)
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
