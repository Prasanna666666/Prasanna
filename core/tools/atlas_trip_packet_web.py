"""Owner-reviewed trip snapshot; no implicit selection, file reads, communication or saved plaintext."""

from __future__ import annotations

import json
from datetime import datetime
from html import escape
from typing import Any

import atlas_travel_web as travel
import atlas_trip_workspace as plan
from atlas_emergency_web import Reply
from atlas_emergency_web import Workflow as EmergencyWorkflow
from atlas_shell import close_shell, open_shell
from atlas_style import CSS

from atlas_core.trip_packet import files, open_packet, seal

ROUTE = "/travel/packet"
REVIEW = ROUTE + "/review"
EXPORT = ROUTE + "/export"
DOWNLOAD = ROUTE + "/download"
CANCEL = ROUTE + "/cancel"
POSTS = frozenset({REVIEW, EXPORT, DOWNLOAD, CANCEL})
MAX_FORM = 10 * 1024 * 1024
FIELDS = {
    "itinerary": "Trip itinerary and dates",
    "booking": "Recorded booking reference",
    "packing": "Packing checklist",
    "references": "Ticket, address, map, dietary and emergency reference notes",
}


def _e(value: object) -> str:
    return escape(str(value), quote=True)


# Same transient review/download lifecycle as the emergency packet; a different, attachment-capable sealed format.
class Workflow(EmergencyWorkflow):
    """The trip packet flow: it prepares a trip for copying and keeps its review tokens."""

    def prepare_trip(self, snapshot: dict[str, Any], selected: list[dict[str, Any]]) -> str:
        """Store a trip snapshot for review and return a token for it."""
        import secrets

        from atlas_emergency_web import REVIEW_TTL, _Review

        packet, code = seal(snapshot, selected)
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._review = _Review(packet, code, token, self._clock() + REVIEW_TTL)
            self._download = None
        return token

    def current_trip(self, token: str) -> dict[str, Any] | None:
        """Return the trip stored under a token, or None when it is missing or expired."""
        import secrets

        with self._lock:
            self._expire()
            review = self._review
            if review is None or not secrets.compare_digest(review.token, token):
                return None
            return open_packet(review.packet, review.code)["snapshot"]


SCRIPT = r"""
(function(){const f=document.getElementById('packet-form'),files=document.getElementById('packet-files'),packed=document.getElementById('packet-selected'),note=document.getElementById('packet-status');
if(!f||!files||!packed)return;f.addEventListener('submit',async e=>{if(!files.files.length)return;e.preventDefault();const rows=Array.from(files.files);if(rows.length>4||rows.reduce((n,x)=>n+x.size,0)>2097152){note.textContent='Select up to four files totaling 2 MiB.';return;}try{const picked=await Promise.all(rows.map(async x=>{const bytes=new Uint8Array(await x.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.slice(i,i+8192));return {name:x.name,base64:btoa(binary)};}));packed.value=JSON.stringify(picked);files.value='';f.requestSubmit();}catch(e){note.textContent='A selected file could not be read.';}});})();
"""


def _page(body: str, *, status: int = 200) -> Reply:
    return Reply(
        (
            f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Trip packet</title><style>{CSS}</style></head><body>{open_shell('travel')}<h1>Private offline trip packet</h1>{body}{close_shell()}<script>{SCRIPT}</script></body></html>"
        ).encode(),
        status,
        headers={"Cache-Control": "no-store"},
    )


def _step(action: str, token: str, label: str) -> str:
    return f"<form method='post' action='{action}'><input type='hidden' name='token' value='{_e(token)}'><button>{_e(label)}</button></form>"


def page(link: Any, trip_id: str) -> Reply:
    """Render the trip packet page for a trip, or a not found page."""
    record = travel._trip(link.fetch, trip_id) if link is not None and travel.TRIP_ID.fullmatch(trip_id) else None
    if record is None:
        return _page("<p>Trip unavailable. Nothing copied.</p><a href='/pages/travel'>Back to trips</a>", status=404)
    selection = "".join(f"<label><input type='checkbox' name='{key}' value='yes'> {_e(label)}</label>" for key, label in FIELDS.items())
    return _page(
        f"<h2>{_e(record['title'])}</h2><p>Select only what you want to carry offline. Nothing is selected automatically.</p>"
        f"<form id='packet-form' method='post' action='{REVIEW}'><input type='hidden' name='trip' value='{_e(trip_id)}'><input type='hidden' name='version' value='{record['version']}'>"
        f"{selection}<label>Reference notes (optional; tick references to include)<textarea name='notes' maxlength='8000'></textarea></label>"
        "<label>Choose ticket or reference files (up to 4, total 2 MiB)<input type='file' multiple id='packet-files'></label><input type='hidden' id='packet-selected' name='files'>"
        "<p id='packet-status' role='status'></p><button>Review selected packet</button></form><a href='/pages/travel'>Cancel</a>"
    )


def _selected(record: dict[str, Any], form: dict[str, str], now: datetime) -> dict[str, Any]:
    if str(record.get("version")) != form.get("version"):
        raise ValueError("trip changed")
    fields = record["fields"]
    snapshot = {
        "trip_id": record["id"],
        "version": record["version"],
        "trip_title": record["title"],
        "created_at": now.isoformat(),
        "coverage": "Owner-selected offline snapshot only; no live update. Delete downloaded copies yourself when no longer needed.",
    }
    if form.get("itinerary") == "yes":
        snapshot["itinerary"] = {"starts": fields.get("starts"), "ends": fields.get("ends"), "stops": plan.entries(record)}
    if form.get("booking") == "yes":
        snapshot["booking_reference"] = fields.get("booking") or "Not recorded"
    if form.get("packing") == "yes":
        snapshot["packing"] = fields.get("packing_checklist") or "Not recorded"
    if form.get("references") == "yes":
        snapshot["references"] = form.get("notes", "").strip() or "No reference notes entered"
    return snapshot


def handle(path: str, form: dict[str, str], link: Any, flow: Workflow, now: datetime) -> Reply:  # noqa: PLR0911 - each explicit review step has its own receipt
    """Handle a trip packet form post for cancelling, preparing or copying a packet."""
    token = form.get("token", "")
    if path == CANCEL:
        flow.cancel(token)
        return _page(
            "<p>Pending packet removed from Atlas memory. Downloaded copies, if any, must be deleted separately.</p><a href='/pages/travel'>Back to trips</a>"
        )
    if path == DOWNLOAD:
        data = flow.download(token)
        if data is not None:
            return Reply(
                data, kind="application/octet-stream", headers={"Content-Disposition": "attachment; filename=trip.atlastrip", "Cache-Control": "no-store"}
            )
    if path == EXPORT:
        snapshot = flow.current_trip(token)
        if snapshot is not None and link is not None:
            current = travel._trip(link.fetch, snapshot["trip_id"])
            if current is None or current.get("version") != snapshot["version"]:
                flow.cancel(token)
                return _page("<p>Trip changed or became unavailable. Review a new snapshot; nothing exported.</p><a href='/pages/travel'>Back to trips</a>")
            exported = flow.export(token)
            if exported:
                code, download = exported
                return _page(
                    f"<p>Packet ready. Save this access code separately; it is shown once.</p><code>{_e(code)}</code>"
                    + _step(DOWNLOAD, download, "Download encrypted trip packet")
                    + _step(CANCEL, download, "Discard packet")
                    + "<p>Open offline with the Atlas trip packet reader. No live lookup occurs; remove downloaded copies yourself when no longer needed.</p>"
                )
    if path == REVIEW and link is not None:
        trip_id = form.get("trip", "")
        record = travel._trip(link.fetch, trip_id) if travel.TRIP_ID.fullmatch(trip_id) else None
        try:
            if record is None:
                raise ValueError("trip unavailable")
            snapshot = _selected(record, form, now)
            selected = json.loads(form.get("files") or "[]")
            checked = files(selected)
            if not checked and not any(form.get(key) == "yes" for key in FIELDS):
                raise ValueError("nothing selected")
            review = flow.prepare_trip(snapshot, selected)
            manifest = "".join(f"<li>{_e(row['name'])} · {row['bytes']} bytes · SHA256 {_e(row['sha256'])}</li>" for row in checked)
            return _page(
                f"<h2>Review exact snapshot</h2><pre>{_e(json.dumps(snapshot, indent=2, ensure_ascii=False))}</pre><h3>Selected files</h3><ul>{manifest}</ul>"
                + _step(EXPORT, review, "Confirm encrypted export")
                + _step(CANCEL, review, "Discard review")
            )
        except (ValueError, KeyError, TypeError):
            return _page("<p>Packet not prepared. Check selected files, size and current trip version.</p><a href='/pages/travel'>Back to trips</a>")
    return _page("<p>Packet unavailable or expired. Nothing sent.</p><a href='/pages/travel'>Back to trips</a>", status=409)
