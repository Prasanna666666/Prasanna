"""The Setup page: the owner types or pastes the documents folder and the photo folder into fields, and Atlas remembers them.

Owner decision (22 Dec 2026): no Terminal prompts for folders. The page checks that each path is an existing folder, then saves
it to the owner's home folder (~/.atlas_docs_folder and ~/.atlas_photos_folder, the same files the Mac launcher reads) and
switches the website to it. The chat's document index is set when the Core starts, so the page says to restart for the chat.
"""

from __future__ import annotations

import html
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from atlas_briefing_web import CATEGORY_NAMES
from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

from atlas_core.location_triggers import DISCLOSURE

DOCS_FILE = ".atlas_docs_folder"
PHOTOS_FILE = ".atlas_photos_folder"


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def clean_path(raw: str) -> str:
    """The typed path with surrounding spaces and one matching pair of quotes removed, and ~ expanded. Empty when nothing was typed.
    A quote that is part of a folder's name (only at one end) is kept."""
    text = raw.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip()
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


FOLDER_PROMPTS = {"docs": "Choose the documents folder for Atlas", "photos": "Choose the photos folder for Atlas"}


def native_folder_picker(prompt: str) -> str | None:
    """The Mac's own folder picker (Finder). None when the owner cancels or the picker cannot be opened."""
    script = f'POSIX path of (choose folder with prompt "{prompt}")'  # a fixed prompt: no owner text reaches the script
    try:
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600, check=False)  # noqa: S603, S607
    except (OSError, subprocess.SubprocessError):
        return None
    picked = done.stdout.strip()
    return str(Path(picked)) if done.returncode == 0 and picked else None


def choose_folder(site: Any, kind: str, home: Path, picker: Callable[[str], str | None] = native_folder_picker) -> tuple[bool, str]:
    """The Settings button: the owner picks a folder in the Mac's picker; no path is typed. Checked and saved like a typed folder."""
    if kind not in FOLDER_PROMPTS:
        return False, "Choose the documents folder or the photos folder."
    if picker is native_folder_picker and sys.platform != "darwin":
        return False, "Choosing a folder opens the Mac's folder picker. Open Atlas on the Mac to choose one. The folder is unchanged."
    picked = picker(FOLDER_PROMPTS[kind])
    if not picked:
        return False, "No folder was chosen. The folder is unchanged."
    problem = check_folder(picked)
    if problem is not None:
        return False, problem
    if kind == "docs":  # photos follow the documents folder unless they were set to their own folder
        photos = "" if site.photos == site.docs else str(site.photos)
        return save_folders(site, {"docs": picked, "photos": photos}, home)
    return save_folders(site, {"docs": str(site.docs), "photos": picked}, home)


RESEARCH_PATH = "/v1/settings/public-research"  # the Core's owner settings; its chat_internet field is "Internet for answers"


def save_chat_internet(site: Any, value: str) -> tuple[bool, str]:
    """The Settings switch for "Internet for answers": the Core saves the owner's value, and the website shows the value it saved."""
    link = getattr(site, "core_link", None)
    if value not in ("on", "off") or link is None:
        return False, "Internet for answers was not changed. Check that Atlas is connected, then try again."
    reply = link.post(RESEARCH_PATH, {"chat_internet": value == "on"})
    if reply is None or not isinstance(reply.get("chat_internet"), bool):
        return False, "Internet for answers was not changed. Check that Atlas is connected, then try again."
    if reply["chat_internet"]:
        return True, "Internet for answers is on."
    return True, "Internet for answers is off."


def save_folders(site: Any, form: dict[str, str], home: Path) -> tuple[bool, str]:
    """Check both fields and, when both are fine, remember them and switch the website to them."""
    if "chat_internet" in form:  # the Settings switch posts this one field alone; the folders are left as they are
        return save_chat_internet(site, str(form.get("chat_internet", "")))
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
    return True, "Saved."


def _backup_card(backup: dict[str, Any] | None) -> str:
    """UC-L15: an integrity check is not a restore test, so the two are never shown as the same thing."""
    if backup is None or backup.get("recovery") not in ("none", "integrity_only", "restore_verified"):
        return "<div class='muted'>Backup status unavailable.</div>"
    made = _e(str(backup.get("latest_verified_at") or ""))
    if backup["recovery"] == "restore_verified":
        return f"<div>Latest backup ({made}): <strong>restore verified</strong> on {_e(str(backup.get('restore_verified_at') or ''))}.</div>"
    if backup["recovery"] == "integrity_only":
        return f"<div>Latest backup ({made}): <strong>checked for damage only</strong>.</div>"
    return "<div>There is <strong>no verified backup</strong>.</div>"


_PRESSURE = {"ok": "There is enough free space", "low": "The disk is low on space", "critical": "The disk is critically low on space"}
_STORAGE_CODES = {
    "tasks": "Tasks",
    "designation": "Sign-in and device records",
    "owner_edits": "Your own records",
    "sensitive_records": "Finance and health records",
    "action_audit": "Action history",
    "indexes": "Search indexes",
    "tell_owner": "telling you",
    "defer_index_growth": "putting off index growth",
    "pause_index_growth": "pausing index growth",
    "defer_new_backups_to_other_volume": "putting off new backups until another disk is used",
    "refuse_new_backups_here": "refusing new backups on this disk",
}


def _size(value: object) -> str:
    if not isinstance(value, int):
        return "unknown"
    for unit, scale in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if value >= scale:
            return f"{value / scale:.1f} {unit}"
    return f"{value} bytes"


def _code(value: object) -> str:
    return _e(_STORAGE_CODES.get(str(value), str(value).replace("_", " ").capitalize()))


_REBUILD_STATES = {
    "idle": "no rebuild asked for",
    "queued": "rebuild queued",
    "rebuilding": "rebuilding now",
    "finished": "rebuild finished",
}


def _items(row: dict[str, Any] | None) -> str:
    """The counts the index already holds for one source; nothing is read or scanned to show them."""
    if row is None or not isinstance(row.get("indexed"), int) or not isinstance(row.get("total"), int):
        return "Items indexed: not measured."
    partial = " (partial)" if row.get("coverage_limited") or row.get("state") == "building" else ""
    return f"Items indexed: {row['indexed']} of {row['total']} listed{partial}."


def _rebuild_form(source: str, state: str, row: dict[str, Any] | None) -> str:
    """UC-044: the owner's explicit request to rebuild one source's derived cache; not offered while one is already asked for.
    PRD-Q05: nor before the owner has asked for that source to be indexed, because the Core would queue it and never start it.
    `row` is the source's index status; without one, that choice is unknown and no button is offered."""
    if row is None:
        return " Rebuild unavailable."
    if row.get("indexing_off"):
        return " Rebuild unavailable."
    if state not in ("idle", "finished"):
        return ""
    return (
        "<form method='post' action='/settings/rebuild-cache'>"
        f"<input type='hidden' name='source_type' value='{_e(source)}'>"
        f"<button class='btn ghost' type='submit'>Rebuild {_e(source)} search cache</button></form>"
    )


def _caches(storage: dict[str, Any], index: dict[str, Any] | None) -> str:
    """UC-044: each allowed source's known item counts and its derived search cache. Originals are never held, so their size is not measured."""
    counts = {str(row.get("source_type")): row for row in (index or {}).get("sources", [])}
    rows = ""
    for row in storage.get("index_rebuilds", []):
        source, state = str(row.get("source_type")), str(row.get("state"))
        known = counts.pop(source, None)
        rows += (
            f"<li>{_e(source.capitalize())} search index: {_size(row.get('bytes'))}, {_e(_REBUILD_STATES.get(state, 'state unknown'))}. "
            f"{_items(known)}{_rebuild_form(source, state, known)}</li>"
        )
    rows += "".join(f"<li>{_e(source.capitalize())}: {_items(row)}</li>" for source, row in counts.items())
    if not rows:
        return "<div class='muted'>Usage by source: not measured.</div>"
    return f"<ul>{rows}</ul>"


def _storage_card(storage: dict[str, Any] | None, index: dict[str, Any] | None = None) -> str:
    """UC-L24, UC-L25: the Core's storage view as it is now. The one control asks for a search cache to be rebuilt."""
    if storage is None or storage.get("pressure") not in _PRESSURE:
        return "<div class='muted'>Storage status unavailable.</div>"
    held = "".join(f"<li>{_code(row.get('category'))}: {_size(row.get('bytes'))}</li>" for row in storage.get("categories", []))
    doing = ", ".join(_code(code) for code in storage.get("doing", []))
    return (
        f"<div><strong>{_PRESSURE[storage['pressure']]}.</strong> {_size(storage.get('free_bytes'))} free of {_size(storage.get('total_bytes'))}.</div>"
        + (f"<div>Atlas is: {doing}.</div>" if doing else "")
        + f"<ul>{held}</ul>{_caches(storage, index)}"
    )


PLACE_SCRIPT = """<div id='place-source-state' role='status'>Checking…</div>
<script>(() => {
  const state = document.getElementById('place-source-state');
  let watch = null, generation = 0, halted = false, checking = false, sending = false;
  const source = navigator.geolocation;
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('atlas-place-reminders') : null;
  function stop(message, terminal = false) {
    generation++;
    if (watch !== null) source.clearWatch(watch);
    watch = null;
    if (terminal) halted = true;
    state.textContent = message;
  }
  async function current() {
    try {
      const response = await fetch('/places/status', {cache: 'no-store'});
      return response.ok && (await response.json()).wants_location === true;
    } catch (_) { return false; }
  }
  function denied() {
    stop('Browser permission is off.', true);
    if (channel) channel.postMessage('off');
    // A browser permission revocation also turns the Core reminders off; never silently restart.
    fetch('/places', {method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: new URLSearchParams({action: 'turn_off'})}).catch(() => {});
  }
  async function position(p) {
    if (halted || document.hidden || watch === null || sending) return;
    sending = true;
    const token = generation;
    try {
      if (!await current()) {
        stop('Reminders are off or Atlas is unavailable.', true);
        return;
      }
      if (token !== generation || halted || document.hidden) return;
      const c = p.coords;
      const reply = await fetch('/places/fix', {method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: new URLSearchParams({lat: c.latitude, lon: c.longitude, accuracy_m: c.accuracy})});
      if (!reply.ok) stop('Atlas did not accept the position.', true);
      else if (token === generation) state.textContent = 'Browser permission granted.';
    } catch (_) { stop('Atlas is unavailable.', true); }
    finally { sending = false; }
  }
  async function check() {
    if (halted || document.hidden || checking) return;
    checking = true;
    const token = generation;
    try {
      if (!await current()) {
        stop('Reminders are off or Atlas is unavailable.', true);
        return;
      }
      if (token !== generation || halted || document.hidden || watch !== null) return;
      if (!source) {
        stop('This browser does not support location.', true);
        return;
      }
      if (navigator.permissions) {
        try {
          const permission = await navigator.permissions.query({name: 'geolocation'});
          if (token !== generation || halted || document.hidden) return;
          if (permission.state === 'denied') { denied(); return; }
          permission.onchange = () => { if (permission.state === 'denied') denied(); };
        } catch (_) { /* browser will still request its own permission */ }
      }
      if (token !== generation || halted || document.hidden) return;
      state.textContent = 'Waiting for browser location permission or a position…';
      try {
        watch = source.watchPosition(position, error => {
          if (error.code === 1) denied();
          else stop('Browser location is unavailable.', true);
        }, {enableHighAccuracy: false});
      } catch (_) { stop('Browser location is unavailable.', true); }
    } finally { checking = false; }
  }
  if (channel) channel.onmessage = event => {
    if (event.data === 'off') stop('Reminders changed in another tab.', true);
  };
  document.addEventListener('submit', event => {
    const form = event.target;
    if (form.getAttribute('action') !== '/places') return;
    const action = form.querySelector('[name="action"]');
    if (action && (action.value === 'disable' || action.value === 'turn_off')) {
      stop('Turning reminders off…', true);
      if (channel) channel.postMessage('off');
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop('Location paused.');
    else void check();
  });
  window.addEventListener('pagehide', () => {
    stop('Location paused.', true);
    if (channel) channel.close();
  });
  void check();
  setInterval(check, 2000);
})()</script>"""


def place_body(form: dict[str, str]) -> dict[str, Any] | None:
    """The Core request for one place-reminder form; None when a number is not a number."""
    action = form.get("action", "")
    try:
        if action == "add":
            numbers = {key: float(form.get(key, "")) for key in ("lat", "lon", "radius_m")}
            return {"action": action, "on": form.get("on", ""), **numbers}
        if action == "enable":
            return {"action": action, "id": form.get("id", ""), "acknowledged_version": int(form.get("acknowledged_version", ""))}
    except ValueError:
        return None
    if action == "disable":
        return {"action": action, "id": form.get("id", "")}
    return {"action": action} if action == "turn_off" else None


def fix_body(form: dict[str, str]) -> dict[str, float] | None:
    """Read a location fix from the form, or return None when a number is not valid."""
    try:
        return {key: float(form.get(key, "")) for key in ("lat", "lon", "accuracy_m")}
    except ValueError:
        return None


def _places_card(places: dict[str, Any] | None) -> str:
    """UC-037: the disclosure (folded away until opened), then add, enable, disable and turn off. The browser is asked for a position only while a reminder is on."""
    if places is None:
        return "<div class='muted'>Place reminders unavailable.</div>"
    version = _e(places.get("disclosure_version"))
    rows = ""
    for t in places.get("triggers", []):
        ident = f"<input type='hidden' name='id' value='{_e(t['id'])}'>"
        if t["enabled"]:
            control = f"<input type='hidden' name='action' value='disable'>{ident}<button type='submit'>Turn off</button>"
        else:
            control = (
                f"<input type='hidden' name='action' value='enable'>{ident}<label><input type='checkbox' name='acknowledged_version' "
                f"value='{version}' required> I have read the permission and battery notes</label> <button type='submit'>Turn on</button>"
            )
        state = "on" if t["enabled"] else "off"
        rows += f"<form method='post' action='/places'><div>{_e(t['id'])}: {_e(t['on'])}, {_e(t['radius_m'])} m, {state}</div>{control}</form>"
    notes = "".join(f"<div>{_e(DISCLOSURE[key])}</div>" for key in ("permission", "battery", "kept"))
    return f"<details><summary>Permission and battery notes</summary>{notes}</details>{rows}" + (
        f"<form method='post' action='/places'><span>Place reminders</span><input type='hidden' name='action' value='turn_off'><button type='submit'>Turn all off</button></form>{PLACE_SCRIPT}"
        if places.get("wants_location")
        else "<div class='line-row' role='status'><strong>Place reminders</strong><span class='muted'>Off</span></div>"
    )


SETTINGS_SCRIPT = """<script>(function(){var root=document.documentElement;function show(){var now='';try{now=localStorage.getItem('atlas-theme')||'';}catch(e){}document.querySelectorAll('[data-theme-pick]').forEach(function(b){var on=b.getAttribute('data-theme-pick')===now;b.classList.toggle('on',on);b.setAttribute('aria-pressed',String(on));});}
document.querySelectorAll('[data-theme-pick]').forEach(function(b){b.addEventListener('click',function(){var want=b.getAttribute('data-theme-pick');if(want)root.setAttribute('data-theme',want);try{if(want)localStorage.setItem('atlas-theme',want);else localStorage.removeItem('atlas-theme');}catch(e){}if(window.atlasTheme)window.atlasTheme();show();});});show();})();</script>"""


ICONS = {  # one drawn sign for each line, on a 24 grid
    "globe": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18",
    "search": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l5 5",
    "theme": "M12 3a9 9 0 1 0 0 18zM12 3a9 9 0 0 1 0 18",
    "memory": "M6 4h12v17l-6-4-6 4z",
    "talk": "M4 5h16v11H10l-5 4v-4H4zM8 9h8M8 12h5",
    "mail": "M4 6h16v12H4zM4 7l8 6 8-6",
    "file": "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
    "notes": "M5 4h14v16H5zM9 9h6M9 13h6M9 17h3",
    "photo": "M4 5h16v14H4zM4 16l5-5 4 4 2-2 5 4M15.500 8.500h.01",
    "link": "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
    "shield": "M12 3l8 3v6c0 5-4 8-8 9-4-1-8-4-8-9V6zM9 12l2 2 4-4",
    "bell": "M6 16V11a6 6 0 0 1 12 0v5l2 2H4zM10 21h4",
    "backup": "M4 12a8 8 0 1 1 3 6M4 19v-5h5M12 8v4l3 2",
    "packet": "M4 8h16v12H4zM9 8V5h6v3M12 11v6M9 14h6",
}


def _row(label: str, control: str = "", detail: str = "", href: str = "", icon: str = "") -> str:
    """One line of Settings: what it is, its value, and its control at the end of the line. With `href` the whole line opens that page."""
    small = f"<small>{detail}</small>" if detail else ""
    inside = f"<span class='what'><strong>{_e(label)}</strong>{small}</span>"
    if icon:
        inside = f"<svg class='sign' viewBox='0 0 24 24' aria-hidden='true'><path d='{ICONS[icon]}'/></svg>{inside}"
    if href:
        return f"<a class='line-row' href='{_e(href)}'>{inside}<svg class='go' viewBox='0 0 24 24' aria-hidden='true'><path d='m9 5 7 7-7 7'/></svg></a>"
    return f"<div class='line-row'>{inside}{control}</div>"


def _switch(label: str, action: str, on: bool, fields: dict[str, str]) -> str:
    """A real switch: one button that sends the opposite value. The Core stores it; the page shows what the Core then reports."""
    hidden = "".join(f"<input type='hidden' name='{_e(name)}' value='{_e(value)}'>" for name, value in fields.items())
    return (
        f"<form method='post' action='{_e(action)}'>{hidden}<button type='submit' role='switch' class='switch' aria-checked='{'true' if on else 'false'}' "
        f"aria-label='{_e(label)}'><i></i></button></form>"
    )


def _when(row: dict[str, Any]) -> str:
    """When this source was last updated, in the owner's own time."""
    if row.get("updating"):
        return "Updating now"
    try:
        moment = datetime.fromisoformat(str(row.get("last_poll_at"))).astimezone()
    except ValueError:
        return "Not updated yet"
    day = "today" if moment.date() == datetime.now(moment.tzinfo).date() else f"{moment.day} {moment:%B}"
    return f"Updated {day} at {moment:%H:%M}"


MORNING = {"mail": "Mail", "notes": "Notes, reminders and calendar"}


EVERY = {5: "5 min", 15: "15 min", 60: "1 hour", 1440: "1 day"}  # the one frequency all automatic updates share
UPDATED = (*MORNING, "documents", "photos")


def _update_controls(rows: dict[str, dict[str, Any]]) -> str:
    """How often everything updates by itself, and one button that updates every connected source now."""
    connected = [rows[source] for source in UPDATED if source in rows and rows[source].get("state") != "stopped"]
    if not connected:
        return ""
    chosen = {row.get("cadence_minutes") for row in connected}
    choices = "".join(
        f"<button class='soft' type='submit' name='every' value='{minutes}' aria-pressed='{'true' if chosen == {minutes} else 'false'}'>{label}</button>"
        for minutes, label in EVERY.items()
    )
    often = f"<form method='post' action='/setup/update'><input type='hidden' name='source' value='all'><span class='controls'>{choices}</span></form>"
    now = "<form method='post' action='/setup/update'><input type='hidden' name='source' value='all'><input type='hidden' name='now' value='yes'><button class='soft' type='submit' aria-label='Update all connected sources now'>Update now</button></form>"
    return f"<div class='line-row wraps'><span class='what'><strong>Update every</strong></span><span class='controls'>{often}</span></div><div class='line-row wraps'><span class='what'><strong>Update everything</strong></span><span class='controls'>{now}</span></div>"


NOT_OPENED = {
    "contains_a_program_or_macro": "has a program or macro inside",
    "contains_another_file": "has another program inside",
    "not_what_its_name_says": "is not the kind of file its name says",
    "unpacks_to_too_much": "unpacks to far too much",
    "encrypted": "is locked with a password",
    "a_kind_atlas_does_not_open": "is a kind Atlas does not open",
    "too_large": "is too large",
    "oversized": "is too large",
    "too_many_files": "was one of too many files",
    "ocr_required": "is a scan without text",
}


def _attachments_row(source: str, row: dict[str, Any]) -> str:
    """The switch for reading attached files, and on a tap the files that were not opened, each with its reason."""
    on, files = row.get("attachments") is True, row.get("unopened") or []
    switch = _switch("Read mail attachments", "/setup/update", on, {"source": source, "files": "off" if on else "on"})
    out = f"<div class='sub-row'><span>{'Attachments too. Each file is checked before it is opened' if on else 'Attachments: off'}</span>{switch}</div>"
    if files:
        said = "".join(f"<li>{_e(f['name'])} {_e(NOT_OPENED.get(f['reason'], 'could not be read'))}</li>" for f in files)
        out += f"<details class='more-sizes'><summary>{len(files)} not opened</summary><ul>{said}</ul></details>"
    return out


def every_source(rows: list[dict[str, Any]], change: dict[str, Any]) -> list[dict[str, Any]]:
    """One change, for each connected source, including those whose automatic update is off."""
    available = {str(row.get("watcher_id")) for row in rows if isinstance(row, dict) and row.get("state") != "stopped"}
    return [{"watcher_id": source, **change} for source in UPDATED if source in available]


def update_requests(form: dict[str, str]) -> list[dict[str, Any]]:
    """What an update control asks the Core for; nothing for a form this page never made."""
    source = form.get("source", "")
    if source == "all":
        every = {str(minutes): minutes for minutes in EVERY}.get(form.get("every", ""))
        change = {"update_now": True} if form.get("now") == "yes" else {"cadence_minutes": every} if every else None
        return [] if change is None else [{"watcher_id": "all", **change}]
    if source in MORNING and form.get("auto") in ("on", "off"):
        return [{"watcher_id": source, "paused": form["auto"] == "off"}]
    if source in ("documents", "photos") and form.get("auto") in ("on", "off"):
        return [{"watcher_id": source, "paused": form["auto"] == "off"}]
    if source == "photos" and form.get("kind") in DETECTS and form.get("look") in ("on", "off"):
        return [{"watcher_id": source, "detects": {form["kind"]: form["look"] == "on"}}]
    if source == "mail" and form.get("files") in ("on", "off"):
        return [{"watcher_id": source, "read_attachments": form["files"] == "on"}]
    return []


DETECTS = {
    "things": "Things and scenes",
    "animals": "Animals",
    "people": "People",
    "words": "Written words",
    "codes": "Documents and codes",
    "colours": "Colours",
    "picture": "Light, sharpness and time of day",
}


def _detect_rows(row: dict[str, Any] | None) -> str:
    """What Atlas looks for in photos, one switch each, behind one tap."""
    kinds = (row or {}).get("detects") or {}
    if not kinds:
        return ""
    lines = "".join(
        _row(
            DETECTS[kind],
            _switch(f"Look for {DETECTS[kind].lower()} in photos", "/setup/update", on, {"source": "photos", "kind": kind, "look": "off" if on else "on"}),
        )
        for kind, on in kinds.items()
        if kind in DETECTS
    )
    return f"<details class='more-sizes'><summary>What to look for in photos</summary>{lines}</details>"


SOURCE_WORDS = {"connected": "Connected", "not_connected": "Not connected", "needs_setup": "Needs one step", "blocked": "Not available yet"}
SOURCE_PAGES = {
    "mail": "/mail/connect",
    "travel": "/pages/travel",
    "weather": "/pages/travel",
}  # where the one step is done; every other source is allowed on /consent
SHOWN_ABOVE = ("mail", "mail_attachments", "calendar", "notes", "documents", "photos")  # in the list at the top of Settings
SOURCE_STEPS = {"allow": "Allow", "connect": "Connect", "setup": "Set up"}


def _source_rows(reply: dict[str, Any] | None) -> str:
    """SRC-09: every source once, as the Core reports it: its state in one word and at most one step."""
    out = ""
    for row in (reply or {}).get("sources", []):
        ident, step = str(row.get("id")), SOURCE_STEPS.get(str(row.get("action")))
        where = "/consent" if row.get("action") == "allow" else SOURCE_PAGES.get(ident, "/consent")
        said, title = SOURCE_WORDS.get(str(row.get("status")), ""), str(row.get("title"))
        button = f"<a class='soft' href='{where}' aria-label='{step} {_e(title)}'>{step}</a>"
        out += _row(title, button, said) if step else _row(title, f"<span class='state'>{said}</span>")
    return out


def _notice_rows(reply: dict[str, Any] | None) -> str:
    """NOT-01: one switch for each kind of notice. The Core keeps the choice and raises nothing of a kind that is off."""
    return "".join(
        _row(
            CATEGORY_NAMES[kind],
            _switch(f"Notify: {CATEGORY_NAMES[kind].lower()}", "/setup/notify", on, {"category": kind, "on": "no" if on else "yes"}),
        )
        for kind, on in ((str(c.get("category")), c.get("on") is True) for c in (reply or {}).get("categories", []))
        if kind in CATEGORY_NAMES
    )


def _folder_row(label: str, kind: str, folder: Any, updated: dict[str, Any] | None = None) -> str:
    button = f"<form method='post' action='/setup/choose'><input type='hidden' name='kind' value='{kind}'><button class='soft' type='submit' aria-label='Choose {label.lower()} folder'>Folder</button></form>"
    said = "" if updated is None else f" · {_e(_when(updated))}"
    where = f"<span title='{_e(folder)}'>{_e(Path(str(folder)).name or folder)}</span>{said}"
    controls = button
    if updated is not None and updated.get("state") != "stopped":
        on = updated.get("state") != "paused"
        switch = _switch(f"Update {label.lower()} automatically", "/setup/update", on, {"source": kind, "auto": "off" if on else "on"})
        controls = f"<span class='controls'>{button}{switch}</span>"
    else:
        controls = f"<span class='controls'>{button}</span>"
    return _row(label, controls, where, icon="photo" if kind == "photos" else "file")


READ_AS = {"mail": "Mail and attachments", "notes": "Notes", "documents": "Documents", "photos": "Photos"}  # the names /status.json uses


def _progress(index: dict[str, Any] | None, source: str) -> str:
    """The live bar of one source: drawn now, and redrawn by the page's script while reading goes on."""
    inside = ""
    for row in (index or {}).get("sources", []):
        total, left = row.get("total"), row.get("pending")
        if row.get("source_type") == source and isinstance(total, int) and total and isinstance(left, int) and left > 0:
            done = (total - min(left, total)) * 100 // total
            inside = f"<progress max='100' value='{done}'></progress><b>{done}% · {left:,} left</b>"
    return f"<div class='live' data-read='{READ_AS[source]}'>{inside}</div>"


def _step(row: dict[str, Any] | None) -> str:
    """The one thing still to do for a source, as a button; '' when there is none."""
    step = SOURCE_STEPS.get(str((row or {}).get("action")))
    if not row or not step:
        return ""
    where = "/consent" if row.get("action") == "allow" else SOURCE_PAGES.get(str(row.get("id")), "/consent")
    return f"<a class='soft' href='{where}' aria-label='{step} {_e(row.get('title'))}'>{step}</a>"


def _state(row: dict[str, Any] | None, watched: dict[str, Any] | None) -> str:
    """One source's state in words: connected or not, and when it was last updated."""
    said = [SOURCE_WORDS.get(str((row or {}).get("status")), ""), _when(watched) if watched else ""]
    return _e(" · ".join(word for word in said if word))


def _data_list(site: Any, listed: list[dict[str, Any]], rows: dict[str, dict[str, Any]], index: dict[str, Any] | None) -> str:
    """Every source once, each with its state, its progress and its own buttons."""
    sources = {str(row.get("id")): row for row in listed}
    out = ""
    mail, watched = sources.get("mail"), rows.get("mail")
    if mail or watched:
        name = str((mail or {}).get("title") or MORNING["mail"])
        controls = _step(mail)
        if watched:
            on = watched.get("state") != "paused"
            controls += _switch("Update mail automatically", "/setup/update", on, {"source": "mail", "auto": "off" if on else "on"})
        out += _row(name, f"<span class='controls'>{controls}</span>", _state(mail, watched), icon="mail") + _progress(index, "mail")
        if watched and "attachments" in watched:
            out += _attachments_row("mail", watched)
    calendar, notes, watched = sources.get("calendar"), sources.get("notes"), rows.get("notes")
    if calendar or notes or watched:
        controls = _step(calendar) + _step(notes)
        if watched:
            on = watched.get("state") != "paused"
            controls += _switch(f"Update {MORNING['notes'].lower()} automatically", "/setup/update", on, {"source": "notes", "auto": "off" if on else "on"})
        said = _state(notes, watched)
        if calendar:
            said = " · ".join(word for word in (said, f"Calendar: {_state(calendar, None).lower()}") if word)
        out += _row(MORNING["notes"], f"<span class='controls'>{controls}</span>", said, icon="notes") + _progress(index, "notes")
    out += _folder_row("Documents", "docs", site.docs, rows.get("documents")) + _progress(index, "documents")
    out += _folder_row("Photos", "photos", site.photos, rows.get("photos")) + _progress(index, "photos")
    return out


def _disk_card(storage: dict[str, Any] | None, core: str) -> str:
    """The top of Settings: whether Atlas runs, and a warning when the disk runs short."""
    ready = "Atlas is running" if core else "Atlas is not running"
    line = f"<span class='run{'' if core else ' off'}'>{ready}</span>"
    if storage is None or storage.get("pressure") not in _PRESSURE:
        return f"<div class='mac'>{line}</div>"
    if storage["pressure"] == "ok":  # disk space is news only when it runs short
        return f"<div class='mac'>{line}</div>"
    return f"<div class='mac'>{line}<strong>Disk nearly full: {_size(storage.get('free_bytes'))} free</strong></div>"


def _read_tiles(index: dict[str, Any] | None) -> str:
    """How much of each source Atlas has read: one number each, with a line only where something is still missing."""
    out = ""
    for row in (index or {}).get("sources", []):
        have, whole = row.get("indexed"), row.get("total")
        if not isinstance(have, int) or not isinstance(whole, int) or not whole:
            continue
        rest = f"<small>{whole - have} still to read</small>" if have < whole else ""
        out += f"<li><strong>{have}</strong><span>{_e(str(row.get('source_type')).capitalize())}</span>{rest}</li>"
    return f"<ul class='read'>{out}</ul>" if out else ""


def _backup_line(backup: dict[str, Any] | None) -> str:
    """UC-L15: an integrity check is never shown as a restore test."""
    state = (backup or {}).get("recovery")
    words = {"none": "No verified backup", "integrity_only": "Checked for damage only", "restore_verified": "Restore verified"}
    when = _e(str((backup or {}).get("restore_verified_at" if state == "restore_verified" else "latest_verified_at") or "")[:10])
    return f"{words.get(str(state), 'Backup status unavailable')}{' · ' + when if when and state in words else ''}"


def settings_page(  # noqa: PLR0913 - one named input per group
    site: Any,
    notice: str = "",
    internet: bool | None = None,
    backup: dict[str, Any] | None = None,
    storage: dict[str, Any] | None = None,
    index: dict[str, Any] | None = None,
    places: dict[str, Any] | None = None,
    chat_internet: bool | None = None,
    sources: str = "",
) -> bytes:
    """Settings: how Atlas is doing, then one page: the connections first, everything occasional under "More". Each line is a name, its value and one control; nothing is typed."""
    alert = f"<div class='toast' role='status'>{_e(notice)}</div>" if notice else ""
    link = getattr(site, "core_link", None)
    if chat_internet is None:  # read the Core's value here: the same owner switch the apps and the chat use
        state = link.fetch(RESEARCH_PATH) if link is not None else None
        chat_internet = state.get("chat_internet") if isinstance(state, dict) and isinstance(state.get("chat_internet"), bool) else None
    off = "<span class='muted'>Unavailable</span>"
    on = bool(internet) and bool(chat_internet)  # one switch for the owner; the Core still keeps its two gates
    web = off if internet is None or chat_internet is None else _switch("Internet", "/setup/save", on, {"internet": "off" if on else "on"})
    watched = link.fetch("/v1/watchers") if link is not None else None
    rows = {str(row["watcher_id"]): row for row in (watched or {}).get("watchers", []) if row.get("state") != "stopped"}
    reply = link.fetch("/v1/sources") if link is not None else None
    listed = (reply or {}).get("sources", [])
    rest = _source_rows({"sources": [row for row in listed if row.get("id") not in SHOWN_ABOVE]})
    themes = "<span class='themes' role='group' aria-label='Theme'><button type='button' data-theme-pick='light'>Light</button><button type='button' data-theme-pick='dark'>Dark</button><button type='button' data-theme-pick=''>Auto</button></span>"
    notices = _notice_rows(link.fetch("/v1/notifications") if link is not None else None)
    near = f"<div class='lines'><div class='places-box'>{_places_card(places)}</div></div>" if (places or {}).get("triggers") else ""
    controls = _update_controls(rows)  # always in view: update now, and how often by itself
    connections = (
        "<h2>Connections</h2>"
        + (f"<div class='lines'>{controls}</div>" if controls else "")
        + f"<div class='lines' id='reading'>{_data_list(site, listed, rows, index)}</div>"
    )
    everyday = (
        "<div class='lines'>"
        + _row("Internet", web, "Your data never leaves", icon="globe")
        + _row("Theme", themes, icon="theme")
        + _row("Backup and recovery", detail=_backup_line(backup), href="/recovery", icon="backup")
        + "</div>"
    )
    more = (
        "<details class='more-sizes'><summary>More</summary>"
        + _read_tiles(index)
        + "<div class='lines'>"
        + _detect_rows(rows.get("photos"))
        + rest
        + _row("All connections", href="/connections", icon="link")
        + _row("What Atlas may read", href="/consent", icon="shield")
        + "</div>"
        + (f"<div class='lines pairs'>{notices}</div>" if notices else f"<div class='lines'>{_row('Notifications', off, icon='bell')}</div>")
        + near
        + "<div class='lines'>"
        + _row("Memory", href="/memory", icon="memory")
        + _row("Practice a conversation", href="/home?practice=1", icon="talk")
        + (_row("Search the web yourself", href="/home?lookup=1", icon="search") if internet else "")
        + _row("Emergency packet", href="/emergency", icon="packet")
        + f"</div><details class='lines more-sizes'><summary>Details</summary>{_storage_card(storage, index)}{sources}</details></details>"
    )
    body = f"{_disk_card(storage, 'on' if watched is not None else '')}{connections}{everyday}{more}"
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas settings</title><style>"
        + _CSS
        + SETTINGS_CSS
        + "</style></head><body>"
        + open_shell("settings")
        + f"<h1>Settings</h1>{alert}<div class='settings'>{body}</div>"
        + close_shell()
        + SETTINGS_SCRIPT
        + "</body></html>"
    )
    return page.encode()


SETTINGS_CSS = """
@layer pages{
.settings{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}.settings h2{margin:8px 0 -4px;font-size:1.05rem}.more-sizes>summary{cursor:pointer}details.more-sizes[open]{display:grid;gap:16px}
.mac{display:grid;grid-template-columns:1fr auto;align-items:center;gap:16px;padding:26px 28px;border-radius:30px;background:linear-gradient(135deg,#0c2f29,#14695c);color:#fff}.mac strong{font-weight:600}.mac .meter{grid-column:1/-1;background:rgba(255,255,255,.22)}.mac .meter i{background:#fff}.mac .meter.high i{background:#ffb35c}
.run{display:flex;align-items:center;gap:12px;font-size:1.25rem;font-weight:700}.run::before{content:"";width:11px;height:11px;border-radius:50%;background:#6fe3b4;box-shadow:0 0 0 5px rgba(111,227,180,.22)}.run.off::before{background:#ffb35c;box-shadow:0 0 0 5px rgba(255,179,92,.22)}
.sign{width:40px;height:40px;padding:9px;flex:none;border-radius:13px;background:var(--accent-soft);fill:none;stroke:var(--accent);stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}.sign~.what{flex:1}
.sub-row{display:flex;align-items:center;justify-content:space-between;gap:18px;padding:0 0 14px 58px;color:var(--muted);font-size:.9rem}.sub-row form{margin:0;flex:none}.sub-row+.line-row{border-top:1px solid var(--line)}details.lines{padding:14px 22px}
.read{display:grid;grid-template-columns:repeat(auto-fit,minmax(104px,1fr));gap:10px;margin:0;padding:0;list-style:none}.read li{display:grid;align-content:start;margin:0;padding:16px;border-radius:22px;background:var(--surface);box-shadow:var(--lift)}.read strong{font-size:1.6rem;letter-spacing:-.03em}.read span{color:var(--muted);font-size:.9rem}.read small{color:#a85408}
.pairs{display:grid;grid-template-columns:1fr 1fr;column-gap:36px}.pairs .line-row:nth-child(2){border-top:0}
.lines{border-radius:26px;background:var(--surface);box-shadow:var(--lift);padding:6px 22px}
.line-row{display:flex;align-items:center;justify-content:space-between;gap:18px;min-height:64px;padding:10px 0;color:var(--ink);font-weight:500}.line-row+.line-row,.line-row+details{border-top:1px solid var(--line)}
a.line-row:hover{text-decoration:none}a.line-row:hover .go{transform:translateX(4px)}.go{width:20px;height:20px;fill:none;stroke:var(--muted);stroke-width:2;stroke-linecap:round;stroke-linejoin:round;transition:transform .2s;flex:none}
.what{display:grid;min-width:0}.what strong{font-weight:600}.what small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.line-row form{margin:0;flex:none}.controls{display:flex;gap:8px;flex:none}
.switch{position:relative;flex:none!important;width:56px;height:34px;min-height:0;padding:0;border-radius:99px;background:var(--field-line);transition:background .25s}.switch i{position:absolute;left:4px;top:4px;width:26px;height:26px;border-radius:50%;background:#fff;box-shadow:0 2px 6px rgba(0,0,0,.25);transition:transform .3s cubic-bezier(.2,1.3,.4,1)}
.switch[aria-checked=true]{background:var(--accent)}.switch[aria-checked=true] i,.switch[aria-busy][aria-checked=false] i{transform:translateX(22px)}.switch[aria-busy][aria-checked=true] i{transform:none}
.soft{min-height:38px;padding:6px 16px;border-radius:99px;background:var(--accent-soft);color:var(--ink);font-size:.9rem}
.controls button.soft[aria-pressed="true"]{background:var(--accent);color:var(--accent-ink)}
.line-row.wraps,.line-row.wraps .controls{flex-wrap:wrap}.line-row.wraps form{max-width:100%;margin:0}
@media (max-width:760px){.line-row.wraps>.controls,.line-row.wraps form,.line-row.wraps form .controls{width:100%;justify-content:flex-start}}
.tall{display:grid;grid-template-columns:minmax(0,1fr);gap:8px;align-content:center;justify-content:stretch;min-height:70px}.tall .what{display:flex;justify-content:space-between}.meter{display:block;height:8px;border-radius:99px;background:var(--surface-2);overflow:hidden}.meter i{display:block;height:100%;border-radius:99px;background:var(--accent)}.meter.high i{background:#c4680d}
.more-sizes{margin:0;padding:12px 0;font-size:.9rem}.themes{display:flex;gap:3px;padding:4px;border-radius:99px;background:var(--surface-2)}.themes button{min-height:34px;padding:4px 14px;border-radius:99px;background:none;color:var(--ink);font-size:.9rem}.themes button.on{background:var(--surface);box-shadow:var(--lift)}
.state{display:flex;align-items:center;gap:8px;font-weight:600}.state::before{content:"";width:9px;height:9px;border-radius:50%;background:var(--ok)}
.places-box{padding:12px 0;display:grid;gap:8px}.places-box details{order:9;margin:0;font-size:.9rem}.places-box form{margin:0;justify-content:space-between}.places-box button{min-height:38px;padding:6px 16px;border-radius:99px;background:var(--accent-soft);color:var(--ink);font-size:.9rem}
.toast{position:fixed;left:50%;bottom:34px;z-index:20;transform:translateX(-50%);padding:13px 22px;border-radius:99px;background:#10201c;color:#fff;font-weight:600;box-shadow:var(--lift-2);animation:toast 4s both}@keyframes toast{0%{opacity:0;translate:0 20px}8%,86%{opacity:1;translate:0 0}100%{opacity:0;visibility:hidden}}
@container (max-width:760px){.pairs{grid-template-columns:1fr}.pairs .line-row:nth-child(2){border-top:1px solid var(--line)}.line-row:has(.controls),.line-row:has(.themes){flex-wrap:wrap}.line-row .themes{margin-left:58px}.line-row .controls{flex:1 0 100%;padding-left:58px}.line-row:has(.controls) .what{flex:1 1 0}.lines{padding:6px 16px}.toast{bottom:110px;white-space:nowrap}}
}
"""
