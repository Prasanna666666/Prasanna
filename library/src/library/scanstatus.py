"""Where an Update stands, in the words the person knows: the steps, the counts, the time left."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from kit import log

from . import appstate, judging, pictures, readreport, seal, store, trace
from .appstate import State

PERCENT_ONE_DECIMAL_BELOW = 10  # below this a percentage is shown with one decimal


def _get_status(state: State, conn, query: dict[str, str]) -> dict:
    return _cached("status", lambda c: {**store.counts(c), "kinds": store.by_kind(c)}, state, conn)


def _found() -> dict[str, Any]:
    """What the local reader has counted in its folders."""
    try:
        data = json.loads(seal.read_note(appstate.parsed_dir() / ".found"))
        found: dict[str, Any] = {
            "by_folder": {str(k)[:20]: int(v) for k, v in (data.get("by_folder") or {}).items()},
        }
        for key in ("documents",):
            if key in data:
                found[key] = int(data[key])
        return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _progress() -> dict[str, Any]:
    try:
        return json.loads(seal.read_note(appstate.parsed_dir() / ".progress"))
    except (OSError, ValueError):
        return {}


def _gone_through() -> dict[str, int]:
    """How many counted local documents the reader has completed in this round."""
    data = _progress()
    try:
        return {"documents": int(data.get("documents", 0))}
    except (KeyError, TypeError, ValueError):
        return {}


def _unread_files() -> list[str]:
    """The local files the reader could not read in its last round."""
    try:
        raw = json.loads(seal.read_note(appstate.parsed_dir() / ".unread-files"))
    except (OSError, ValueError):
        return []
    return [str(item)[:220] for item in raw[:50]] if isinstance(raw, list) else []


def _unread() -> dict[str, int]:
    """How many it could not read: failed, or too large. They are said, never counted as read."""
    raw = _progress().get("unread")
    try:
        return {"documents": int(raw.get("documents", 0))} if isinstance(raw, dict) else {}
    except (KeyError, TypeError, ValueError):
        return {}


def _row(name: str, read: int, total: int | None, noun: str) -> dict[str, Any]:
    """One line of the Update, in files: "12 of 36 files" while reading, "36 files" when done."""
    if total is not None and read < total:
        return {"name": name, "detail": f"{read:,} of {total:,} {noun}"}
    return {"name": name, "detail": f"{max(read, total or 0):,} {noun}"}


# One local archive can become many documents, so files are counted by the name of the source file.
_FILE_OF = "area || '|' || substr(name, 1, instr(name || '/', '/') - 1)"


_CACHE: dict[str, tuple[float, Any]] = {}
FIRST_GUESS_SECONDS = 15.0  # how long a file is guessed to take (marked with ~) until one has finished in this read
STATUS_TTL = 3.0  # the page asks every second or so while an Update runs; counting a big library more often than this is wasted work


_REFRESHING: set[str] = set()
_REFRESH_LOCK = threading.Lock()


def _cached(key: str, make, state: State | None = None, conn=None, first=None):
    """The answer of `make(conn)`, reused for a few seconds. When the answer is older than that it is still given at once, and brought up to date in the background
    (on its own connection): a status question never waits for the database, however busy a big read keeps it. Only the very first time is it worked out on the spot."""
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < STATUS_TTL:
        return hit[1]
    if hit and state is not None:
        with _REFRESH_LOCK:
            if key not in _REFRESHING:
                _REFRESHING.add(key)
                threading.Thread(target=_refresh, args=(key, make, state), name=f"refresh-{key}", daemon=True).start()
        return hit[1]
    if first is not None and state is not None:  # nothing known yet: say what can be said at once, and work the numbers out in the background
        with _REFRESH_LOCK:
            if key not in _REFRESHING:
                _REFRESHING.add(key)
                threading.Thread(target=_refresh, args=(key, make, state), name=f"refresh-{key}", daemon=True).start()
        return first
    value = make(conn)
    _CACHE[key] = (now, value)
    return value


def _refresh(key: str, make, state: State) -> None:
    conn = state.connect()
    try:
        _CACHE[key] = (time.monotonic(), make(conn))
    except Exception as exc:  # noqa: BLE001 - the old answer stays; it is tried again at the next question
        log.failed("status refresh failed", exc, key=key)
    finally:
        conn.close()
        with _REFRESH_LOCK:
            _REFRESHING.discard(key)


def _parts(state: State, conn) -> list[dict[str, Any]]:
    """What the Update shows: Documents and Photos, each as a number of files the person can check."""
    return _cached("parts", lambda c: _parts_now(state, c), state, conn)


def _percent(part: int, whole: int) -> str:
    """Whole numbers from 10% up, one decimal below (so 17 of 1,201 reads 1.4%, never a misleading 0% or 1%); 100% only when it really is."""
    if not whole:
        return "0%"
    value = part * 100 / whole
    return "100%" if part == whole else f"{value:.1f}%" if value < PERCENT_ONE_DECIMAL_BELOW else f"{min(value, 99):.0f}%"


def _states(conn, where: str) -> dict[str, int]:
    """Files by what has happened to them: identified by the model, skipped (nothing to read in them), waiting for the model, or no usable answer yet."""

    def count(judged: str) -> int:
        return conn.execute(f"SELECT COUNT(DISTINCT {_FILE_OF}) FROM documents WHERE {where} AND area<>'mail' AND kind<>'email' AND judged{judged}").fetchone()[
            0
        ]

    return {"identified": count("=1"), "aside": count("=2"), "waiting": count("=0"), "unclear": count("=3")}


def _need_share(states: dict[str, int]) -> float:
    """How far the files that need the model have got (sorted of sorted, to do and could not be sorted); skipped files are not part of it."""
    return _share(states["identified"], states["identified"] + states["waiting"] + states["unclear"])


def _share(part: int, whole: int) -> float:
    """How much of the whole is done, 0 to 100; 100 only when it really is all of it."""
    return 0.0 if not whole else 100.0 if part >= whole else round(min(part * 100 / whole, 99.9), 1)


def _understood(conn, where: str) -> str:
    """What has happened to the files so far, in plain counts: identified by the model, skipped (nothing to read), waiting, no usable answer."""
    s = _states(conn, where)
    if not any(s.values()):
        return ""
    line = f" · {s['identified']:,} sorted"
    for key, label in (("waiting", "to do"), ("unclear", "could not be sorted"), ("aside", "skipped")):
        line += f" · {s[key]:,} {label}" if s[key] else ""
    return line


def _parts_now(state: State, conn) -> list[dict[str, Any]]:
    found = _found()
    files = conn.execute(f"SELECT COUNT(DISTINCT {_FILE_OF}) FROM documents WHERE area NOT IN ('mail','pictures') AND kind<>'email'").fetchone()[0]
    docs_row = _row("Documents", files, found.get("documents"), "files")
    docs_row["detail"] += _understood(conn, "area NOT IN ('mail','pictures') AND kind<>'email'")
    docs_row["percent"] = _need_share(_states(conn, "area NOT IN ('mail','pictures') AND kind<>'email'"))
    shares = [f"{'Other' if key == 'inbox' else key.capitalize()} {value:,}" for key, value in found.get("by_folder", {}).items() if value]
    if len(shares) > 1:
        docs_row["detail"] += " · " + " · ".join(shares)
    not_read = sum(readreport.unread_counts().values())
    if not_read:
        docs_row["detail"] += f" · {not_read:,} not read (ask Atlas why)"
    engine = state.engine()
    photo_row: dict[str, Any]
    if engine is None:
        photo_row = {"name": "Photos", "detail": "not connected: the photo drive was not found when Documents started"}
    else:
        counts = pictures.counts(engine)
        photo_row = {
            **_row("Photos", counts["indexed"], counts["pictures"], "photos"),
            "percent": _share(counts["indexed"], counts["pictures"]),
        }
    return [docs_row, photo_row]


def _control(state: State, action: str) -> dict:
    """Pause, resume or stop the Update that is running: the reader and the model both wait or end at their next safe point; nothing already read is lost."""
    if not state.scan["running"]:
        return {"ok": False, "error": "nothing is being read right now"}
    appstate.parsed_dir().mkdir(parents=True, exist_ok=True)
    pause, stop = appstate.parsed_dir() / ".pause", appstate.parsed_dir() / ".stop"
    if action == "pause":
        pause.touch()
    elif action == "resume":
        pause.unlink(missing_ok=True)
    else:
        stop.touch()
        pause.unlink(missing_ok=True)
    state.control = {"pause": "pause", "resume": "run", "stop": "stop"}[action]
    return {"ok": True, "control": state.control}


def backlog(conn) -> int:
    """Local files known to be waiting: counted but not yet stored, plus documents waiting for interpretation."""
    found = _found()
    stored = conn.execute(f"SELECT COUNT(DISTINCT {_FILE_OF}) FROM documents WHERE area NOT IN ('mail','pictures') AND kind<>'email'").fetchone()[0]
    unread = max(0, found.get("documents", 0) - stored)
    return unread + store.counts(conn)["waiting"]


def _step_state(running: bool, done: bool) -> str:
    return "running" if running else "done" if done else "waiting"


STEP_READ = 1
STEP_SORT = 2
STEP_GROUP = 3

STEP_WORDS = (
    ("Read", "Reading files", "Get the text out of every file"),
    ("Sort", "Sorting files", "Find out what each file is"),
    ("Group", "Grouping related files", "Put files about the same thing together and read them as one"),
)


def _step_stage(number: int, spec: tuple[str, str, str], counts: dict[str, int], phase: int) -> dict[str, Any]:
    name, doing, about = spec
    total = counts["total"] if number == STEP_READ else counts["held"]
    done = counts["done"] if number == STEP_READ else counts["sorted"] if number == STEP_SORT else counts["understood"]
    if phase < number:
        done = 0
    running = (
        (number == STEP_READ and (phase == appstate.PHASE_READ or (appstate.parsed_dir() / ".busy").exists()))
        or (number == STEP_SORT and phase == appstate.PHASE_SORT)
        or (number == STEP_GROUP and phase in (appstate.PHASE_GROUP, appstate.PHASE_FINISH))
    )
    complete = (number == STEP_READ and counts["taken_in"] == 1) or (total > 0 and done >= total)
    stage_counts = (
        []
        if phase < number
        else [
            {
                "key": "documents",
                "label": "documents",
                "done": done,
                "unread": counts["unread"] if number == STEP_READ else 0,
                "copies": counts["copies"] if number == STEP_READ else 0,
                "total": total,
                "known": number == STEP_READ or bool(counts["held"]),
            }
        ]
    )
    return {
        "n": number,
        "name": name,
        "doing": doing,
        "about": about,
        "state": _step_state(running, complete),
        "counts": stage_counts,
        "detail": "",
        "percent": _share(done, total),
    }


def _steps(conn, state: dict[str, Any]) -> list[dict[str, Any]]:
    """Three local-document processing stages, with no Mail counts or attachment-ingestion stage."""
    found = _found()
    tally = conn.execute(
        f"""SELECT COUNT(DISTINCT {_FILE_OF}) AS present,
                   COUNT(DISTINCT CASE WHEN judged IN (1, 2) THEN {_FILE_OF} END) AS sorted,
                   COUNT(DISTINCT CASE WHEN judged=2 OR (judged=1 AND case_id IS NOT NULL) THEN {_FILE_OF} END) AS understood
            FROM documents WHERE area NOT IN ('mail','pictures') AND kind<>'email'"""
    ).fetchone()
    held = int(tally["present"] or 0)
    phase = state.get("phase") or 0
    taken_in = phase >= appstate.PHASE_SORT
    unread = _unread().get("documents", 0) + int((state.get("rejected") or {}).get("documents", 0))
    known_total = max(held, int(found.get("documents") or 0))
    counts = {
        "held": held,
        "sorted": int(tally["sorted"] or 0),
        "understood": int(tally["understood"] or 0),
        "total": held if taken_in else known_total,
        "done": min(held if taken_in else known_total, held if taken_in else max(held, _gone_through().get("documents", 0))),
        "unread": unread,
        "copies": max(0, known_total - held - unread) if taken_in else 0,
        "taken_in": int(taken_in),
    }
    return [_step_stage(number, spec, counts, phase) for number, spec in enumerate(STEP_WORDS, 1)]


def _reading_now(s: dict[str, Any]) -> dict[str, Any] | None:
    """Step 1: the file the reader says it is on (it writes the name as it starts each one), and how long it has been on it."""
    try:
        name, _, step = seal.read_note(appstate.parsed_dir() / ".now")[:400].partition("\n")
    except (OSError, ValueError):  # no note yet, or a sealed one this app cannot open
        return None
    if not name:
        return None
    step = step.strip() or "reading the text"
    if s.get("reading_name") != name:
        s["reading_name"], s["reading_since"] = name, time.monotonic()
    return {"name": name, "step": step, "percent": None, "estimated": False, "seconds": int(time.monotonic() - s["reading_since"])}


def _file_now(s: dict[str, Any], conn) -> dict[str, Any] | None:
    """The file being worked on: what is being done to it, the seconds so far and how far along it is. A medical document read in parts is exact for the parts finished
    (part 3 of 9 means two are done) and, inside the part being read, an estimate from how long a model call usually takes (`estimated`), so the bar keeps moving while the
    seconds do. A file that takes one model call is that estimate alone. Until one call has finished in this read the usual time is a first guess."""
    if s["running"] and s.get("phase") == 1:
        return _reading_now(s)
    if not (s["running"] and s.get("now")):
        return None
    name, step, detail = s["now"]
    seconds = int(time.monotonic() - s.get("now_since", time.monotonic()))
    percent, estimated, doing = None, False, step
    if step in ("sorting", "reading part"):
        usual = trace.average_seconds(conn, s.get("run", "")) or FIRST_GUESS_SECONDS
        inside = min(0.95, seconds / usual)  # how far through the call being waited for, never quite done
        part = re.search(r"part (\d+) of (\d+)", detail)
        if step == "reading part" and part:
            percent = round(((int(part[1]) - 1) + inside) * 100 / int(part[2]), 1)
            doing = detail  # "reading part 1 of 2"
        else:
            percent = round(inside * 100, 1)
        estimated = True
    return {"name": name, "step": doing, "percent": percent, "estimated": estimated, "seconds": seconds}


def _steps_for_now(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Return zero-count stages immediately while the first database tally runs."""
    empty = {
        "held": 0,
        "sorted": 0,
        "understood": 0,
        "total": 0,
        "done": 0,
        "unread": 0,
        "copies": 0,
        "taken_in": 0,
    }
    phase = state.get("phase") or 0
    return [_step_stage(number, spec, empty, phase) for number, spec in enumerate(STEP_WORDS, 1)]


def _counted(state: State, conn, s: dict[str, Any]) -> dict[str, Any]:
    """The parts of the status that count through the whole database (the steps, the files waiting, the files just done). Like every count here they are reused for a few seconds and
    brought up to date in the background: a status question must never wait for the database, however big it is or busy a read keeps it."""
    snapshot: dict[str, Any] = {key: s.get(key) for key in ("phase", "run", "now")} | {"rejected": dict(s.get("rejected") or {})}

    def make(c) -> dict[str, Any]:
        return {
            "steps": _steps(c, snapshot),
            "waiting": judging.waiting_files(c, (snapshot.get("now") or ("",))[0]),
            "recent": trace.finished(c, snapshot.get("run") or ""),
        }

    return _cached(f"counted:{snapshot['phase']}", make, state, conn, first={"steps": _steps_for_now(snapshot), "waiting": [], "recent": []})


def _scan_status(state: State, conn, query: dict[str, str]) -> dict:
    s = state.scan
    reading = bool(s["running"] and s.get("phase") == 1)  # step 1 shows the one file being read, nothing about files finished or still to come
    counted = _counted(state, conn, s) if s["running"] else {"recent": [], "waiting": [], "steps": []}
    return {
        "running": s["running"],
        "progress": s["progress"],
        "file": _file_now(s, conn),
        "recent": [] if reading else counted["recent"],
        "waiting": [] if reading else counted["waiting"],
        "steps": counted["steps"],
        "unread_files": [*_unread_files(), *(s.get("rejected_files") or [])][
            :50
        ],  # what the last round could not read stays on the card after the read, until a round reads it
        "summary": s["summary"],
        "problems": s["problems"],
        "needs_check": [],
        "parts": _parts(state, conn),
        "paused": bool(s["running"] and state.control == "pause"),
        "stopping": bool(s["running"] and state.control == "stop"),
    }
