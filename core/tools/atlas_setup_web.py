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
from pathlib import Path
from typing import Any

from atlas_host_recovery_web import panel as host_panel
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
        return True, "Internet for answers is on. The chat may look up a public fact once when it needs one."
    return True, "Internet for answers is off. The chat makes no outside request."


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
    return True, "Saved. The website and the chat now use these folders."


def _folder_card(site: Any) -> str:
    """Your folders: the current folder as text, and one button per folder that opens the Mac's picker. No path is typed."""
    photos = "the same folder as documents" if site.photos == site.docs else f"<strong>{_e(site.photos)}</strong>"
    return (
        f"<p>Documents: <strong>{_e(site.docs)}</strong></p>"
        "<form method='post' action='/setup/choose'><input type='hidden' name='kind' value='docs'>"
        "<button class='btn ghost' type='submit'>Choose documents folder</button></form>"
        f"<p>Photos: {photos}</p>"
        "<form method='post' action='/setup/choose'><input type='hidden' name='kind' value='photos'>"
        "<button class='btn ghost' type='submit'>Choose photos folder</button></form>"
    )


def _chat_internet_card(on: bool | None) -> str:
    """The owner's "Internet for answers" switch: plain words, one button that flips it, nothing typed."""
    if on is None:
        return "<p class='muted'>Internet for answers: not reported, because the Core is not connected.</p>"
    word, label, change = ("on", "Turn off", "off") if on else ("off", "Turn on", "on")
    checked = "true" if on else "false"
    return (
        f"<form method='post' action='/setup/save'><input type='hidden' name='chat_internet' value='{change}'>"
        f"<p>Internet for answers is <strong>{word}</strong>. "
        + ("The chat may look up a public fact once when it needs one." if on else "The chat makes no outside request.")
        + f"</p><button class='btn' type='submit' role='switch' aria-checked='{checked}'>{label}</button></form>"
    )


def _backup_card(backup: dict[str, Any] | None) -> str:
    """UC-L15: an integrity check is not a restore test, so the two are never shown as the same thing."""
    if backup is None or backup.get("recovery") not in ("none", "integrity_only", "restore_verified"):
        return "<p class='muted'>Backup status is unavailable: the Core is not connected or keeps no backups.</p>"
    made = _e(str(backup.get("latest_verified_at") or ""))
    if backup["recovery"] == "restore_verified":
        return f"<p>Latest backup ({made}): <strong>restore verified</strong> on {_e(str(backup.get('restore_verified_at') or ''))}.</p>"
    if backup["recovery"] == "integrity_only":
        return (
            f"<p>Latest backup ({made}): <strong>checked for damage only</strong>. It has not been proven restorable.</p>"
            "<p class='muted'>To prove it, run the restore drill with your recovery phrase: "
            "<code>python3 -m atlas_core.maintenance drill &lt;backup folder&gt; &lt;data folder&gt;</code></p>"
        )
    return "<p>There is <strong>no verified backup</strong> yet.</p>"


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
    "queued": "rebuild queued; it starts when there is enough free disk space and memory",
    "rebuilding": "rebuilding now; search results from it are incomplete",
    "finished": "rebuild finished",
}


def _items(row: dict[str, Any] | None) -> str:
    """The counts the index already holds for one source; nothing is read or scanned to show them."""
    if row is None or not isinstance(row.get("indexed"), int) or not isinstance(row.get("total"), int):
        return "Items indexed: not measured."
    partial = " (the listing is not complete)" if row.get("coverage_limited") or row.get("state") == "building" else ""
    return f"Items indexed: {row['indexed']} of {row['total']} listed{partial}."


def _rebuild_form(source: str, state: str, row: dict[str, Any] | None) -> str:
    """UC-044: the owner's explicit request to rebuild one source's derived cache; not offered while one is already asked for.
    PRD-Q05: nor before the owner has asked for that source to be indexed, because the Core would queue it and never start it.
    `row` is the source's index status; without one, that choice is unknown and no button is offered."""
    if row is None:
        return " Rebuild is not offered: the index status is unavailable."
    if row.get("indexing_off"):
        return (
            " Rebuild is not offered: a rebuild cannot start until this source is chosen for indexing. "
            "Press Index now on Home, or save a running watcher for it."
        )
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
            f"{_items(known)} Size of the originals: not measured.{_rebuild_form(source, state, known)}</li>"
        )
    rows += "".join(f"<li>{_e(source.capitalize())}: {_items(row)} Cache size and size of the originals: not measured.</li>" for source, row in counts.items())
    if not rows:
        return "<p class='muted'>Usage by source: not measured.</p>"
    return (
        "<p>Usage and rebuildable caches, by source (caches are also counted under Search indexes above):</p>"
        f"<ul>{rows}</ul><p class='muted'>Your source files and messages stay where they are. Atlas does not count their size here. "
        "A rebuild replaces only Atlas's search cache; results are incomplete until it finishes.</p>"
    )


def _storage_card(storage: dict[str, Any] | None, index: dict[str, Any] | None = None) -> str:
    """UC-L24, UC-L25: the Core's storage view as it is now. The one control asks for a search cache to be rebuilt."""
    if storage is None or storage.get("pressure") not in _PRESSURE:
        return "<p class='muted'>Storage status is unavailable: the Core is not connected or does not report it.</p>"
    held = "".join(f"<li>{_code(row.get('category'))}: {_size(row.get('bytes'))}</li>" for row in storage.get("categories", []))
    doing = ", ".join(_code(code) for code in storage.get("doing", []))
    return (
        f"<p><strong>{_PRESSURE[storage['pressure']]}.</strong> {_size(storage.get('free_bytes'))} free of {_size(storage.get('total_bytes'))}.</p>"
        + (f"<p>Atlas is: {doing}.</p>" if doing else "")
        + f"<p>What Atlas holds:</p><ul>{held}</ul>{_caches(storage, index)}"
        + "<p class='muted'>Atlas never deletes your originals, tasks, permissions or backups to make room.</p>"
    )


PLACE_SCRIPT = """<p id='place-source-state' role='status'>Checking your browser permission and the current reminder status…</p>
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
    stop('Browser permission is off. No position is being read. Turn reminders on again after allowing your browser.', true);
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
        stop('Reminders are off or Atlas is unavailable. No position is being read.', true);
        return;
      }
      if (token !== generation || halted || document.hidden) return;
      const c = p.coords;
      const reply = await fetch('/places/fix', {method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: new URLSearchParams({lat: c.latitude, lon: c.longitude, accuracy_m: c.accuracy})});
      if (!reply.ok) stop('Atlas did not accept the position. No position is being read.', true);
      else if (token === generation) state.textContent = 'Browser permission granted. Watching only while this Settings page is visible.';
    } catch (_) { stop('Atlas is unavailable. No position is being read.', true); }
    finally { sending = false; }
  }
  async function check() {
    if (halted || document.hidden || checking) return;
    checking = true;
    const token = generation;
    try {
      if (!await current()) {
        stop('Reminders are off or Atlas is unavailable. No position is being read.', true);
        return;
      }
      if (token !== generation || halted || document.hidden || watch !== null) return;
      if (!source) {
        stop('This browser does not support location. No position is being read.', true);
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
          else stop('Browser location is unavailable. Reopen Settings to retry. No position is being read.', true);
        }, {enableHighAccuracy: false});
      } catch (_) { stop('Browser location is unavailable. No position is being read.', true); }
    } finally { checking = false; }
  }
  if (channel) channel.onmessage = event => {
    if (event.data === 'off') stop('Reminders changed in another tab. Refresh Settings to check.', true);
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
    if (document.hidden) stop('Location paused while Settings is hidden.');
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
    """UC-037: the disclosure, then add, enable, disable and turn off. The browser is asked for a position only while a reminder is on."""
    if places is None:
        return "<p class='muted'>Place reminders are unavailable: the Core is not connected. No location is being read.</p>"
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
        rows += f"<form method='post' action='/places'><p>{_e(t['id'])}: {_e(t['on'])}, {_e(t['radius_m'])} m, {state}</p>{control}</form>"
    notes = "".join(f"<p>{_e(DISCLOSURE[key])}</p>" for key in ("permission", "battery", "kept"))
    return (
        f"{notes}{rows}"
        "<form method='post' action='/places'><input type='hidden' name='action' value='turn_off'><button type='submit'>Turn all off</button></form>"
        f"{PLACE_SCRIPT if places.get('wants_location') else '<p role=status>Reminders are off. No location is being read.</p>'}"
    )


def _plain(panel: str) -> str:
    """The host panel is a card elsewhere; in Settings it is a plain section (no boxes)."""
    return panel.replace("<section class='card'", "<section")


# A button with data-click-target="<id>" presses that element (the theme switch). A script block, not an onclick attribute: the server gives
# every inline script the response's nonce, and script-src allows only nonce'd scripts, so event-handler attributes would be refused.
SETTINGS_SCRIPT = (
    "<script>document.querySelectorAll('[data-click-target]').forEach(function(b){"
    "b.addEventListener('click',function(){var t=document.getElementById(b.getAttribute('data-click-target'));if(t)t.click();});});</script>"
)


def settings_page(
    site: Any,
    notice: str = "",
    internet: bool | None = None,
    backup: dict[str, Any] | None = None,
    storage: dict[str, Any] | None = None,
    index: dict[str, Any] | None = None,
    places: dict[str, Any] | None = None,
    chat_internet: bool | None = None,
) -> bytes:
    """Settings: your folders, the Internet switch and the privacy and sources page, in the same frame as every other page."""
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    if internet is None:
        internet_card = "<p class='muted'>Public lookups are unavailable: the Core is not connected.</p>"
    elif internet:
        internet_card = (
            "<p>Public lookups are <strong>on</strong>.</p>"
            "<form method='post' action='/internet/disconnect'><button class='btn' type='submit'>Turn off</button></form>"
        )
    else:
        internet_card = (
            "<p>Public lookups are <strong>off</strong>. Atlas never looks things up on the internet unless you turn this on.</p>"
            "<form method='post' action='/internet/connect'><button class='btn' type='submit'>Turn on</button></form>"
        )
    if chat_internet is None:  # read the Core's value here: the same owner switch the apps and the chat use
        link = getattr(site, "core_link", None)
        state = link.fetch(RESEARCH_PATH) if link is not None else None
        chat_internet = state.get("chat_internet") if isinstance(state, dict) and isinstance(state.get("chat_internet"), bool) else None
    # Six plain sections, in the order the apps use: Assistant, Your data, Insights, Appearance, Notifications, More. No boxes; each has one label.
    assistant = f"<section><h2>Assistant</h2>{internet_card}{_chat_internet_card(chat_internet)}<p><a class='btn ghost' href='/memory'>Memory</a></p></section>"
    data = (
        "<section><h2>Your data</h2>"
        "<p>Your files stay on this computer. Provider searches, such as Gmail, are sent to that provider.</p>"
        f"{_folder_card(site)}"
        "<p><a class='btn ghost' href='/connections'>Connections</a> <a class='btn ghost' href='/consent'>Privacy and sources</a></p>"
        "</section>"
    )
    insights = f"<section><h2>Insights</h2><h3>Storage</h3>{_storage_card(storage, index)}</section>"
    appearance = "<section><h2>Appearance</h2><p><button class='btn ghost' type='button' data-click-target='theme'>Light or dark</button></p></section>"
    notifications = f"<section><h2>Notifications</h2>{_places_card(places)}</section>"
    more = (
        f"<section><h2>More</h2>{_plain(host_panel(getattr(site, 'core_link', None)))}"
        f"{_backup_card(backup)}"
        "<p><a class='btn ghost' href='/recovery'>Backup and recovery</a> <a class='btn ghost' href='/emergency'>Emergency packet</a> "
        "<a class='btn ghost' href='/host'>Private host</a> <a class='btn ghost' href='/memory'>Memory</a></p></section>"
    )
    body = (
        "<div class='content-head'><h1>Settings</h1></div>"
        f"{alert}{assistant}{data}{insights}{appearance}{notifications}{more}"
    )
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas settings</title><style>" + _CSS + "</style></head><body>" + open_shell("settings") + body + close_shell()
        + SETTINGS_SCRIPT + "</body></html>"
    )
    return page.encode()
