"""The atlas's own calls to the apps: is it up, and what does it find for this search. Short timeouts, run side by side, never raising."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import quote, urlsplit

from kit.sign import sign

from . import crosscheck, dots
from .registry import Module

HEALTH_SECONDS = 1.5
SEARCH_SECONDS = 2.5
HEALTH_CACHE_SECONDS = 4.0
MAX_RESULTS_PER_MODULE = 8
SCAN_SECONDS = 6.0
ASK_SECONDS = 60.0
MAX_BODY = 100_000_000  # the most an app's answer Atlas reads whole; ATLAS_MAX_ANSWER_BYTES changes it. Parsing needs about five times the answer (measured), so this is about 500 MB at worst. A bigger answer is refused as too large, never cut off and read as if complete
BYTES_PER_MEGABYTE = 1_000_000


class AnswerTooLarge(ValueError):
    """An app's answer is bigger than Atlas reads at once. It is reported as such; a part of it is never used."""


MAX_PERCENT = 100
MIN_QUERY_CHARS = 2  # a search shorter than this is not sent to the apps
SOON_DAYS = 30  # events within this many days are "soon"


def _plain_failure(why: Exception) -> str:
    """Why a call to an app failed, in words a person can use (no code, no file names)."""
    if isinstance(why, ConnectionRefusedError):
        return "refused the connection (it is not listening yet, or has stopped)"
    if isinstance(why, ConnectionResetError | http.client.RemoteDisconnected | http.client.IncompleteRead):
        return "closed the connection before it finished answering"
    if isinstance(why, socket.gaierror):
        return "could not be found on this computer's network"
    return "could not be reached (no answer)"


def _answer_limit() -> int:
    """The most bytes of one answer that are read: ATLAS_MAX_ANSWER_BYTES when it is a positive whole number, otherwise MAX_BODY."""
    given = os.environ.get("ATLAS_MAX_ANSWER_BYTES", "")
    return int(given) if given.isdigit() and int(given) > 0 else MAX_BODY


def _unreadable_answer(why: ValueError) -> str:
    """What is wrong with an answer that arrived but cannot be used, in plain words."""
    if isinstance(why, AnswerTooLarge):
        return f"gave an answer too large for Atlas to read whole (over {why.args[0] // BYTES_PER_MEGABYTE} MB)"
    return "answered with something Atlas could not read"


def _call(module: Module, method: str, path: str, timeout: float, *, extra: dict[str, str] | None = None, body: bytes = b"") -> tuple[int, bytes, str]:
    host, _, port = module.netloc.partition(":")
    conn = http.client.HTTPConnection(host, int(port or 80), timeout=timeout)
    headers = {"Host": module.presented, **dict(module.headers), **(extra or {}), **sign(method, path)}
    if method == "POST":
        headers["Content-Length"] = str(len(body))
        if body:
            headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, headers=headers, body=body or None)
        response = conn.getresponse()
        limit = _answer_limit()
        body_bytes = response.read(limit + 1)  # one byte more than allowed: that is how a too-large answer is told from one that fits exactly
        if len(body_bytes) > limit:
            raise AnswerTooLarge(limit)
        return response.status, body_bytes, response.getheader("Content-Type", "")
    finally:
        conn.close()


def _get(module: Module, path: str, timeout: float, extra: dict[str, str] | None = None) -> tuple[int, bytes]:
    status, body, _ = _call(module, "GET", path, timeout, extra=extra)
    return status, body


def _build_of(body: bytes) -> str:
    """Which version of the app answered (its own words, trimmed): so a part that was not updated can be seen."""
    try:
        raw = json.loads(body).get("build", "")
    except (ValueError, AttributeError):
        return ""
    return str(raw)[:12] if isinstance(raw, str) else ""


def _percent(value: Any) -> float | None:
    """A percentage from an app, kept only if it is a number from 0 to 100."""
    return round(float(value), 1) if isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= MAX_PERCENT else None


KICK_SECONDS = 120.0  # how often a read in progress starts the cross-check for the apps already done


def _counts(raw: object) -> list[dict[str, Any]]:
    """What a step has counted, in the words the person knows (documents, mails, documents in mails): only a label and two whole numbers."""

    def ok(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and v >= 0

    return [
        {
            "label": str(c["label"])[:30],
            "done": c["done"],
            "total": c["total"],
            "known": c.get("known") is not False,
            "unread": c["unread"] if ok(c.get("unread")) else 0,
            "copies": c["copies"] if ok(c.get("copies")) else 0,
        }
        for c in (raw if isinstance(raw, list) else [])[:5]
        if isinstance(c, dict) and isinstance(c.get("label"), str) and ok(c.get("done")) and ok(c.get("total"))
    ]


class Upstreams:
    def __init__(self, modules: dict[str, Module]) -> None:
        self.modules = modules
        self._tokens: dict[str, str] = {}
        self._health: dict[str, tuple[float, dict[str, Any]]] = {}
        self._last_scan: dict[str, dict[str, Any]] = {}  # what each app last said about its reading
        self._lock = threading.Lock()
        self._crosscheck_after_read = False
        self._last_kick = 0.0  # when the cross-check was last started during a read
        self.crosschecker = crosscheck.Crosschecker()  # how each open item relates to what the other apps know; its model is set by the Atlas

    # ---- the token an app prints into its own page, which the atlas needs to use that app's API -------------------------
    def _token(self, module: Module, refresh: bool = False) -> str:
        if module.auth is None:
            raise RuntimeError(f"{module.name} has no token set-up")
        with self._lock:
            if not refresh and module.id in self._tokens:
                return self._tokens[module.id]
        status, page = _get(module, "/", HEALTH_SECONDS)
        found = (
            re.search(rf'<meta name="{re.escape(module.auth.meta)}" content="([^"]+)"', page.decode("utf-8", "replace")) if status == HTTPStatus.OK else None
        )
        token = found.group(1) if found else ""
        with self._lock:
            self._tokens[module.id] = token
        return token

    def _authed_full(self, module: Module, method: str, path: str, timeout: float, body: bytes = b"") -> tuple[int, bytes, str]:
        if module.auth is None:
            return _call(module, method, path, timeout, body=body)
        result = _call(module, method, path, timeout, extra={module.auth.header: self._token(module)}, body=body)
        if result[0] == HTTPStatus.FORBIDDEN:  # the app was restarted and printed a new token
            result = _call(module, method, path, timeout, extra={module.auth.header: self._token(module, refresh=True)}, body=body)
        return result

    def _authed(self, module: Module, method: str, path: str, timeout: float) -> tuple[int, bytes]:
        status, body, _ = self._authed_full(module, method, path, timeout)
        return status, body

    def _authed_get(self, module: Module, path: str, timeout: float) -> tuple[int, bytes]:
        return self._authed(module, "GET", path, timeout)

    # ---- health ------------------------------------------------------------------------------------------------------
    def _check(self, module: Module) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            status, body = _get(module, module.health, HEALTH_SECONDS)
            up = HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES
        except (OSError, http.client.HTTPException):
            up, body = False, b""
        return {"up": up, "ms": round((time.perf_counter() - started) * 1000), "build": _build_of(body)}

    def health(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        stale = [m for m in self.modules.values() if m.id not in self._health or now - self._health[m.id][0] > HEALTH_CACHE_SECONDS]
        if stale:
            with ThreadPoolExecutor(max_workers=len(stale)) as pool:
                for module, result in zip(stale, pool.map(self._check, stale), strict=True):
                    self._health[module.id] = (now, result)
        return {mid: result for mid, (_, result) in self._health.items() if mid in self.modules}

    # ---- search ------------------------------------------------------------------------------------------------------
    def _search_one(self, module: Module, query: str) -> list[dict[str, Any]]:
        try:
            status, body = self._authed_get(module, f"{module.search}?q={quote(query)}", SEARCH_SECONDS)
            raw = json.loads(body).get("results", []) if status == HTTPStatus.OK else []
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            return []
        found = []
        for item in raw[:MAX_RESULTS_PER_MODULE] if isinstance(raw, list) else []:
            if isinstance(item, dict) and item.get("title"):
                found.append(
                    {
                        "module": module.id,
                        "title": str(item["title"])[:200],
                        "subtitle": str(item.get("subtitle", ""))[:200],
                        "kind": str(item.get("kind", ""))[:40],
                        "link": str(item.get("link", ""))[:500],
                    }
                )
        return found

    def search(self, query: str) -> list[dict[str, Any]]:
        """What every searchable app finds, app by app in menu order; an app that is down or slow simply adds nothing."""
        targets = [m for m in self.modules.values() if m.search]
        if not targets or len(query.strip()) < MIN_QUERY_CHARS:
            return []
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            lists = list(pool.map(lambda m: self._search_one(m, query), targets))
        return [item for items in lists for item in items]

    # ---- one Update button: read everything new, in every app that can -----------------------------------------------
    @staticmethod
    def _why_not(module: Module, status: int, body: bytes = b"") -> str:
        """What an app's refusal means, in words. For an error inside the app: the kind of error and where in its own code, which is all that is needed to find it
        (the app's message itself, which can name a file, is not shown)."""
        if status in (401, 403):
            return f"{module.name} refused Atlas's request (HTTP {status}): the keys do not match, run ./up.sh again"
        try:
            raw = str(json.loads(body).get("error", ""))
        except (ValueError, AttributeError):
            raw = ""
        kind = re.match(r"\w+", raw)
        place = re.search(r"\(in ([\w ,.:<>-]{1,80})\)\s*$", raw)
        detail = (f": {kind.group(0)}" if kind else "") + (f" in {place.group(1)}" if place else "")
        return f"{module.name} answered with an error (HTTP {status}{detail})"

    @staticmethod
    def _unreachable(module: Module) -> dict[str, Any]:
        """What the panel shows for an app that did not answer: nothing running, nothing known, and why."""
        return {
            "up": False,
            "running": False,
            "progress": "",
            "summary": "",
            "problems": [f"{module.name} could not be reached (connection refused or no answer)"],
            "needs_check": 0,
            "file": None,
            "recent": [],
            "unread_files": [],
            "waiting": [],
            "steps": [],
            "parts": [],
            "paused": False,
            "stopping": False,
        }

    def _report_from(self, raw: dict[str, Any]) -> dict[str, Any]:
        """What the panel shows for an app that answered: only plain, bounded values, whatever the app sent."""
        return {
            "up": True,
            "running": bool(raw.get("running")),
            "progress": str(raw.get("progress", ""))[:200],
            "file": self._file(raw.get("file")),  # the file being worked on right now
            "recent": self._named(raw.get("recent")),  # the last files finished, with their result
            "unread_files": [str(n)[:220] for n in raw["unread_files"][:50]]
            if isinstance(raw.get("unread_files"), list)
            else [],  # what could not be read, with the reason
            "waiting": [str(n)[:200] for n in (raw.get("waiting") or []) if isinstance(n, str)][:6],  # the next files to be read
            "steps": self._steps(raw.get("steps")),  # the steps of the read and which is running
            "summary": str(raw.get("summary", ""))[:200],
            "problems": [str(p)[:300] for p in (raw.get("problems") or [])][:5],
            "needs_check": int(raw.get("needs_check") or 0),
            "parts": self._parts(raw.get("parts")),
            "paused": raw.get("paused") is True,
            "stopping": raw.get("stopping") is True,
        }

    def _scan_one(self, module: Module, start: bool) -> dict[str, Any]:
        down = self._unreachable(module)
        try:
            if start:
                self._authed(module, "POST", module.scan, SCAN_SECONDS)
            status, body = self._authed(module, "GET", module.scan, SCAN_SECONDS)
            raw = json.loads(body) if status == HTTPStatus.OK else None
            if status != HTTPStatus.OK:
                return {**down, "up": True, "problems": [self._why_not(module, status, body)]}  # the app is there: it said no, and why is shown
        except TimeoutError:
            # it did not answer in time: busy with a big job, not switched off. The last thing it said is kept, so the panel does not flicker to "switched off"
            last = self._last_scan.get(module.id)
            return last if last else {**down, "up": True, "problems": []}  # the same words as before: a busy answer must not flip the text back and forth
        except ValueError as unreadable:  # the app is there, but what it said was too large or could not be read
            return {**down, "up": True, "problems": [f"{module.name} {_unreadable_answer(unreadable)}"]}
        except (OSError, http.client.HTTPException) as why:
            return {**down, "problems": [f"{module.name} {_plain_failure(why)}"]}
        if not isinstance(raw, dict):
            return {**down, "up": True, "problems": [f"{module.name} gave an answer Atlas could not read"]}
        report = self._report_from(raw)
        self._last_scan[module.id] = report
        return report

    @staticmethod
    def _parts(raw: Any) -> list[dict[str, Any]]:
        """The rows an app wants the Update to show (Documents, Pictures, Mails), checked: a name, a short line and how far along it is (0 to 100, or none) each."""
        if not isinstance(raw, list):
            return []
        return [
            {"name": str(p["name"])[:30], "detail": str(p.get("detail", ""))[:300], "percent": _percent(p.get("percent"))}
            for p in raw[:6]
            if isinstance(p, dict) and p.get("name")
        ]

    @staticmethod
    def _named(raw: Any) -> list[dict[str, str]]:
        """Files with a line each (the last ones finished), checked."""
        if not isinstance(raw, list):
            return []
        return [
            {"name": str(r["name"])[:200], "detail": str(r.get("detail", ""))[:300], "state": "failed" if r.get("state") == "failed" else "done"}
            for r in raw[:6]
            if isinstance(r, dict) and r.get("name")
        ]

    @staticmethod
    def _steps(raw: Any) -> list[dict[str, Any]]:
        """The steps of a read an app reports, checked: a number, a name, what it does in a few words, running / done / waiting, how far along it is, and a short line."""
        if not isinstance(raw, list):
            return []
        return [
            {
                "n": step["n"],
                "name": str(step.get("name", ""))[:40],
                "doing": str(step.get("doing", ""))[:60],
                "about": str(step.get("about", ""))[:120],
                "state": step["state"] if step.get("state") in ("running", "done", "waiting") else "waiting",
                "counts": _counts(step.get("counts")),
                "percent": _percent(step.get("percent")),
            }
            for step in raw[:6]
            if isinstance(step, dict) and isinstance(step.get("n"), int) and not isinstance(step.get("n"), bool)
        ]

    @staticmethod
    def _file(raw: Any) -> dict[str, Any] | None:
        """The file being worked on right now, checked: its name, the step, how far along it is, whether that is only an estimate, and the seconds so far."""
        if not isinstance(raw, dict) or not raw.get("name"):
            return None
        seconds = raw.get("seconds")
        return {
            "name": str(raw["name"])[:200],
            "step": str(raw.get("step", ""))[:120],
            "percent": _percent(raw.get("percent")),
            "estimated": raw.get("estimated") is True,
            "seconds": seconds if isinstance(seconds, int) and 0 <= seconds < 10**6 else 0,
        }

    def control(self, action: str) -> dict[str, Any]:
        """Pause, resume or stop the reading that is running, in every app that supports it (an app that does not simply ignores it)."""
        if action not in ("pause", "resume", "stop"):
            return self.scan()
        for module in (m for m in self.modules.values() if m.scan):
            with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                self._authed(module, "POST", f"{module.scan}/{action}", SCAN_SECONDS)
        return self.scan()

    @staticmethod
    def _card(raw: Any) -> dict[str, Any] | None:
        """One app's card for the home page, checked and trimmed: short strings, a few rows, picture numbers, and a link inside the app."""
        if not isinstance(raw, dict) or not raw.get("headline"):
            return None
        card: dict[str, Any] = {k: str(raw.get(k, ""))[:80] for k in ("headline", "sub", "tone")}
        card["note"] = str(raw.get("note", ""))[:140]
        card["link"] = str(raw.get("link", ""))[:80] if str(raw.get("link", "")).startswith("#") else ""
        if isinstance(raw.get("figure"), int):
            card["figure"] = raw["figure"]
        card["items"] = [
            {"label": str(i.get("label", ""))[:60], "value": str(i.get("value", ""))[:40], "kind": str(i.get("kind", ""))[:20]}
            for i in (raw.get("items") or [])[:6]
            if isinstance(i, dict)
        ]
        card["images"] = [i for i in (raw.get("images") or [])[:6] if isinstance(i, int)]
        return card

    def _calendar_card(self) -> dict[str, Any]:
        """The calendar card of the home page, from the joined agenda (not from one app's own list)."""
        joined = self.agenda(60)
        soon = [e for e in joined["events"] if e["days"] <= SOON_DAYS][:5]
        label = {"overdue": "overdue", "open": ""}
        return {
            "headline": f"{len(soon)} coming up" if soon else "Nothing dated yet",
            "sub": "next 30 days",
            "tone": "",
            "link": "#/calendar",
            "note": "",
            "items": [
                {
                    "label": e["title"],
                    "value": label.get(e["state"]) or ("today" if e["days"] == 0 else f"in {e['days']} d" if e["days"] > 0 else "past"),
                    "kind": e["type"],
                }
                for e in soon
            ],
            "images": [],
        }

    def agenda(self, days: int = 400) -> dict[str, Any]:
        """The calendar, joined across every app: what the documents say, what the bank shows, what was already settled or done. Each app only hands over plain dated items."""
        targets = [m for m in self.modules.values() if m.items]

        def one(module: Module) -> list[dict[str, Any]]:
            try:
                status, body = self._authed(module, "GET", module.items, HEALTH_SECONDS * 4)
                raw = json.loads(body).get("items", []) if status == HTTPStatus.OK else []
            except (OSError, http.client.HTTPException, ValueError, AttributeError):
                return []
            return [i for i in raw if isinstance(i, dict)][:6000]

        if not targets:
            return {"events": [], "left_out": {}}
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            lists = list(pool.map(one, targets))
        items = [i for part in lists for i in part]
        matters = [i for i in items if i.get("kind") == "matter"]
        self.crosschecker.start(matters, [i for i in items if i.get("kind") != "matter"])  # in the background; the calendar uses what is known now
        return dots.agenda(items, datetime.now().astimezone().date().isoformat(), days, self.crosschecker.known(matters))

    def gmail_updates(self) -> dict[str, Any]:
        """Poll the Documents service's transient Gmail history feed; message content is never persisted."""
        module = self.modules.get("documents")
        if module is None:
            return {"connected": False, "messages": [], "new_messages": 0, "error": None}
        status, body = self._authed(module, "GET", "/api/gmail/updates", 35.0)
        if status != HTTPStatus.OK:
            raise RuntimeError("Gmail updates could not be retrieved from Documents")
        result = json.loads(body)
        if not isinstance(result, dict):
            raise ValueError("Gmail updates returned an invalid response")
        return result

    def home(self) -> dict[str, Any]:
        """Fetch every available dashboard card and report whether the whole refresh succeeded."""
        targets = [m for m in self.modules.values() if m.highlights]

        def one(module: Module) -> tuple[dict[str, Any] | None, str]:
            try:
                status, body = self._authed(module, "GET", module.highlights, HEALTH_SECONDS * 2)
                if status != HTTPStatus.OK:
                    return None, f"{module.name} did not refresh (HTTP {status})"
                card = self._card(json.loads(body))
                return (card, "") if card is not None else (None, f"{module.name} returned no dashboard card")
            except (OSError, http.client.HTTPException, ValueError, RuntimeError):
                return None, f"{module.name} could not be refreshed"

        if not targets:
            return {"cards": {}, "builds": {}, "errors": {}, "complete": True, "refreshed_at": datetime.now().astimezone().isoformat()}
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            results = list(pool.map(one, targets))
        cards = [item[0] for item in results]
        errors = {module.id: error for module, (_, error) in zip(targets, results, strict=True) if error}
        health = self.health()
        builds = {"atlas": os.environ.get("ATLAS_BUILD", "unknown")[:12], **{m: h["build"] for m, h in health.items() if h.get("build")}}
        found = {m.id: card for m, card in zip(targets, cards, strict=True) if card is not None}
        if "documents" in self.modules and "documents" in found:
            try:
                mail = self.gmail_updates()
                found["documents"]["mail"] = mail
                mail_items = [
                    {"label": str(item.get("subject") or "(no subject)")[:80], "value": str(item.get("from") or "")[:80], "kind": "mail"}
                    for item in mail.get("messages", [])[:3]
                ]
                found["documents"]["items"] = [*mail_items, *found["documents"].get("items", [])][:5]
                if mail.get("last_sync"):
                    checked = datetime.fromisoformat(str(mail["last_sync"])).astimezone().strftime("%H:%M")
                    found["documents"]["mail_checked_at"] = checked
                if mail.get("recovered_expired_history"):
                    found["documents"]["mail_note"] = "Gmail history expired; only the last 30 days were recovered. Older mail may be missing."
                if mail.get("error"):
                    found["documents"]["mail_note"] = str(mail["error"])
                    errors["gmail"] = str(mail["error"])
            except (OSError, http.client.HTTPException, ValueError, RuntimeError):
                errors["gmail"] = "Gmail could not be refreshed"
        if "calendar" in self.modules:
            found["calendar"] = self._calendar_card()
        complete = not errors
        return {
            "cards": found,
            "builds": builds,
            "errors": errors,
            "complete": complete,
            "refreshed_at": datetime.now().astimezone().isoformat() if complete else None,
        }

    def suggestions(self) -> dict[str, Any]:
        """The new categories the apps suggest (kinds of file that fit no app and are many): each with the app that suggested it. An app that is down just has none."""
        found: list[dict[str, Any]] = []
        for module in (m for m in self.modules.values() if m.categories):
            try:
                status, body = self._authed(module, "GET", module.categories, HEALTH_SECONDS * 2)
                raw = json.loads(body).get("suggestions", []) if status == HTTPStatus.OK else []
            except (OSError, http.client.HTTPException, ValueError, AttributeError):
                continue
            found += [
                {
                    "module": module.id,
                    "kind": str(s["kind"])[:60],
                    "count": s["count"],
                    "examples": [str(n)[:60] for n in (s.get("examples") or [])[:3]],
                }
                for s in raw
                if isinstance(s, dict) and isinstance(s.get("kind"), str) and isinstance(s.get("count"), int) and not isinstance(s.get("count"), bool)
            ]
        return {"suggestions": found[:20]}

    def indexing_settings(self) -> dict[str, Any]:
        """Read document/photo indexing preferences from the Documents service."""
        module = self.modules.get("documents")
        if module is None:
            return {"ok": False, "error": "Documents service is unavailable"}
        try:
            status, body = self._authed(module, "GET", "/api/settings/indexing", HEALTH_SECONDS * 2)
            raw = json.loads(body) if status == HTTPStatus.OK else {}
            return {"ok": status == HTTPStatus.OK, **(raw if isinstance(raw, dict) else {})}
        except (OSError, http.client.HTTPException, ValueError):
            return {"ok": False, "error": "Indexing settings could not be read"}

    def update_indexing_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        """Persist only the supported document/photo automatic-indexing switches."""
        module = self.modules.get("documents")
        if module is None:
            return {"ok": False, "error": "Documents service is unavailable"}
        payload = {key: values[key] for key in ("documents_auto", "photos_auto") if isinstance(values.get(key), bool)}
        try:
            status, body, _ = self._authed_full(module, "POST", "/api/settings/indexing", HEALTH_SECONDS * 2, json.dumps(payload).encode())
            raw = json.loads(body) if status == HTTPStatus.OK else {}
            return {"ok": status == HTTPStatus.OK, **(raw if isinstance(raw, dict) else {})}
        except (OSError, http.client.HTTPException, ValueError):
            return {"ok": False, "error": "Indexing settings could not be saved"}

    def index_now(self, target: str) -> dict[str, Any]:
        """Request incremental catch-up for Documents or Photos; never a full rebuild."""
        if target not in ("documents", "photos"):
            return {"ok": False, "error": "Unknown indexing target"}
        module = self.modules.get("documents")
        if module is None:
            return {"ok": False, "error": "Documents service is unavailable"}
        try:
            status, body, _ = self._authed_full(module, "POST", f"/api/index/{target}", HEALTH_SECONDS * 4, b"{}")
            raw = json.loads(body) if status == HTTPStatus.OK else {}
            return {"ok": status == HTTPStatus.OK, **(raw if isinstance(raw, dict) else {})}
        except (OSError, http.client.HTTPException, ValueError):
            return {"ok": False, "error": "Indexing could not be started"}

    def accept(self, module_id: str, kind: str) -> dict[str, Any]:
        """Make an app for a suggested category, in the app that suggested it."""
        module = self.modules.get(module_id)
        if module is None or not module.categories or not kind.strip():
            return {"ok": False, "error": "no such suggestion"}
        try:
            status, body, _ = self._authed_full(module, "POST", module.categories, 30, json.dumps({"kind": kind[:60]}).encode())
            raw = json.loads(body) if status == HTTPStatus.OK else {}
        except (OSError, http.client.HTTPException, ValueError):
            return {"ok": False, "error": "the app did not answer"}
        return {"ok": raw.get("ok") is True, "error": str(raw.get("error", ""))[:100]}

    def auto(self) -> dict[str, Any]:
        """The idle check on this computer asks every app that can read by itself to do so. Each app decides for itself whether the amount waiting is small enough
        (the Documents service reads automatically only when fewer than 50 files are waiting); one that cannot, or is down, is simply left out."""
        answers: dict[str, Any] = {}
        for module in (m for m in self.modules.values() if m.scan):
            with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                status, body = self._authed(module, "POST", f"{module.scan}/auto", SCAN_SECONDS)
                if status == HTTPStatus.OK and isinstance(reply := json.loads(body), dict):
                    answers[module.id] = {k: reply[k] for k in ("started", "reason", "waiting", "limit") if k in reply}
        return {"modules": answers}

    def scan(self, start: bool = False) -> dict[str, Any]:
        """Start (or just read) the update of every app that supports it; one app being down never stops the others."""
        targets = [m for m in self.modules.values() if m.scan]
        if not targets:
            return {"running": False, "modules": {}}
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            results = list(pool.map(lambda m: self._scan_one(m, start), targets))
        if start:
            self._crosscheck_after_read = True
        self._kick_while_reading(any(r["running"] for r in results))
        if self._crosscheck_after_read and not any(r["running"] for r in results):
            self._crosscheck_after_read = False
            self.agenda(400)  # the read is done: the payments are matched to what they pay, in the background, before the read counts as finished
        if self.crosschecker.working() and not any(r["running"] for r in results):
            first = next((r for r in results if r.get("up")), None)
            if first is not None:
                first.update(running=True, progress="Checking open items against what your other apps know…")
        modules = {m.id: {"name": m.name, **r} for m, r in zip(targets, results, strict=True)}
        return {"running": any(r["running"] for r in results), "modules": modules}

    def _kick_while_reading(self, running: bool) -> None:
        """While a read goes on, the open items of the apps already finished are compared with the other apps every couple of minutes (in the background), so Finance's
        result does not wait for the last file of the last app."""
        now = time.monotonic()
        if running and not self.crosschecker.working() and now - self._last_kick >= KICK_SECONDS:
            self._last_kick = now
            threading.Thread(target=self.agenda, args=(400,), daemon=True).start()

    # ---- the one AI model all apps share (Ollama on this computer) -----------------------------------------------------
    def ai(self, model_url: str) -> dict[str, Any]:
        """Is the shared model server up, and which models does it hold? Atlas only looks; the apps are the ones that use it."""
        if not model_url:
            return {"configured": False, "up": False, "models": []}
        parts = urlsplit(model_url)
        probe = Module(id="model", name="AI model", upstream=model_url, host=f"127.0.0.1:{parts.port or 11434}")
        try:
            status, body = _get(probe, "/api/tags", HEALTH_SECONDS)
            models = [str(m.get("name", "")) for m in json.loads(body).get("models", []) if isinstance(m, dict)] if status == HTTPStatus.OK else []
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            return {"configured": True, "up": False, "models": []}
        return {"configured": True, "up": status == HTTPStatus.OK, "models": [m for m in models if m][:8]}

    # ---- the single chat: one question to one app, and a picture from an app ------------------------------------------
    def tool_specs(self, module: Module) -> list[dict[str, Any]]:
        """The tools this part of the app offers (name, description, parameters), checked. [] if it offers none or is not running."""
        if not module.tools:
            return []
        try:
            status, body = self._authed_get(module, module.tools, ASK_SECONDS)
            raw = json.loads(body)
        except (OSError, http.client.HTTPException, ValueError):
            return []
        found = raw.get("tools") if status == HTTPStatus.OK and isinstance(raw, dict) else None
        return [
            t
            for t in (found or [])
            if isinstance(t, dict) and re.fullmatch(r"[a-z][a-z0-9_]{0,60}", str(t.get("name", ""))) and isinstance(t.get("parameters"), dict)
        ]

    def call_tool(self, module: Module, name: str, args: dict[str, Any], user_text: str, turn: str = "") -> dict[str, Any]:
        """Run one tool of one part. `user_text` lets the part apply its own rules (a delete needs the person's own words); `turn` names this one question, so a change prepared in one turn cannot be confirmed in the same one. Never raises."""
        payload = json.dumps({"name": name, "args": args, "user_text": user_text, "turn": turn}).encode()
        try:
            status, body, _ = self._authed_full(module, "POST", module.tool, ASK_SECONDS, payload)
            raw = json.loads(body)
        except (OSError, http.client.HTTPException, ValueError):
            return {"ok": False, "error": f"{module.name} is not running"}
        if status != HTTPStatus.OK or not isinstance(raw, dict):
            return {
                "ok": False,
                "error": str(raw.get("error", f"{module.name} could not do that"))[:300] if isinstance(raw, dict) else f"{module.name} could not do that",
            }
        items = [i for i in (self._item(module, x) for x in (raw.get("items") or [])[:24]) if i]
        notes = [str(n)[:300] for n in (raw.get("notes") or [])][:3]
        return {"ok": bool(raw.get("ok", True)), "data": raw.get("data"), "error": str(raw.get("error", ""))[:300], "items": items, "notes": notes}

    def confirm_changes(self, text: str) -> list[str]:
        """The person's own message goes to every part that can hold a change waiting for their yes. Returns plain sentences for the changes that were made (or could not be), which is
        nothing unless the message is a yes and something was waiting. Only what the person typed is ever sent here; the model and the documents cannot reach this."""
        turn = uuid.uuid4().hex  # every message goes to the part: a yes makes the waiting change, anything else drops it (the part decides which)
        said: list[str] = []
        for module in (m for m in self.modules.values() if m.confirm):
            payload = json.dumps({"user_text": text, "turn": turn}).encode()
            try:
                status, body, _ = self._authed_full(module, "POST", module.confirm, ASK_SECONDS, payload)
                raw = json.loads(body)
            except (OSError, http.client.HTTPException, ValueError):
                continue
            if status != HTTPStatus.OK or not isinstance(raw, dict):
                continue
            if raw.get("done") is True:
                said.append(f"Done: {str(raw.get('summary', ''))[:600]}")
            if raw.get("failed") is True:
                said.append(f"{module.name} could not make: {str(raw.get('failed_summary') or raw.get('summary', ''))[:600]}")
        return said

    @staticmethod
    def _item(module: Module, item: Any) -> dict[str, str] | None:
        """One picture or document an app offers, checked: a picture must sit under the app's declared media path, a document needs a title."""
        if not isinstance(item, dict):
            return None
        kind = str(item.get("kind", ""))[:20]
        link = str(item.get("link", ""))[:300]
        if kind == "confirm" and item.get("title"):  # a change waiting for the person: a card that opens the part's confirmation window
            return {"kind": kind, "title": str(item["title"])[:200], "subtitle": str(item.get("subtitle", ""))[:200], "link": link}
        if kind == "document" and item.get("title"):
            return {
                "kind": kind,
                "title": str(item["title"])[:200],
                "subtitle": str(item.get("subtitle", ""))[:200],
                "text": str(item.get("text", ""))[:400],
                "link": link,
            }
        thumb = str(item.get("thumb", ""))
        if kind == "photo" and module.media and thumb.startswith(module.media) and ".." not in thumb:
            return {"kind": kind, "thumb": f"/_atlas/api/media/{module.id}{thumb}", "link": link}
        return None

    def media(self, module: Module, path: str) -> tuple[int, bytes, str]:
        """A picture from an app, fetched on the page's behalf (the app's token never reaches the page). Only the app's declared media path is allowed."""
        if not module.media or not path.startswith(module.media) or ".." in path or "?" in path:
            return 404, b"", ""
        try:
            return self._authed_full(module, "GET", path, SEARCH_SECONDS)
        except (OSError, http.client.HTTPException):
            return 502, b"", ""
