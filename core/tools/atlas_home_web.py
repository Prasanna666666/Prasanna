"""The home page of the local website: the chat only. The question box, the answer above it, and the Internet and Index buttons
(the Internet one only when the Core is connected). Everything shown is escaped.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlencode

import atlas_attach_web as attach_web
import atlas_energy_web
import atlas_speech_playback_web as playback_web
import atlas_voice_web as voice_web
from atlas_chat_web import compare_controls, filter_controls
from atlas_core_link import draft_digest
from atlas_mail_gmail_web import home_controls as mail_controls
from atlas_shell import MARK, _icon, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page
from atlas_style import field_error, field_error_attributes

from atlas_core.connectors import catalogue
from atlas_core.documents import source_id_for
from atlas_core.errors import CoreError
from atlas_core.purchase_compare import Option, compare, windows


def _e(value: object) -> str:
    return escape(str(value), quote=True)


HOME_CSS = """
.content[data-eyebrow]:has(.home)::before,.content[data-eyebrow]:has(.home)::after{display:none}
.content:has(.home){max-width:none;padding-top:0;padding-bottom:16px;display:flex;flex-direction:column}
.home{flex:1;display:flex;flex-direction:column;gap:14px;width:100%;max-width:760px;margin:0 auto}
.home p{max-width:none}
/* An empty Home: contour lines spread from the question box, faded behind the words. Decoration only. */
.content:has(.home.fresh){background:linear-gradient(var(--bg) 48px,transparent 110px),radial-gradient(ellipse 500px 260px at 50% 46%,var(--bg) 84%,transparent),radial-gradient(ellipse 62% 66% at 50% 45%,transparent 45%,var(--bg)),
  repeating-radial-gradient(ellipse 600px 330px at 50% 45%,transparent 0 27px,color-mix(in srgb,var(--accent) 42%,transparent) 28px,transparent 29.5px)}
.content:has(.home:not(.fresh)){background:none}
.home.fresh .page-head{background:transparent}
.home.fresh .hello,.home.fresh .composer,.home.fresh .starters{animation:home-in .5s cubic-bezier(.2,.8,.2,1) both}
.home.fresh .composer{animation-delay:.06s}
.home.fresh .starters{animation-delay:.12s}
@keyframes home-in{from{opacity:0;transform:translateY(10px)}}
.home .sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.home .page-head{position:sticky;top:0;z-index:3;margin:0;padding:12px 0;gap:4px;background:var(--bg)}
.home .page-head h1{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.home .page-head nav{display:flex;flex-wrap:wrap;gap:2px;margin-left:-10px;flex:1}
.home .page-head nav a{padding:5px 10px;border-radius:999px;font-size:.86rem;color:var(--muted)}
.home .page-head nav a:hover{background:var(--surface-2);color:var(--ink);text-decoration:none}
.home .page-head nav a.new{color:var(--accent)}
.home .page-head form{margin:0}
.home .page-head button,.home .page-head .lede{font-size:.8rem;font-weight:600;min-height:32px;padding:4px 12px;margin:0;background:transparent;color:var(--muted);border:1px solid var(--line);border-radius:999px}
.home .page-head button:hover{border-color:var(--muted);color:var(--ink)}
.home .notice{margin:0;padding:10px 16px;border-radius:var(--radius-s);background:var(--accent-soft);color:var(--ink);font-size:.92rem}
.home .chat-log{flex:1;display:flex;flex-direction:column;gap:18px;padding:12px 0 20px}
.home.fresh .chat-log{flex:0;margin-top:auto;padding:0 0 8px}
.home.fresh .composer{position:static;background:none}
.home.fresh>:last-child{margin-bottom:auto;padding-bottom:9vh}
.home .hello{display:flex;align-items:center;gap:14px}
.home .hello .mark{width:52px;height:52px;border-radius:16px;background:var(--accent-soft);color:var(--accent)}
.home .hello .mark svg{width:34px;height:34px}
.home .hello p{margin:0;color:var(--muted);line-height:1.45}
.home .hello p.ask{font-family:var(--serif);font-size:clamp(1.9rem,5vw,2.7rem);font-weight:700;letter-spacing:-.04em;line-height:1.15;color:var(--ink)}
.home .bubble.you{align-self:flex-end;max-width:80%;margin:0;padding:10px 16px;border-radius:18px 18px 4px 18px;background:var(--accent-soft);color:var(--ink);white-space:pre-wrap}
.home .answer{margin:0}
.home .reply{font-size:1.05rem;line-height:1.7;white-space:pre-wrap;margin:0}
.home .answer>details{display:inline-block;vertical-align:top;margin:8px 8px 0 0}
.home .answer>details[open]{display:block}
.home .chat-log summary{font-size:.82rem;color:var(--muted);font-weight:600;cursor:pointer}
.home .answer>details>summary{display:inline-block;padding:4px 12px;border:1px solid var(--line);border-radius:999px;background:var(--surface)}
.home .answer>details>summary:hover{color:var(--ink);border-color:var(--muted)}
.home .composer{position:sticky;bottom:0;z-index:2;padding-bottom:4px;background:var(--bg)}
.home .ask-card{border:1px solid var(--line);border-radius:22px;background:var(--surface);box-shadow:0 6px 28px rgba(23,35,34,.08);padding:8px 10px 10px}
.home .ask-card:focus-within{border-color:var(--muted)}
.home .ask-card:has(.bar input:focus-visible){border-color:var(--focus);box-shadow:0 0 0 2px var(--focus)}
.home .bar{margin:0}
.home .bar input{flex:1 1 100%;min-width:0;min-height:56px;padding:12px 10px;border:0;background:transparent;font-size:1.12rem}
.home .bar input::placeholder{color:var(--muted);opacity:1}
.home .bar input:focus-visible{outline:none}
.home .chat-log form>label{flex:1 1 260px}
.home .ask-row{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px}
.home .device-row,.home .device-row form,.home .send-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0}
.home .device-row button,.home .pick{display:inline-flex;align-items:center;gap:6px;min-height:36px;padding:4px 12px;border:1px solid var(--line);border-radius:999px;background:transparent;color:var(--ink);font-size:.84rem;font-weight:600;cursor:pointer}
.home .device-row svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.home .pick{position:relative}
.home .pick:hover{border-color:var(--muted)}
.home .pick:has(input:focus-visible){outline:3px solid var(--focus);outline-offset:3px}
.home .pick .picked{max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.home .device-row{order:-1}
.home .device-row button[hidden]{display:none}
.home .ask-card{display:flex;flex-direction:column}
.home .ask-card.drop{border-color:var(--accent);outline:2px dashed var(--accent);outline-offset:3px}
.home .ask-card>[role=alert]{order:-1;margin:4px 8px}
.home .attached{order:-1;display:flex;flex-wrap:wrap;align-items:flex-start;gap:12px;margin:2px 2px 6px;padding:10px;border-radius:16px;background:var(--surface-2)}
.home .attached .thumb{flex:0 0 auto;display:grid;place-items:center;width:72px;height:72px;border-radius:11px;overflow:hidden;background:var(--accent-soft);color:var(--accent);font-size:.8rem}
.home .attached .thumb img{width:100%;height:100%;object-fit:cover}
.home .attached .about{flex:1 1 220px;min-width:0;display:flex;flex-direction:column;gap:2px;overflow-wrap:anywhere}
.home .attached p{margin:2px 0;font-size:.88rem}
.home .attached .excerpt{color:var(--muted)}
.home .attached summary{font-size:.84rem;font-weight:600;cursor:pointer;color:var(--accent);padding:4px 0}
.home .attached pre{max-height:32vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0}
.home .attached textarea{font-size:.95rem;min-height:6rem}
.home .attached .acts{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:.84rem}
.home .attached .acts button{flex:0 0 auto;min-height:36px;padding:4px 12px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-size:.84rem;font-weight:600}
.home .device-row button[disabled]{color:var(--muted);border-style:dashed;cursor:not-allowed;filter:none;transform:none}
.home .device-row small{max-width:118px;font-size:.74rem;line-height:1.25}
.home .send-row{margin-left:auto}
.home .send-row button{flex:0 0 auto;min-height:40px;border-radius:999px;padding:6px 16px}
.home .send-row button[name=agent]{order:1;background:transparent;color:var(--ink);border:1px solid var(--line);font-size:.84rem;font-weight:600}
.home .send-row button[name=agent]:hover{border-color:var(--muted)}
.home .send-row .send{order:2;width:40px;padding:0;font-size:1.2rem}
.home .ask-foot{display:flex;flex-wrap:wrap;align-items:flex-start;justify-content:space-between;gap:2px 16px;padding:6px 10px 0;font-size:.84rem;color:var(--muted)}
.home .tools{margin:0}
.home .tools>summary{padding:4px 0;color:var(--muted)}
.home .tools>summary:hover{color:var(--ink)}
.home .tools[open]{flex:1 1 100%}
.home .tools-body{max-height:50vh;overflow-y:auto;margin:6px 0 8px;padding:2px 18px 12px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);font-size:.9rem;color:var(--ink)}
.home.fresh .tools-body{max-height:none}
.home .tools-body h2{margin:16px 0 4px;font-family:var(--sans);font-size:.78rem;font-weight:700;letter-spacing:0;color:var(--muted)}
.home .tools-body details{margin:0;border-top:1px solid var(--line)}
.home .tools-body h2+details{border-top:0}
.home .tools-body summary{padding:9px 0;color:var(--ink)}
.home .tools-body button{min-height:38px;padding:6px 14px;background:transparent;color:var(--ink);border:1px solid var(--line);font-size:.86rem;flex:0 0 auto}
.home .tools-body button:hover{border-color:var(--accent)}
.home .tools-body .pill-row{margin:6px 0 4px}
.home .tools-body .pill-row a{padding:5px 12px;font-size:.84rem}
.home .composer-note{display:flex;flex-wrap:wrap;gap:2px 16px;padding:4px 0}
.home .composer-note p{margin:0}
.home .composer-note label{display:flex;align-items:center;gap:6px}
.home .composer-note input{min-height:0;margin:0}
.home .starters{display:flex;flex-wrap:wrap;align-items:center;align-content:flex-start;gap:8px;padding:4px 10px 0;font-size:.88rem;color:var(--muted)}
.home .starters a{background:var(--bg);padding:6px 14px;border:1px solid var(--line);border-radius:999px;color:var(--ink);font-weight:550}
.home .starters a:hover{border-color:var(--accent);background:var(--surface);text-decoration:none}
@media (max-width:820px){
.content:has(.home){padding:0 14px 92px;min-height:100dvh}
.home .composer{bottom:84px}
.home .page-head form{flex:0 0 auto}
.home .page-head nav a{padding:5px 8px}
.home .page-head nav a[href='/today']{display:none}
.home .device-row small{max-width:none}
.home .device-row button,.home .pick{flex:0 0 auto}
.home.fresh>:last-child{padding-bottom:2vh}
}
"""


PROJECTS_PATH = "/v1/work/projects"
_DEPENDENCY = {
    "none": "No dependencies.",
    "pending": "Waiting on unfinished work.",
    "reported_done": "Dependencies reported done.",
    "not_reported": "Partial: a dependency was not reported, so this is not shown as ready.",
    "conflict": "Not ready: the dependencies form a cycle.",
}


def projects_panel(report: dict[str, Any] | None) -> str:
    """WRK-01: the Core's project snapshot as sentences: stage, date, blocker and dependencies, with anything partial said so.
    Empty when no work service is connected or the Core did not answer."""
    state = report.get("state") if isinstance(report, dict) else None
    if state == "unavailable":
        return "<h2>Work projects</h2><p role='status'>The connected work service could not be read, so no project status is shown.</p>"
    if report is None or state != "available":
        return ""
    rows = [row for row in report.get("projects") or [] if isinstance(row, dict)]
    seen = {str(row.get("id")): row for row in rows}

    def depends(identity: str) -> str:
        other = seen.get(identity)
        return f"{other.get('title')} ({other.get('stage')})" if other else f"{identity} (not reported)"

    items = []
    for row in rows:
        blocker = str(row.get("blocker") or "") or ("not reported" if row.get("stage") == "blocked" else "none reported")
        links = ", ".join(depends(str(d)) for d in row.get("depends_on") or [])
        items.append(
            f"<li><strong>{_e(row.get('title'))}</strong><br>Stage: {_e(row.get('stage'))}. Date: {_e(row.get('due') or 'not reported')}. "
            f"Blocker: {_e(blocker)}.<br>Depends on: {_e(links or 'nothing')}. {_e(_DEPENDENCY.get(str(row.get('dependency_state')), 'Not reported.'))}"
            + (f"<br>Deliverable: {_e(row['deliverable'])}" if row.get("deliverable") else "")
            + "</li>"
        )
    partial = "<p role='status'><strong>Partial list:</strong> the work service has more projects than are shown here.</p>" if report.get("more") else ""
    listed = f"<ul>{''.join(items)}</ul>" if items else "<p>No project was reported.</p>"
    return f"<h2>Work projects</h2><p><small>Read just now from your connected work service; nothing is changed there.</small></p>{partial}{listed}"


LOOKUP_LIMIT = 256  # the Core's limit for a public query
LOOKUP_EXCERPT = 1500


def lookup_controls(task_id: str) -> str:
    """UC-L07: the owner types the public words; nothing from their question or files is filled in."""
    return (
        "<details><summary>Look something up on the public internet</summary><form method='post' action='/lookup'>"
        f"{_hidden(task=task_id)}<label>Public words to send <input name='lookup' maxlength='{LOOKUP_LIMIT}' required></label> "
        "<button type='submit'>Look up</button>"
        "<p><small>Only these words are sent to your search service. It reads a public page and changes nothing.</small></p></form></details>"
    )


def lookup_block(link: Any, query: str) -> str:
    """The result of one explicit public lookup, or why it is unavailable. The local answer is separate and is never changed by it."""
    query = query.strip()
    if not query or len(query) > LOOKUP_LIMIT:
        return f"<p role='alert'>Nothing was looked up: type 1 to {LOOKUP_LIMIT} characters.</p>"
    look = getattr(link, "public_lookup", None)
    if look is None:
        return "<p role='alert'>Public lookup: unavailable. The Core is not connected. Nothing was sent.</p>"
    reply = look(query)
    page = reply.get("result")
    if not isinstance(page, dict):
        return (
            f"<section role='status'><h2>Public lookup: unavailable</h2><p>{_e(reply.get('message') or 'The lookup did not run.')}</p>"
            "<p><small>No public result is shown. Answers from your own files are separate and unchanged.</small></p></section>"
        )
    text = str(page.get("text", ""))
    cut = " The page is longer than shown." if page.get("truncated") or len(text) > LOOKUP_EXCERPT else ""
    published = page.get("published_at")
    dated = f"Page reports published {_e(published)}." if published else "Page reports no publication date."  # dated source, or said plainly as unknown
    return (
        f"<section role='status'><h2>Public lookup result</h2><p style='white-space: pre-wrap'>{_e(text[:LOOKUP_EXCERPT])}</p>"
        f"<p><small>From {_e(page.get('domain'))}, read {_e(page.get('retrieved_at'))}. {dated} "
        f"Public web text: not verified and not part of your answer.{cut}</small></p></section>"
    )


RESEARCH_CONTROL = (  # PRD-Q05: offered only while the Internet switch is on, unticked on every page
    "<p><label><input form='home-ask' type='checkbox' name='also_web' value='1'> Also search the public web, and give one cited answer</label><br>"
    "<small>For this question only. Your local model picks the public words from your question; only those words are sent to your search service.</small></p>"
)


START_NOTE = (  # PRD-Q05: what runs when, said where the owner asks
    "<p><small>Opening this page starts no scan. Search only reads your documents folder when you press it. "
    "Ask uses the Core's index of the sources you allowed (mail too, if allowed). "
    "While no file or mail is indexed, Ask with the Core also reads your documents folder for that question, within stated limits. "
    "No file or mail is indexed until you ask for indexing or save a running watcher.</small></p>"
)


def _conversation_controls(follow: str, temporary: bool, ticked: bool = False) -> str:
    """PRD-P04, part of the one Ask form: the next question follows the shown one, and a temporary chat is an explicit choice with an explicit end."""
    hidden = f"<input type='hidden' form='home-ask' name='follow' value='{_e(follow)}'>" if follow else ""
    if temporary:
        return (
            f"{hidden}<input type='hidden' form='home-ask' name='temporary' value='1'><input type='hidden' form='home-ask' name='follow_temporary' value='1'>"
            "<p role='status'>Temporary chat: no saved facts are read or saved. Your sources are read only as you have allowed. The questions and answers are "
            "still kept in Past questions until you delete them. The temporary chat ends when you end it or start a new chat. "
            "<a href='/home?notice=Temporary+chat+ended.+Saved+facts+are+used+again.'>End temporary chat</a></p>"
        )
    new = "<p class='sr'>Your next question follows this one.</p>" if follow else ""
    return f"{hidden}{new}<p><label><input type='checkbox' form='home-ask' name='temporary' value='1'{' checked' if ticked else ''}> Temporary chat (reads and saves no saved facts)</label></p>"


DEVICE_REASON = "needs permission on this computer"  # the Core has no permission report yet, so camera and microphone stay disabled
CLIP = "M20 11.5 12 19.5a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7L9.8 17a1.6 1.6 0 0 1-2.3-2.3l7.5-7.5"
CAMERA = "M4 8h3.5L9 5.5h6L16.5 8H20v11H4zM12 10a3.2 3.2 0 1 0 0 6.4 3.2 3.2 0 0 0 0-6.4z"
MIC = "M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"
# A chosen, dropped or pasted file goes onto the question at once, with the words already typed. Without the script the Attach button does it.
ATTACH_SCRIPT = """
(function(){
  var pick=document.getElementById('attach-file'),go=document.getElementById('attach-go'),form=document.getElementById('home-ask');
  var card=document.querySelector('.ask-card'),name=document.querySelector('.picked');
  if(!pick||!go||!form||!form.requestSubmit)return;
  go.hidden=true;
  function send(){if(!pick.files.length)return;name.textContent='Attaching '+pick.files[0].name;form.requestSubmit(go);}
  function has(e){return e.dataTransfer&&Array.prototype.indexOf.call(e.dataTransfer.types,'Files')>=0;}
  pick.addEventListener('change',send);
  window.addEventListener('pageshow',function(){pick.value='';name.textContent='Attach';});
  document.addEventListener('dragover',function(e){if(has(e)){e.preventDefault();card.classList.add('drop');}});
  document.addEventListener('dragleave',function(e){if(!e.relatedTarget)card.classList.remove('drop');});
  document.addEventListener('drop',function(e){if(!has(e))return;e.preventDefault();card.classList.remove('drop');
    if(e.dataTransfer.files.length){pick.files=e.dataTransfer.files;send();}});
  document.addEventListener('paste',function(e){var f=e.clipboardData&&e.clipboardData.files;if(f&&f.length){e.preventDefault();pick.files=f;send();}});
})();
"""


def attach_control() -> str:
    """The attach control, part of the one question form. The file is read into memory for this question only; saving it is a separate button."""
    return (
        f"<label class='pick'>{_icon(CLIP)}<span class='picked'>Attach</span><input class='sr' type='file' id='attach-file' name='attach' form='home-ask' "
        f"accept='{attach_web.ACCEPT}' aria-label='Attach a file, screenshot or photo'></label>"
        "<button type='submit' id='attach-go' form='home-ask' formaction='/attach' formenctype='multipart/form-data'>Attach file</button>"
    )


def device_controls(speech: Any = None) -> str:
    """Camera and microphone as explicit buttons. Both are disabled with the reason until the Core reports the permission; nothing
    is captured by a page load or a click, and no capture is started from here. The reason is each button's own description; it is
    drawn once, after the pair, because it is the same for both."""
    if speech is not None and speech.available:
        return (
            f"<button type='button' disabled aria-describedby='camera-why'>{_icon(CAMERA)}Camera</button> "
            f"<small id='camera-why'>{DEVICE_REASON}</small>"
            f"<details class='voice-tools'><summary>{_icon(MIC)}Microphone</summary>{voice_web.voice_panel(speech)}{playback_web.playback_controls(False, '', '')}</details>"
        )
    controls = (("camera", "Camera", CAMERA, " class='sr'"), ("mic", "Microphone", MIC, ""))
    return "".join(
        f"<button type='button' disabled aria-describedby='{key}-why'>{_icon(icon)}{label}</button> <small id='{key}-why'{seen}>{DEVICE_REASON}</small>"
        for key, label, icon, seen in controls
    )


STARTERS = ("What did the boiler repair cost?", "When does my lease end?", "What is the total on my last invoice?")


def _starters() -> str:
    """Example questions on an empty Home. Each only fills the editable question box; nothing is asked or read until Ask is pressed."""
    links = "".join(f"<a href='/home?draft={quote_plus(words)}'>{_e(words)}</a>" for words in STARTERS)
    return f"<div class='starters' role='group' aria-label='Example questions'><span>For example</span>{links}</div>"


def _group(title: str, body: str) -> str:
    return f"<h2>{title}</h2>{body}" if body else ""


def model_picker(state: dict[str, Any] | None, follow: str = "") -> str:
    """PRD-4-06: the model for the next question: Auto, or one eligible local model the Core reports. Only what the Core lists is offered; with no Core, nothing is offered.
    `follow` is the conversation the next question continues; it is sent back with the choice so the same conversation stays open."""
    if not isinstance(state, dict) or not isinstance(state.get("eligible"), list):
        return "<p class='lede'>Model: the Core is not connected.</p>"
    current = state.get("choice") if isinstance(state.get("choice"), str) else "auto"
    options = [("auto", "Auto: Atlas chooses")]
    for item in state["eligible"]:
        if isinstance(item, dict) and isinstance(item.get("model_id"), str) and isinstance(item.get("role"), str):
            options.append((item["model_id"], f"{item['model_id']} (role: {item['role']})"))
    rows = "".join(f"<option value='{_e(value)}'{' selected' if value == current else ''}>{_e(label)}</option>" for value, label in options)
    kept = f"<input type='hidden' name='task' value='{_e(follow)}'>" if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", follow or "") else ""
    return (
        "<form method='post' action='/model-choice' class='model-picker'>"
        f"{kept}<label>Model for the next question <select name='choice'>{rows}</select></label> <button type='submit'>Use this model</button></form>"
    )


DRAFT_SCRIPT = """
(function(){
  var q=document.querySelector("#home-ask input[name='q']"),temporary=document.querySelector('[name=temporary]');
  if(!q||!window.fetch)return;
  var timer=null,last=q.value;
  function keep(){
    if(q.value===last||(temporary&&(temporary.checked||temporary.type==='hidden')))return;
    last=q.value;
    fetch('/home/draft',{method:'POST',body:new URLSearchParams({draft:q.value}),keepalive:true}).catch(function(){});
  }
  q.addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(keep,300);});
  window.addEventListener('pagehide',keep);
  q.form.addEventListener('submit',function(){clearTimeout(timer);last=q.value;sessionStorage.removeItem('atlas-home-scroll');});
  var at=Number(sessionStorage.getItem('atlas-home-scroll'));
  if(at)window.scrollTo(0,at);
  window.addEventListener('pagehide',function(){sessionStorage.setItem('atlas-home-scroll',String(window.scrollY));});
})();
"""

MODEL_SCRIPT = """
(function(){
  var picker=document.querySelector('.model-picker'),ask=document.getElementById('home-ask');
  if(!picker||!ask)return;
  picker.addEventListener('submit',function(){
    function add(name,value){var h=document.createElement('input');h.type='hidden';h.name=name;h.value=value;picker.appendChild(h);}
    Array.prototype.forEach.call(document.querySelectorAll('[form="home-ask"]'),function(el){
      if(!el.name||el.name==='choice'||el.name==='q')return;
      if(el.tagName==='TEXTAREA'||el.type==='hidden'||((el.type==='checkbox'||el.type==='radio')&&el.checked))add(el.name,el.value);
    });
    var q=ask.querySelector("input[name='q']");
    if(q)add('draft',q.value);
  });
})();
"""


def model_return(form: dict[str, str], message: str) -> str:
    """PRD-4-06: where a model choice sends the owner back. The same conversation (the question it follows), the file on the question, the typed
    question as the owner last left it (the composer's draft, even empty) and the Temporary tick are kept; a malformed conversation id is dropped."""
    where: dict[str, str] = {key: str(form[key]) for key in ("attached", "file") if form.get(key)}
    if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", str(form.get("task", ""))):
        where["task"] = str(form["task"])
    if "draft" in form:  # the question box as the owner left it, even empty: an older draft held with the file must not come back
        where["draft"] = str(form["draft"] or "")[:2000]
    if form.get("temporary"):
        where["temporary"] = "1"
    where["notice"] = message[:200]
    return "/home?" + urlencode(where)


def home_page(  # noqa: PLR0913 - one page, its optional parts and the two conversation marks
    site: Any,
    notice: str = "",
    core_html: str | None = None,
    internet: bool | None = None,
    panel: str = "",
    draft: str = "",
    filters: dict[str, str] | None = None,
    *,
    follow: str = "",
    temporary: bool = False,
    attached: str = "",
    tick_temporary: bool = False,
    model_choice: dict[str, Any] | None = None,
    ask_error: str = "",
) -> bytes:
    """The home page is the chat: the conversation above, the question box at the bottom, and the Internet switch. `internet` is the
    public-research state from the Core (None when the Core is not connected). `draft` is accepted speech (UC-013), put in the editable question box.
    `attached` is the file on this question (atlas_attach_web), shown inside the same composer. `ask_error` is the message for an empty question:
    it is tied to the question field by id (WCAG 3.3.1)."""
    alert = f"<p class='notice' role='status'>{_e(notice)}</p>" if notice else ""
    ask_note = field_error("ask-error", ask_error) if ask_error else ""
    ask_attrs = field_error_attributes("ask-error") if ask_error else ""
    index_button = (
        "<form method='post' action='/index/run'><button type='submit'>Index now</button></form>"
        "<p><small>Atlas indexes no file or mail until you press Index now; after that it keeps the allowed sources up to date. "
        "Without it, ask about one file below, or use Search only.</small></p>"
        if getattr(site, "core_link", None) is not None
        else ""
    )  # one indexing action for the whole app: only when the Core is connected
    picker = model_picker(model_choice, follow)
    if internet is None:
        switch = "<p class='lede'>Internet: the Core is not connected.</p>"
    elif internet:
        switch = "<form method='post' action='/internet/disconnect'><button type='submit'>Internet: on (disconnect)</button></form>"
    else:
        switch = "<form method='post' action='/internet/connect'><button type='submit'>Internet: off (connect)</button></form>"
    connected = getattr(site, "core_link", None) is not None
    search = exact = ""  # SRC-07 / SRC-08: the filters and the document comparison, only when the Core is connected
    if connected:
        files = getattr(site, "files", None)
        names = files() if files is not None and site.docs is not None else []
        search = filter_controls(filters or {}) + attach_web.picker(names) + compare_controls(names)
        exact = compute_controls()
    elif getattr(site, "docs", None) is not None:  # SRC-02 / DOC-03: the direct search of the folder needs no Core
        search = "<p><button type='submit' form='home-ask' name='search_only' value='1'>Search only (no answer)</button></p>"
    hello = (
        f"<div class='hello'>{MARK}<div><p class='ask'>How can I help?</p><p>Ask in your own words. Atlas reads only the sources you allowed.</p></div></div>"
    )
    links = (
        "<p class='pill-row'><a href='/goals'>Goals</a><a href='/goal'>Plan a goal</a><a href='/calendar'>Calendar</a><a href='/purchases'>Purchases</a>"
        "<a href='/letters'>Read a letter</a><a href='/changes'>What changed?</a>"
        "<a href='/capabilities'>Help: what can Atlas do?</a><a href='/connections'>Connected apps and devices</a></p>"
    )
    tools = (
        _group("Search and documents", search + mail_controls(getattr(site, "mail_connect", None)) + (RESEARCH_CONTROL if internet else ""))
        + _group("Calculate", exact)
        + _group("What Atlas reads", index_button + panel + START_NOTE)
        + _group("Open", links)
    )
    new = "<a class='new' href='/home?new=1'>New chat</a>" if follow and not temporary else ""
    # Ask is the first submit button of the question form in page order, so the Enter key asks; the tools' own submit buttons come after it.
    agent = "<button type='submit' form='home-ask' name='agent' value='1'>Work through it</button>" if connected and not attached else ""
    page = (
        f"<div class='home{'' if core_html or attached else ' fresh'}'><header class='page-head'><h1>Atlas</h1>"
        f"<nav aria-label='Conversations and today'>{new}<a href='/history'>Past questions</a><a href='/today'>Today</a></nav>{switch}{picker}</header>"
        f"{alert}<div class='chat-log'>{core_html or hello}</div><div class='composer'><div class='ask-card'>{ask_note}"
        "<form id='home-ask' class='bar' method='post' action='/chat' role='form' aria-label='Chat'>"
        f"<input type='text' name='q' value='{_e(draft[:2000])}' aria-label='Ask a question' placeholder='Ask a question'{ask_attrs}></form>"
        f"<div class='ask-row'><div class='send-row'><button type='submit' form='home-ask' class='send' aria-label='Ask'>&#8593;</button>{agent}</div>"
        f"<div class='device-row'>{attach_control()}{device_controls(getattr(site, 'speech', None))}</div></div>{attached}</div>"
        f"<div class='ask-foot'><details class='tools'{' open' if filters else ''}><summary>Files and tools</summary><div class='tools-body'>{tools}</div></details>"
        f"<div class='composer-note'>{_conversation_controls(follow, temporary, tick_temporary)}</div></div></div>"
        f"{'' if core_html or draft or attached else _starters()}</div>"
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + HOME_CSS + "</style></head>"
        "<body>"
        + open_shell("home")
        + page
        + close_shell()
        + f"<script>{ATTACH_SCRIPT}</script><script>{MODEL_SCRIPT}</script><script>{DRAFT_SCRIPT}</script></body></html>"
    )
    return html.encode()


# ---- UC-023: compare purchase options and keep one purchase's return and warranty dates -------------------------------------------------------
PURCHASE_PATHS = frozenset({"/purchases/compare", "/purchases/dates", "/purchases/save"})
MAX_PURCHASE_FORM = 16 * 1024
PURCHASE_OPTIONS = 3
MAX_ITEM_NAME = 120
_MONEY = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,2})?")
_COUNT = re.compile(r"[0-9]{1,4}")
_NONCE = re.compile(r"[0-9a-f]{24}")
_MONEY_FIELDS = {"price": "price_minor", "running": "running_minor_per_year", "resale": "resale_minor"}
_SCORE_FIELDS = {"warranty": "warranty_months", "repairability": "repairability", "quality": "quality"}
_OPTION_LABELS = (
    ("name", "Name"),
    ("price", "Price"),
    ("running", "Running cost a year"),
    ("resale", "Resale value later"),
    ("warranty", "Warranty months"),
    ("warranty_source", "Warranty source"),
    ("repairability", "Repair score 0-10"),
    ("repairability_source", "Repair score source"),
    ("quality", "Quality score 0-10"),
    ("quality_source", "Quality source"),
)


def _money(minor: int | None) -> str:
    return "unknown" if minor is None else f"{'-' if minor < 0 else ''}{abs(minor) // 100}.{abs(minor) % 100:02d}"


def _figure_of(raw: str, pattern: re.Pattern[str], scale: int) -> int | None:
    """None for a blank (unknown) figure; a ValueError for anything that is not a plain number."""
    value = raw.strip()
    if not value:
        return None
    if not pattern.fullmatch(value):
        raise ValueError(value)
    return int(Decimal(value) * scale)


def comparison_result(form: dict[str, str]) -> str:
    """The deterministic comparison of the figures the owner supplied. A blank figure stays unknown and is never guessed."""
    currency = form.get("currency", "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        return "<p role='alert'>Give a three-letter currency. Nothing was compared.</p>"
    options = []
    try:
        for n in range(1, PURCHASE_OPTIONS + 1):
            name = form.get(f"name{n}", "").strip()
            if not name:
                continue
            figures: dict[str, int | None] = {field: _figure_of(form.get(f"{key}{n}", ""), _MONEY, 100) for key, field in _MONEY_FIELDS.items()}
            figures |= {field: _figure_of(form.get(f"{key}{n}", ""), _COUNT, 1) for key, field in _SCORE_FIELDS.items()}
            sources = {field: form.get(f"{key}_source{n}", "").strip()[:120] for key, field in _SCORE_FIELDS.items()}
            options.append(Option(name, currency, sources={k: v for k, v in sources.items() if v}, **figures))
        result = compare(options, int(form.get("years", "")))
    except (ValueError, CoreError):
        return "<p role='alert'>Nothing was compared: give 2 or more named options, whole years of use and plain numbers (repair and quality 0 to 10).</p>"

    def scored(row: dict[str, Any], field: str) -> str:
        value = "unknown" if row[field] is None else str(row[field])
        return f"{_e(value)}<br><small>Source: {_e(row['sources'].get(field, 'not given'))}</small>"

    rows = "".join(
        f"<tr><td>{_e(row['rank'] or 'unranked')}</td><td>{_e(row['name'])}</td><td>{_e(_money(row['total_minor']))}</td>"
        f"<td>{_e(_money(row['price_minor']))}</td><td>{_e(_money(row['running_minor']))}</td><td>{_e(_money(row['resale_minor']))}</td>"
        + "".join(f"<td>{scored(row, field)}</td>" for field in _SCORE_FIELDS.values())
        + f"<td>{_e(', '.join(row['unknown']).replace('_', ' ') or 'nothing')}</td></tr>"
        for row in result["options"]
    )
    best = "".join(
        f"<li>{_e(label.replace('_', ' '))}: {_e(', '.join(v) if isinstance(v, list) else v or 'not known')}</li>" for label, v in result["best"].items() if v
    )
    return (
        f"<h2>Comparison over {_e(result['years'])} years, {_e(currency)}</h2><p>Total is price plus running cost less resale, computed by code.</p>"
        "<table><thead><tr><th>Rank</th><th>Option</th><th>Total cost</th><th>Price</th><th>Running</th><th>Resale</th><th>Warranty months</th>"
        f"<th>Repair score</th><th>Quality score</th><th>Unknown</th></tr></thead><tbody>{rows}</tbody></table><ul>{best}</ul>"
    )


def _purchase(form: dict[str, str]) -> tuple[str, dict[str, Any], dict[str, str]] | None:
    """(name, the computed windows, the checked inputs) of one purchase, or None when the form is not valid."""
    name = " ".join(form.get("item", "").split())
    values = {key: form.get(key, "").strip() for key in ("bought_on", "return_days", "warranty_months")}
    if not 1 <= len(name) <= MAX_ITEM_NAME or not name.isprintable():
        return None
    try:
        dates = windows(
            values["bought_on"],
            return_days=_figure_of(values["return_days"], _COUNT, 1),
            warranty_months=_figure_of(values["warranty_months"], _COUNT, 1),
        )
    except (ValueError, CoreError):
        return None
    return name, dates, {"item": name, **values}


def _dates_review(form: dict[str, str]) -> str:
    found = _purchase(form)
    if found is None:
        return "<p role='alert'>Nothing was worked out: give a name, a purchase date as YYYY-MM-DD and whole numbers.</p>"
    name, dates, values = found
    clamped = "<p>The warranty's month has no such day, so it ends on the month's last day.</p>" if dates["warranty_clamped"] else ""
    return (
        f"<h2>Check the dates for {_e(name)}</h2><ul><li>Bought on {_e(dates['bought_on'])}</li>"
        f"<li>Return by: {_e(dates['return_by'] or 'not given')}</li><li>Warranty until: {_e(dates['warranty_until'] or 'not given')}</li></ul>{clamped}"
        "<p>Nothing is saved yet. Check these against the seller's and the warranty's own wording.</p>"
        f"<form method='post' action='/purchases/save'>{_hidden(**values, nonce=secrets.token_hex(12))}"
        "<button type='submit'>Save to my inventory</button></form>"
    )


def _dates_save(form: dict[str, str], link: Any) -> str:
    """The reviewed purchase as one `inventory.create` (local, reversible). The dates are worked out again here from the checked inputs."""
    found, nonce = _purchase(form), form.get("nonce", "")
    if link is None or found is None or not _NONCE.fullmatch(nonce):
        return "<p role='alert'>Not saved: the Core is not connected or the form is not valid.</p>"
    name, dates, _ = found
    fields = {key: dates[key] for key in ("return_by", "warranty_until") if dates[key]} | {"ownership_status": "owned"}
    payload = {"id": f"purchase-{nonce}", "date": dates["bought_on"], "title": name, "fields": fields}
    outcome = link.inventory_create(payload, f"purchase-save-{nonce}")
    if not isinstance(outcome, dict) or outcome.get("status") != "done":
        return "<p role='alert'>Not saved: the Core did not confirm it.</p>"
    return (
        f"<p role='status'>Saved {_e(name)} to your inventory. Your briefing lists its dates when they are close. "
        "You can undo this on the <a href='/actions'>Actions page</a>.</p>"
    )


def purchases_page(block: str = "", form: dict[str, str] | None = None) -> bytes:
    """Render the purchases page, with an optional block and the values already typed."""
    values = form or {}

    def box(name: str, label: str, size: int = 120) -> str:
        return f"<label>{_e(label)} <input name='{name}' maxlength='{size}' value='{_e(values.get(name, ''))}'></label> "

    options = "".join(
        f"<fieldset><legend>Option {n}</legend>" + "".join(box(f"{key}{n}", label) for key, label in _OPTION_LABELS) + "</fieldset>"
        for n in range(1, PURCHASE_OPTIONS + 1)
    )
    body = (
        block
        + "<h2>Compare options</h2><p>Enter the figures you have; leave a figure you do not know empty.</p>"
        + "<form method='post' action='/purchases/compare'>"
        + box("currency", "Currency", 3)
        + box("years", "Years of use", 2)
        + options
        + "<button type='submit'>Compare</button></form>"
        + "<h2>Return and warranty dates</h2><form method='post' action='/purchases/dates'>"
        + box("item", "Item")
        + box("bought_on", "Bought on (YYYY-MM-DD)", 10)
        + box("return_days", "Days to return", 3)
        + box("warranty_months", "Warranty months", 3)
        + "<button type='submit'>Work out dates</button></form>"
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Purchases</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('home')}<h1>Purchases</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode()


def handle_purchase(path: str, form: dict[str, str], link: Any) -> bytes:
    """Route a purchases form post to its comparison or date action and return the page."""
    if path == "/purchases/compare":
        return purchases_page(comparison_result(form), form)
    if path == "/purchases/dates":
        return purchases_page(_dates_review(form), form)
    return purchases_page(_dates_save(form, link))


BULK_DOMAINS = ("calendar", "contacts", "notes", "travel", "inventory", "admin", "projects", "commitments")
BULK_KINDS = ("archive", "rename", "set_field")
BULK_OPS = {"preview": "/v1/actions/bulk/preview", "execute": "/v1/actions/bulk/execute", "status": "/v1/actions/bulk/status", "undo": "/v1/actions/bulk/undo"}
_RECEIPT_STATUS = {"done": "Done", "outcome_unknown": "Outcome unknown"}
_UNDO_STATUS = {
    "available": "Can be undone",
    "undone": "Undone",
    "undo_outcome_unknown": "Undo outcome unknown",
    "not_reversible": "Cannot be undone",
    "unavailable": "Cannot be undone now",
}


def bulk_body(op: str, form: dict[str, str]) -> dict[str, Any] | None:
    """UC-035: the Core's request body for one bulk call, built from the form. None when the form cannot make one (the Core checks the rest)."""
    if op == "preview":
        return _bulk_preview_body(form)
    if op == "execute":
        count = form.get("count", "")
        return {"preview_id": form.get("preview_id", ""), "set_digest": form.get("set_digest", ""), "count": int(count)} if count.isdigit() else None
    return {"bulk_id": form.get("bulk_id", "")} if op in ("status", "undo") else None


def _bulk_preview_body(form: dict[str, str]) -> dict[str, Any] | None:
    kind, domain = form.get("kind", ""), form.get("domain", "")
    ids = [item.strip() for item in form.get("ids", "").split(",") if item.strip()]
    if kind not in BULK_KINDS or domain not in BULK_DOMAINS or not ids:
        return None
    body: dict[str, Any] = {"kind": kind, "domain": domain, "ids": ids}
    if kind == "rename":
        body.update(find=form.get("find", ""), replace=form.get("replace", ""))
    elif kind == "set_field":
        body.update(field=form.get("field", ""), value=form.get("value", ""))
    return body


def _receipt_rows(page: dict[str, Any]) -> str:
    rows = []
    for item in page.get("receipts", []):
        action_id = str(item.get("action_id") or "")
        undo_state = str(item.get("undo", ""))
        undo = ""
        if undo_state == "available" and re.fullmatch(r"[0-9a-f]{16}", action_id):
            undo = f"<form method='post' action='/actions/undo'><input type='hidden' name='action_id' value='{_e(action_id)}'><button type='submit'>Undo</button></form>"
        rows.append(
            f"<tr id='receipt-{_e(action_id)}'><td>{_e(item.get('action', ''))}<br><small>Receipt {_e(action_id or 'none')}{_approved(item)}</small></td><td>{_e(_RECEIPT_STATUS.get(str(item.get('status', '')), 'Unknown'))}</td>"
            f"<td>{_e(_UNDO_STATUS.get(undo_state, 'Unknown'))}</td><td>{undo}</td></tr>"
        )
    table = (
        f"<table><thead><tr><th>Action</th><th>Status</th><th>Undo</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        if rows
        else "<p>No actions yet.</p>"
    )
    links = []
    if page.get("previous"):
        links.append(f"<a href='/actions?cursor={_e(page['previous'])}'>Newer</a>")
    if page.get("next"):
        links.append(f"<a href='/actions?cursor={_e(page['next'])}'>Older</a>")
    return table + (f"<p>{' · '.join(links)}</p>" if links else "")


def _approved(item: dict[str, Any]) -> str:
    approval = item.get("approval")
    return f", approved by you (approval {_e(approval.get('reference'))})" if isinstance(approval, dict) else ""


# ---- PRD-4-01: the approval queue and the decision history, on the Actions page -------------------------------------------------------------
PENDING_PATH, DECISIONS_PATH = "/v1/actions/pending", "/v1/actions/decisions"
_QUERY = re.compile(r"[A-Za-z0-9._ -]{0,120}")
DECISION_WORDS = {
    "used": "Approved and used once",
    "withdrawn": "Declined",
    "expired": "Expired, not used",
    "approved_not_used": "Approved, not used",
    "awaiting_review": "Waiting for you",
}
# CON-02 / UC-L19: the actions that depend on a connected service, and what a waiting one says when its draft is no longer offered.
CONNECTOR_ACTIONS = frozenset(f"{entry.id}.{write['name']}" for entry in catalogue().values() for write in entry.writes)
NOT_APPROVABLE = "Cannot be approved here: its connection was disconnected or changed, or it has no saved draft. Nothing was run"


def _draft_value(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _draft(approval_id: str, review: dict[str, Any]) -> str:
    outcome = review.get("outcome") or {}
    payload = outcome.get("exact_payload") or {}
    shown = "".join(f"<dt>{_e(k)}</dt><dd style='white-space: pre-wrap'>{_e(_draft_value(v))}</dd>" for k, v in payload.items())
    hidden = _hidden(approval_id=approval_id, digest=draft_digest(review))
    return (
        f"<li class='card'><h3>{_e(review.get('action'))}</h3><p><small>Approval category {_e(outcome.get('category'))}. "
        f"Expires {_e(outcome.get('approval_expires_at'))}.</small></p><p>Exact draft:</p><dl>{shown}</dl>"
        f"<form method='post' action='/actions/approve'>{hidden}<button type='submit'>Approve and run once</button></form>"
        f"<form method='post' action='/actions/decline'>{hidden}<button type='submit'>Decline</button></form></li>"
    )


def approvals_panel(link: Any) -> str:
    """What waits for the owner's approval, each with the Core's exact local draft. Nothing is approved until a button is pressed."""
    fetch = getattr(link, "fetch", None)
    found = fetch(PENDING_PATH) if fetch is not None else None
    if found is None:
        return "<p role='alert'>The Core did not return the approval queue, so it is not shown as empty.</p>"
    items = []
    for entry in found.get("items") or []:
        approval_id = str(entry.get("approval_id"))
        review = link.pending_draft(approval_id)
        if review is not None:
            items.append(_draft(approval_id, review))
    listed = f"<ul>{''.join(items)}</ul>" if items else "<p role='status'>Nothing is waiting for your approval.</p>"
    more = "<p>More are waiting than are shown; decide these first.</p>" if found.get("truncated") else ""
    return listed + more


def decisions_panel(link: Any, query: str = "") -> str:
    """The Core's searchable record of approval decisions (action, state and time; never the content)."""
    query = query if _QUERY.fullmatch(query) else ""
    post = getattr(link, "post", None)
    found = post(DECISIONS_PATH, {"query": query}) if post is not None else None
    form = (
        "<form method='post' action='/actions/decisions'>"
        f"<label>Action or state <input name='query' maxlength='120' value='{_e(query)}'></label> <button type='submit'>Search</button></form>"
    )
    if found is None:
        return form + "<p role='alert'>The Core did not return the decision history.</p>"
    fetch = getattr(link, "fetch", None)
    queue = fetch(PENDING_PATH) if fetch is not None else None
    # Only a complete queue can show that a draft is gone.
    offered = None if queue is None or queue.get("truncated") else {entry.get("approval_id") for entry in queue.get("items") or []}

    def state_words(row: dict[str, Any]) -> str:
        state = str(row.get("state"))
        gone = offered is not None and state == "awaiting_review" and row.get("action") in CONNECTOR_ACTIONS and row.get("approval_id") not in offered
        return NOT_APPROVABLE if gone else DECISION_WORDS.get(state, state)

    rows = "".join(
        f"<li>{_e(row.get('action'))}: <strong>{_e(state_words(row))}</strong> "
        f"<small>asked {_e(row.get('requested_at'))}, approval {_e(row.get('approval_id'))}</small></li>"
        for row in found.get("items") or []
    )
    more = "<p>Only the newest are shown; search to narrow the list.</p>" if found.get("truncated") else ""
    return form + (f"<ul>{rows}</ul>" if rows else "<p role='status'>No approval decisions match.</p>") + more


def decide(link: Any, form: dict[str, str], *, approve: bool) -> str:
    """The owner's button on one pending draft. Returns the notice to show; it never claims more than the Core answered."""
    if link is None:
        return "The Core is not connected. Nothing was approved or run."
    result = link.decide_pending(form.get("approval_id", ""), form.get("digest", ""), approve=approve)
    if result is None:
        return "Nothing was decided or run: that draft is no longer waiting, or it changed, or the Core refused."
    if not approve:
        return "Declined. Nothing was run."
    outcome = result.get("outcome") or {}
    if outcome.get("status") == "done":
        return f"Approved and run once. Receipt {outcome.get('action_id')} is listed below."
    if not outcome or "outcome_unknown" in (outcome.get("status"), outcome.get("code")):  # an external failure is `failed` with this code
        return "Approved, but the outcome is unknown. Check the receipts before trying again."
    return f"Approved, but it did not run: {str(outcome.get('code') or outcome.get('status')).replace('_', ' ')}."


# ---- PRD-Q10: one exact calculation by the Core's code, never a model ---------------------------------------------------------------------------
COMPUTE_PATH = "/v1/compute"
# form kind -> (label, number of arguments)
CALCULATIONS = {
    "arithmetic": ("Sum or expression", 1),
    "convert": ("Convert units (value, from, to)", 3),
    "add_months": ("Date plus months (date, months)", 2),
    "add_days": ("Date plus days (date, days)", 2),
    "days_between": ("Days between two dates", 2),
    "weekday": ("Day of the week (date)", 1),
}


def compute_controls() -> str:
    """Render the calculation choices and input boxes for the controls form."""
    options = "".join(f"<option value='{kind}'>{_e(label)}</option>" for kind, (label, _) in CALCULATIONS.items())
    boxes = "".join(
        f"<input name='{name}' maxlength='200' aria-label='{label}'> " for name, label in (("a", "First value"), ("b", "Second value"), ("c", "Third value"))
    )
    return (
        "<details><summary>Exact calculation (no model)</summary><form method='post' action='/compute'>"
        f"<label>Calculate <select name='kind'>{options}</select></label> {boxes}<button type='submit'>Calculate</button>"
        "<p><small>Examples: .1+.2 &middot; 2.5, km, m &middot; 2027-01-31, 1</small></p></form></details>"
    )


def compute_block(link: Any, form: dict[str, str]) -> str:
    """The Core's signed `/v1/compute` result with its method. A clamped date is said; an inexact decimal is shown as a fraction."""
    kind = form.get("kind", "")
    count = CALCULATIONS.get(kind, ("", 0))[1]
    args = [form.get(name, "").strip() for name in ("a", "b", "c")][:count]
    if kind == "convert":
        args = [args[0], args[1].lower(), args[2].lower()]
    reply = link.post(COMPUTE_PATH, {"kind": kind, "args": args, "explain": True}) if link is not None and count and all(args) else None
    if reply is None:
        return "<p role='alert'>Not calculated: check the values (an ambiguous number such as 1,250 is refused). Nothing was guessed.</p>"
    basis = reply.get("basis") or {}
    lines = [f"<p><strong>Result: {_e(reply.get('value'))}{' ' + _e(args[2]) if kind == 'convert' else ''}</strong></p>"]
    if not reply.get("exact"):
        lines.append(f"<p>This has no finite decimal form; the fraction above is exact. Approximately {_e(reply.get('approximate'))}.</p>")
    if reply.get("clamped"):
        lines.append(
            f"<p>Clamped: {_e(args[0])} plus {_e(args[1])} month(s) has no such day in the target month, so its last day, {_e(reply.get('value'))}, is used.</p>"
        )
    lines.append(
        f"<p><small>Calculated by code, not a model. Method: {_e(basis.get('method'))}, rule {_e(basis.get('rule'))}. Input: {_e(', '.join(args))}.</small></p>"
    )
    return "<section role='status'><h2>Exact calculation</h2>" + "".join(lines) + "</section>"


def _bulk_forms(reply: dict[str, Any] | None) -> str:
    options = "".join(f"<option>{d}</option>" for d in BULK_DOMAINS)
    kinds = "".join(f"<option>{k}</option>" for k in BULK_KINDS)
    preview = (
        "<form method='post' action='/actions/bulk/preview'><h3>Preview a bulk change</h3>"
        f"<label>Area <select name='domain'>{options}</select></label> <label>Change <select name='kind'>{kinds}</select></label><br>"
        "<label>Record ids (comma separated) <input name='ids' required></label><br>"
        "<label>Find <input name='find'></label> <label>Replace with <input name='replace'></label><br>"
        "<label>Field <input name='field'></label> <label>Value <input name='value'></label><br>"
        "<button type='submit'>Preview</button></form>"
    )
    return preview + _bulk_reply(reply)


PREVIEW_SAMPLE = 20  # UC-035: the first records shown before the change runs; the rest are said, never silently cut


def _preview_items(reply: dict[str, Any]) -> str:
    """UC-035: each affected record with its exact value before and after the change, shown before anything runs."""
    items = [item for item in reply.get("items") or [] if isinstance(item, dict)]
    rows = "".join(
        f"<li>{_e(item.get('title', ''))}: <span>{_e(item.get('before', ''))}</span> → <strong>{_e(item.get('after', ''))}</strong></li>"
        for item in items[:PREVIEW_SAMPLE]
    )
    more = f"<p>{len(items) - PREVIEW_SAMPLE} more records are affected and will change too.</p>" if len(items) > PREVIEW_SAMPLE else ""
    skipped = len(reply.get("not_affected") or [])
    left = f"<p>{_e(skipped)} selected records are left alone.</p>" if skipped else ""
    listing = f"<ol>{rows}</ol>" if rows else "<p>No record would change.</p>"
    return f"<h4>What will change</h4>{listing}{more}{left}"


def _bulk_reply(reply: dict[str, Any] | None) -> str:
    if reply is None:
        return "<p>The Core did not run that bulk step. Nothing was changed by this step.</p>"
    summary = f"<p>Status: {_e(reply.get('status', ''))}. Code: {_e(reply.get('code', ''))}. Records: {_e(reply.get('count', 0))}.</p>"
    if "preview_id" in reply:  # a preview: the only way to run it is the execute form, with exactly this set
        return (
            summary
            + f"<p>Preview {_e(reply['preview_id'])} lists {_e(reply.get('count', 0))} records. Nothing is changed until you run it.</p>"
            + _preview_items(reply)
            + "<form method='post' action='/actions/bulk/execute'>"
            f"<input type='hidden' name='preview_id' value='{_e(reply['preview_id'])}'>"
            f"<input type='hidden' name='set_digest' value='{_e(reply.get('set_digest', ''))}'>"
            f"<input type='hidden' name='count' value='{_e(reply.get('count', 0))}'>"
            "<button type='submit'>Run this bulk change</button></form>"
        )
    bulk_id = str(reply.get("bulk_id", ""))
    if re.fullmatch(r"[0-9a-f]{16}", bulk_id):
        return summary + (
            "<form method='post' action='/actions/bulk/status'>"
            f"<input type='hidden' name='bulk_id' value='{_e(bulk_id)}'><button type='submit'>Check status</button></form>"
            "<form method='post' action='/actions/bulk/undo'>"
            f"<input type='hidden' name='bulk_id' value='{_e(bulk_id)}'><button type='submit'>Undo this bulk change</button></form>"
        )
    return summary


def actions_page(
    connected: bool,
    receipts: dict[str, Any] | None,
    notice: str = "",
    bulk: dict[str, Any] | None = None,
    approvals: str = "",
    decisions: str = "",
    *,
    tasks: str = "",
) -> bytes:
    """UC-015 and UC-035: the owner's action receipts with undo, and the bulk change steps. Everything from the Core is escaped."""
    if not connected:
        body = empty_state("Actions are not connected", "Start Atlas with the Core connection to see and undo actions.", "/home", "Back to home")
    else:
        alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
        listing = _receipt_rows(receipts) if receipts is not None else "<p>The Core did not return the action receipts.</p>"
        waiting = f"<section><h2>Waiting for your approval</h2>{approvals}</section>" if approvals else ""
        history = f"<section><h2>Approval history</h2>{decisions}</section>" if decisions else ""
        body = (
            f"{alert}{waiting}{tasks}<section><h2>Action receipts</h2>{listing}</section>{history}<section><h2>Bulk changes</h2>{_bulk_forms(bulk)}</section>"
        )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Actions</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('actions')}<h1>Actions</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


# ---- UC-005, UC-031, UC-032: "what changed", past questions and "what can Atlas do?" -------------------------------------------------------
CHANGES_PAGE_PATH, SEEN_PATH = "/v1/changes/page", "/v1/changes/seen"
CONVERSATIONS_SEARCH, CONVERSATIONS_CHANGE = "/v1/conversations/search", "/v1/conversations/change"
CAPABILITIES_PATH = "/v1/capabilities"
POST_PATHS = frozenset(
    {"/changes/seen", "/history/search", "/history/change", "/history/delete", "/history/delete/approve", "/history/delete/keep"}
) | frozenset({"/house/preview", "/house/set", "/house/undo", "/house/arm", "/house/stop", "/house/room-map"})
REVIEW, APPROVE = "/v1/actions/pending/review", "/v1/actions/approve"  # the existing approval routes, used for a deletion only
VIEWS = ("active", "archived", "all")
HISTORY_QUERY_LIMIT = 200  # the search box's own limit
MARKS = {"pin": "Pinned.", "unpin": "Unpinned.", "archive": "Archived.", "unarchive": "Restored from the archive."}
RETENTION = {"kept_until_deleted": "Past questions are kept until you delete them."}
ANSWER_WORDS = {"ready": "answer saved", "withheld": "answer withheld: a source is no longer allowed", "none": "no answer", "pending": "still running"}
_TASK = re.compile(r"[A-Za-z0-9_-]{8,64}")
_CHANGE_CURSOR = re.compile(r"[0-9]{1,10}\.[0-9a-f]{64}")


def _page(title: str, body: str) -> bytes:
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_e(title)}</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('home')}<h1>{_e(title)}</h1><p><a href='/home'>Back to home</a></p>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def _not_connected(title: str) -> bytes:
    return _page(title, empty_state("The Core is not connected", "Start Atlas with the Core connection to use this.", "/home", "Back to home"))


def _status(notice: str) -> str:
    return f"<p role='status'>{_e(notice)}</p>" if notice else ""


def _hidden(**fields: object) -> str:
    return "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())


def _file_names(folder: Path | None) -> dict[str, str]:
    """The Core's document ids for the files in the folder now, so a change can be shown by name. Names only; no file is opened."""
    names: dict[str, str] = {}
    if folder is None:
        return names
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            relative = (Path(root) / name).relative_to(folder).as_posix()
            names[source_id_for(relative)] = relative
    return names


def _change_rows(summary: dict[str, Any], folder: Path | None) -> str:
    since = summary.get("since", "")
    records = "".join(
        f"<li><strong>{_e(r.get('change'))}</strong>: {_e(r.get('title'))} <small>({_e(r.get('domain'))} record, {_e(r.get('at'))})</small></li>"
        for r in summary.get("records") or []
    )
    sources = [s for s in summary.get("sources") or [] if isinstance(s, dict)]
    names = _file_names(folder) if any(s.get("source_type") == "documents" for s in sources) else {}
    rows = []
    for item in sources:
        ident = str(item.get("source_id"))
        name = names.get(ident) if item.get("source_type") == "documents" else None
        when = f"file time {item['dated']}" if item.get("dated") else f"some time between {since} and {summary.get('as_of')}"
        rows.append(
            f"<li><strong>{_e(item.get('change'))}</strong>: {_e(name or 'item ' + ident)} "
            f"<small>(source: {_e(item.get('source_type'))}; {_e(when)})</small></li>"
        )
    listed = records + "".join(rows)
    return f"<ul>{listed}</ul>" if listed else ""


def _changes_body(link: Any, folder: Path | None, cursor: str, notice: str) -> str:
    if cursor and not _CHANGE_CURSOR.fullmatch(cursor):
        cursor = ""
    reply = link.post(CHANGES_PAGE_PATH, {"cursor": cursor or None})
    if reply is None or not isinstance(reply.get("summary"), dict):
        return _status(notice) + "<p role='alert'>The Core did not return the changes. The list may have changed: <a href='/changes'>read it again</a>.</p>"
    summary = reply["summary"]
    state = summary.get("state")
    counts = summary.get("counts") or {}
    if state == "no_baseline":
        lead = "<p>You have not marked anything as seen yet, so there is nothing to compare with. Mark this as seen to start.</p>"
    else:
        lead = (
            f"<p>Since you last marked as seen ({_e(summary.get('since'))}): {_e(counts.get('added', 0))} added, "
            f"{_e(counts.get('edited', 0))} edited, {_e(counts.get('removed', 0))} removed. Read at {_e(summary.get('as_of'))}.</p>"
        )
        if state == "no_changes":
            lead += "<p role='status'>No changes.</p>"
    unchecked = ", ".join(_e(name) for name in summary.get("not_checked") or [])
    if unchecked:
        lead += f"<p>Not checked (not allowed, or not fully indexed): {unchecked}.</p>"
    lead += "<p><small>Files are compared as the index last took them in. After changing files, press Index now on the home page.</small></p>"
    if reply.get("next_page"):
        action = f"<p><a href='/changes?cursor={_e(reply['next_page'])}'>Next page</a> (mark as seen is on the last page)</p>"
    else:
        fields = _hidden(through_seq=summary.get("through_seq"), sources_digest=summary.get("sources_digest"), seen_receipt=reply.get("seen_receipt") or "")
        action = f"<form method='post' action='/changes/seen'>{fields}<button type='submit'>Mark as seen</button></form>"
    return _status(notice) + lead + _change_rows(summary, folder) + action


def changes_page(link: Any, folder: Path | None, cursor: str = "", notice: str = "") -> bytes:
    """UC-005: what was added, edited or removed since the owner last marked it seen, one Core page at a time."""
    if link is None:
        return _not_connected("What changed?")
    return _page("What changed?", _changes_body(link, folder, cursor, notice))


def _mark_seen(link: Any, form: dict[str, str], folder: Path | None) -> bytes:
    position, receipt = form.get("through_seq", ""), form.get("seen_receipt", "")
    reply = None
    if position.isascii() and position.isdigit():
        body = {"through_seq": int(position), "sources_digest": form.get("sources_digest", ""), "seen_receipt": receipt}
        reply = link.post(SEEN_PATH, body)
    notice = "Marked as seen." if reply is not None else "Not marked: something changed since this list was read, or the Core refused. Read it again."
    return changes_page(link, folder, "", notice)


def _listing(link: Any, query: str, view: str) -> dict[str, Any] | None:
    return link.post(CONVERSATIONS_SEARCH, {"query": query, "view": view})


def _change_form(task_id: str, change: str, label: str, view: str) -> str:
    return f"<form method='post' action='/history/change'>{_hidden(task_id=task_id, change=change, view=view)}<button type='submit'>{label}</button></form>"


def _conversation(item: dict[str, Any], view: str, query: str) -> str:
    task_id = str(item.get("task_id"))
    marks = " · ".join(word for word, on in (("Pinned", item.get("pinned")), ("Archived", item.get("archived"))) if on)
    pin = _change_form(task_id, "unpin", "Unpin", view) if item.get("pinned") else _change_form(task_id, "pin", "Pin", view)
    archive = _change_form(task_id, "unarchive", "Unarchive", view) if item.get("archived") else _change_form(task_id, "archive", "Archive", view)
    delete = f"<form method='post' action='/history/delete'>{_hidden(task_id=task_id, query=query, view=view)}<button type='submit'>Delete…</button></form>"
    return (
        f"<li><a href='/home?task={_e(task_id)}'>{_e(item.get('question'))}</a> <small>{_e(item.get('created_at'))} · {_e(item.get('state'))} · "
        f"{_e(ANSWER_WORDS.get(str(item.get('answer')), 'unknown'))}{' · ' + _e(marks) if marks else ''}</small>{pin}{archive}{delete}</li>"
    )


def history_page(link: Any, query: str = "", view: str = "active", notice: str = "") -> bytes:
    """UC-031: the Core's own history of past questions; nothing is kept or made up by the website."""
    if len(query) > HISTORY_QUERY_LIMIT:
        notice = f"The search is {len(query)} characters and the limit is {HISTORY_QUERY_LIMIT}. It was not used: shorten it and search again."
        query = ""
    if link is None:
        return _not_connected("Past questions")
    view = view if view in VIEWS else "active"
    options = "".join(
        f"<option value='{v}'{' selected' if v == view else ''}>{label}</option>" for v, label in zip(VIEWS, ("Not archived", "Archived", "All"), strict=True)
    )
    search_form = (
        "<form method='post' action='/history/search'>"
        f"<label>Words in the question <input name='query' maxlength='200' value='{_e(query)}'></label> "
        f"<label>Show <select name='view'>{options}</select></label> <button type='submit'>Search</button></form>"
    )
    reply = _listing(link, query, view)
    if reply is None:
        return _page("Past questions", _status(notice) + search_form + "<p role='alert'>The Core did not return the history.</p>")
    retention = RETENTION.get(str(reply.get("retention")), "The Core did not say how long questions are kept.")
    rows = "".join(_conversation(item, view, query) for item in reply.get("items") or [] if isinstance(item, dict))
    listing = f"<ul>{rows}</ul>" if rows else "<p role='status'>No past questions here.</p>"
    omitted = reply.get("omitted")
    count = f"{_e(omitted)} more are" if omitted else "There are more, which are"
    more = (
        f"<p>{count} not listed: the list shows {len(reply.get('items') or [])} at a time, pinned and newest first. Search for a word to narrow it.</p>"
        if reply.get("more")
        else ""
    )
    other = "<p><a href='/actions'>Approvals, action receipts and their history</a></p>"
    return _page("Past questions", f"{_status(notice)}{other}<p>{_e(retention)}</p>{search_form}{listing}{more}")


def _find(link: Any, task_id: str, query: str, view: str) -> dict[str, Any] | None:
    reply = _listing(link, query[:200], view if view in VIEWS else "all")  # the list the owner chose it from
    return next((i for i in (reply or {}).get("items") or [] if i.get("task_id") == task_id), None)


def _ask_delete(link: Any, task_id: str, query: str, view: str) -> bytes:
    """Step one: the Core holds the deletion for approval. Nothing is deleted and the page shows the exact question that would be."""
    item = _find(link, task_id, query, view)
    if item is None:
        return history_page(link, notice="That question was not found. Nothing was deleted.")
    held = link.post(CONVERSATIONS_CHANGE, {"task_id": task_id, "change": "delete"}) or {}
    if held.get("status") != "needs_approval" or not held.get("approval_id"):
        return history_page(link, notice="Not deleted: the Core refused. A question still running must be stopped first.")
    record = link.task(task_id, "") or {}
    question = record.get("objective") or item.get("question")
    hidden = _hidden(task_id=task_id, approval_id=held["approval_id"], query=query, view=view)
    body = (
        "<p>Delete this question and its answer for good? It cannot be undone.</p>"
        f"<blockquote style='white-space: pre-wrap'>{_e(question)}</blockquote>"
        f"<form method='post' action='/history/delete/approve'>{hidden}<button type='submit'>Approve and delete</button></form>"
        f"<form method='post' action='/history/delete/keep'>{hidden}<button type='submit'>Keep it</button></form>"
    )
    return _page("Delete a past question", body)


def _decide_delete(link: Any, form: dict[str, str], *, approve: bool) -> bytes:
    """Step two, the owner's button. Only a pending conversation deletion for exactly this id is decided here, never another action's approval."""
    task_id, approval = form.get("task_id", ""), form.get("approval_id", "")
    review = link.post(REVIEW, {"approval_id": approval}) or {}
    if review.get("action") != "conversation.erase" or (review.get("outcome") or {}).get("exact_payload") != {"task_id": task_id}:
        return history_page(link, notice="Nothing was deleted: that approval is not waiting for this question.")
    if not approve:
        link.post(APPROVE, {"approval_id": approval, "decision": "decline"})
        return history_page(link, notice="Kept. Nothing was deleted.")
    if not (link.post(APPROVE, {"approval_id": approval}) or {}).get("granted"):
        return history_page(link, notice="Nothing was deleted: the approval was not granted.")
    result = link.post(CONVERSATIONS_CHANGE, {"task_id": task_id, "change": "delete", "approval_id": approval}) or {}
    return history_page(link, notice="Deleted." if result.get("deleted") is True else "The deletion was not confirmed. Check the list.")


def handle(path: str, form: dict[str, str], link: Any, folder: Path | None) -> bytes:
    """One of the POST forms of the "what changed" and past-question pages."""
    if link is None:
        return _not_connected("Atlas")
    if path.startswith("/house/"):
        return _house_post(path, form, link)
    if path == "/changes/seen":
        return _mark_seen(link, form, folder)
    return _history_post(path, form, link)


def _history_post(path: str, form: dict[str, str], link: Any) -> bytes:
    view, task_id = form.get("view", "active"), form.get("task_id", "")
    if path == "/history/search":
        return history_page(link, form.get("query", "").strip(), view)
    if not _TASK.fullmatch(task_id):
        return history_page(link, notice="That question was not found. Nothing was changed.")
    if path == "/history/delete":
        return _ask_delete(link, task_id, form.get("query", ""), view)
    if path in ("/history/delete/approve", "/history/delete/keep"):
        return _decide_delete(link, form, approve=path.endswith("approve"))
    change = form.get("change", "")
    reply = link.post(CONVERSATIONS_CHANGE, {"task_id": task_id, "change": change}) if change in MARKS else None
    return history_page(link, view=view, notice=MARKS[change] if reply is not None else "The Core did not make that change.")


STATE_WORDS = {
    "available": "Available",
    "on": "On",
    "connected": "Connected",
    "off": "Off",
    "not_connected": "Not connected",
    "needs_attention": "Needs attention",
    "not_installed": "Not installed",
    "not_set_up": "Not set up",
    "not_built": "Not built",
}
KIND_TITLES = {
    "source": "Your sources",
    "records": "Your records",
    "connector": "Connections",
    "research": "Public web search",
    "browser": "Page reading",
    "model": "Local models",
    "action": "Actions",
    "feature": "Features",
    "future": "Not built yet",
}


def capabilities_page(link: Any) -> bytes:
    """UC-032: the Core's capability registry with each actual state. Connections and devices are managed on the Connections page (UC-027)."""
    title = "What can Atlas do?"
    if link is None:
        return _not_connected(title)
    top = "<p><a class='btn' href='/connections'>Manage connections and devices</a></p>"
    reply = link.fetch(CAPABILITIES_PATH)
    if reply is None or not isinstance(reply.get("capabilities"), list):
        return _page(title, top + "<p role='alert'>The Core did not return what it can do, so nothing is claimed here.</p>")
    groups: dict[str, list[str]] = {}
    for entry in reply["capabilities"]:
        state = str(entry.get("state"))
        asks = " · asks you first" if entry.get("asks_first") else ""
        groups.setdefault(str(entry.get("kind")), []).append(
            f"<li>{_e(str(entry.get('id')).replace('_', ' '))}: <strong>{_e(STATE_WORDS.get(state, state.replace('_', ' ')))}</strong>{asks}</li>"
        )
    order = [*KIND_TITLES, *(kind for kind in groups if kind not in KIND_TITLES)]
    body = "".join(f"<h2>{_e(KIND_TITLES.get(kind, kind))}</h2><ul class='facts'>{''.join(groups[kind])}</ul>" for kind in order if kind in groups)
    lead = "<p>This is what the Core reports now. Only entries marked Available, On or Connected work.</p>"
    return _page(title, top + lead + body)


# ---- HOM-01, UC-019, UC-052: energy, thermostat and heating schedule from the connected home bridge ------------------------------------------
MAX_ROOM_REVISION_DIGITS = 10
ENERGY_PATH, DEVICES_PATH = "/v1/home/energy", "/v1/home/devices"
INVENTORY_PATH = "/v1/records/inventory"
CHART_DAYS = 31
_DUE = (("warranty_until", "Warranty ends"), ("return_by", "Return by"), ("repair_due", "Repair due"))
SCHEDULE_PATH, SCHEDULE_STOP_PATH = "/v1/home/heating-schedule", "/v1/home/heating-schedule/stop"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
HEATING_ZONE = "Europe/Amsterdam"
DAYS_SHOWN = 7
READINGS_SHOWN = 7
_DEGREES = re.compile(r"[0-9]{1,2}(?:\.[0-9])?")
_TARIFF = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,6})?")
_CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_DEVICE = re.compile(r"[A-Za-z0-9_-]{1,40}")
_PROGRAM = re.compile(r"[0-9a-f]{32}")
_RECEIPT_ID = re.compile(r"[0-9a-f]{16}")
_BRIDGE_STATES = {"not_connected": "No home bridge is connected.", "unavailable": "The home bridge could not give a usable answer."}
_SCHEDULE_STATES = {
    "not_armed": "No heating schedule is running.",
    "armed": "Heating schedule running.",
    "expired": "The heating schedule has expired and changes nothing.",
    "owner_changed": "The heating schedule is held: the owner who armed it is no longer active.",
    "link_changed": "The heating schedule is held: the home connection changed since it was armed.",
}


def _tenths(value: int) -> str:
    return f"{Decimal(value) / 10:.1f}"


def _to_tenths(raw: str) -> int | None:
    return int(Decimal(raw) * 10) if _DEGREES.fullmatch(raw.strip()) else None


def _gap(seconds: int) -> str:
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours} h {minutes} min"


def _quality(missing: int, estimated: int) -> str:
    words = [*(["estimated"] if estimated else []), *(["incomplete"] if missing else [])]
    text = "/".join(words) if words else "measured, complete"
    return text + (f" (no reading for {_gap(missing)})" if missing else "")


def _cost(wh: int, tariff: str) -> str:
    """Exact decimal arithmetic on the owner's own tariff; never a bill, and never a figure without a tariff."""
    if not tariff:
        return "unknown (no tariff entered)"
    kwh = Decimal(wh) / 1000
    cost = (kwh * Decimal(tariff)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{kwh.normalize():f} kWh x EUR {tariff} = EUR {cost} estimate"


def _window_days(starts_at: str, ends_at: str) -> list[str]:
    """Every UTC calendar day the report window touches, oldest first."""
    first = datetime.fromisoformat(starts_at).date()
    last = (datetime.fromisoformat(ends_at) - timedelta(seconds=1)).date()
    return [date.fromordinal(number).isoformat() for number in range(first.toordinal(), last.toordinal() + 1)]


def _not_shown(count: int, what: str) -> str:
    return f"<p><small>{count} earlier {what} not shown.</small></p>" if count else ""


def _device_days(devices: list[dict[str, Any]], window: list[str]) -> str:
    """Each device's own completed measured days; a day without one is said to be so, never filled with zero."""
    blocks = []
    for d in devices:
        measured = {row["day"]: row["energy_wh"] for row in d["measured_days"]}
        items = "".join(
            f"<li>{_e(day)} (UTC): "
            + (f"{_e(measured[day])} Wh, measured, complete day" if day in measured else "no complete measured day (data missing, partial or estimated)")
            + "</li>"
            for day in window[-DAYS_SHOWN:]
        )
        blocks.append(f"<h4>{_e(d['id'])}</h4><ul>{items}</ul>")
    return f"<h3>Device days (latest {DAYS_SHOWN} at most)</h3>" + "".join(blocks) + _not_shown(len(window[:-DAYS_SHOWN]), "day(s) of this window")


def _comfort_chart(readings: list[dict[str, Any]]) -> str:
    """The shown indoor temperatures as separate dots, evenly spaced in reading order. They are not joined: between readings there is no data."""
    values = [int(c["temperature_tenths_c"]) for c in readings]
    low, high = min(values), max(values)
    marks = ""
    for index, value in enumerate(values):
        x, y = 26 + index * 52, 66 - (round((value - low) * 40 / (high - low)) if high > low else 20)
        marks += (
            f"<line x1='{x}' y1='{y}' x2='{x}' y2='82' stroke='var(--line)' stroke-width='2'/><circle cx='{x}' cy='{y}' r='6' fill='var(--accent)'/>"
            f"<text x='{x}' y='{y - 12}' text-anchor='middle' font-size='12' font-weight='650' fill='var(--ink)'>{_e(_tenths(value))}</text>"
        )
    return (
        f"<svg viewBox='0 0 {52 * len(values)} 84' width='100%' height='120' preserveAspectRatio='xMinYMax meet' role='img' "
        f"aria-label='Indoor temperature, {len(values)} readings, lowest {_e(_tenths(low))} C, highest {_e(_tenths(high))} C'>{marks}</svg>"
    )


def _comfort_section(readings: list[dict[str, Any]], window: list[str]) -> str:
    """The indoor readings carry no device id, so they are shown for the home, not per device."""
    head = "<h3>Indoor readings</h3>"
    if not readings:
        return head + "<p>No indoor reading in this report, so comfort over time is unknown.</p>"
    items = "".join(
        f"<li>{_e(c['observed_at'])}: {_e(_tenths(c['temperature_tenths_c']))} C, humidity {_e(_tenths(c['humidity_tenths_percent']))} % "
        f"<small>({_e(c['quality'])})</small></li>"
        for c in readings[-READINGS_SHOWN:]
    )
    seen = {str(c["observed_at"])[:10] for c in readings}
    chart = _comfort_chart(readings[-READINGS_SHOWN:])
    missing = [day for day in window[-DAYS_SHOWN:] if day not in seen]
    gaps = f"<p>No indoor reading on: {_e(', '.join(missing))} (UTC).</p>" if missing else ""
    return (
        head
        + "<p><small>For the home as a whole; the report does not tie them to a device. Times between readings have no data.</small></p>"
        + chart
        + f"<ul>{items}</ul>"
        + _not_shown(len(readings[:-READINGS_SHOWN]), "reading(s)")
        + gaps
    )


def _energy_chart(measured: list[dict[str, Any]], window: list[str]) -> str:
    """One bar per day of the window from completed measured days only; a day without one is a marked gap, never a zero bar."""
    values = {row["day"]: row["energy_wh"] for row in measured}
    days = window[-CHART_DAYS:]
    top = max((values.get(day, 0) for day in days), default=0)
    if not any(day in values for day in days):
        return ""
    marks = ""
    listed = ""
    for index, day in enumerate(days):
        x = index * 24
        listed += f"<li>{_e(day)}: {_e(values[day])} Wh measured</li>" if day in values else f"<li>{_e(day)}: no complete measured day</li>"
        if day in values:
            height = round(values[day] * 100 / top) if top else 0
            marks += f"<rect x='{x + 2}' y='{110 - height}' width='20' height='{height}' rx='3' fill='var(--accent)'><title>{_e(day)}: {_e(values[day])} Wh measured</title></rect>"
        else:
            marks += (
                f"<text x='{x + 12}' y='108' text-anchor='middle' fill='var(--muted)' font-size='10'>?<title>{_e(day)}: no complete measured day</title></text>"
            )
    return (
        f"<figure><figcaption>Measured Wh per UTC day, {_e(days[0])} to {_e(days[-1])}. Highest: {_e(top)} Wh. ? marks a day with no complete measurement.</figcaption>"
        f"<svg viewBox='0 0 {len(days) * 24} 112' width='100%' height='160' preserveAspectRatio='xMinYMax meet' role='img' aria-label='Measured energy per day'>"
        f"{marks}<line x1='0' y1='111' x2='{len(days) * 24}' y2='111' stroke='var(--line)'/></svg>"
        f"<ul class='visually-hidden'>{listed}</ul></figure>"
    )


def _cost_comparison(measured: list[dict[str, Any]], tariff: str, other: str) -> str:
    """The same measured energy at the owner's two tariffs, by exact decimal arithmetic."""
    if not (tariff and other and measured):
        return ""
    wh = sum(row["energy_wh"] for row in measured)
    kwh = Decimal(wh) / 1000
    first, second = ((kwh * Decimal(rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) for rate in (tariff, other))
    return (
        f"<h3>Cost comparison</h3><p>{len(measured)} completed measured day(s), {kwh.normalize():f} kWh.</p>"
        f"<table><thead><tr><th>Tariff per kWh</th><th>Estimate</th></tr></thead><tbody><tr><td>EUR {_e(tariff)}</td><td>EUR {first}</td></tr>"
        f"<tr><td>EUR {_e(other)}</td><td>EUR {second}</td></tr></tbody></table><p>Difference (second minus first): EUR {second - first}. Not a bill.</p>"
    )


def _inventory_section(listing: dict[str, Any] | None) -> str:
    """Warranty, return and repair dates from the owner's inventory records, in date order."""
    head = "<h2>Inventory and maintenance</h2>"
    if listing is None:
        return head + "<p role='status'>The Core did not return inventory records (check the permission in Settings), so none are shown.</p>"
    rows = listing.get("records") or []
    if not rows:
        return head + "<p>No inventory records yet.</p>"
    events, undated = [], []
    for row in rows:
        data = row.get("fields") or {}
        about = [str(data[name]) for name in ("category", "location") if data.get(name)]
        if data.get("repair_status") == "in_progress":
            about.append("repair in progress")
        if data.get("ownership_status") in ("returned", "sold"):
            about.append(str(data["ownership_status"]))
        label = str(row.get("title", "")) + (f" ({', '.join(about)})" if about else "")
        dated = [(str(data[name]), words) for name, words in _DUE if data.get(name)]
        events += [(day, words, label) for day, words in dated]
        if not dated:
            undated.append(label)
    body = head
    if events:
        body += (
            "<ol class='timeline'>" + "".join(f"<li><strong>{_e(day)}</strong> {_e(words)}: {_e(label)}</li>" for day, words, label in sorted(events)) + "</ol>"
        )
    if undated:
        body += "<h3>No date recorded</h3><ul>" + "".join(f"<li>{_e(label)}</li>" for label in undated) + "</ul>"
    return body + ("<p><small>Only the first page of inventory records is shown.</small></p>" if listing.get("next_cursor") else "")


def _energy_section(report: dict[str, Any] | None, tariff: str, other: str = "") -> str:
    head = "<h2>Energy</h2>"
    summary = (report or {}).get("summary")
    if report is None or report.get("status") != "available" or not isinstance(summary, dict):
        state = str((report or {}).get("status"))
        return f"<section class='card'>{head}<p role='status'>{_BRIDGE_STATES.get(state, 'The Core did not return the energy report.')}</p></section>"
    body = (
        f"<section class='card wide'>{head}<p>Source: connected home bridge, read now. Window {_e(summary['starts_at'])} to {_e(summary['ends_at'])}.</p>"
        f"<p><strong>Whole home: {_e(summary['measured_wh'])} Wh measured</strong>, {_e(summary['estimated_wh'])} Wh estimated. "
        f"Quality: {_e(_quality(summary['missing_seconds'], summary['estimated_wh'] or summary['estimated_seconds']))}.</p>"
    )
    rows = "".join(
        f"<tr><td>{_e(d['id'])}</td><td>{_e(d['measured_wh'])} Wh measured</td><td>{_e(d['estimated_wh'])} Wh estimated</td>"
        f"<td>{_e(_quality(d['missing_seconds'], d['estimated_wh'] or d['estimated_seconds']))}</td></tr>"
        for d in summary.get("devices") or []
    )
    if rows:
        body += (
            "<h3>Device readings</h3><p><small>Shown on their own. They are not added to the whole-home figure.</small></p>"
            f"<table><thead><tr><th>Device</th><th>Measured</th><th>Estimated</th><th>Quality</th></tr></thead><tbody>{rows}</tbody></table>"
        )
    window = _window_days(summary["starts_at"], summary["ends_at"])
    body += _energy_chart(summary.get("measured_days") or [], window) + "</section>"
    if summary.get("devices"):
        body += f"<section class='card'>{_device_days(summary['devices'], window)}</section>"
    body += f"<section class='card'>{_comfort_section(summary.get('comfort') or [], window)}</section>"
    days = "".join(
        f"<li>{_e(d['day'])}: {_e(d['energy_wh'])} Wh measured. Cost: {_e(_cost(d['energy_wh'], tariff))}.</li>"
        for d in (summary.get("measured_days") or [])[-DAYS_SHOWN:]
    )
    body += (
        f"<section class='card wide'><h3>Completed days (latest {DAYS_SHOWN} at most)</h3><p>Whole-home full-report days, not the current analysis filter.</p>"
        + (f"<ul>{days}</ul>" if days else "<p>No completed measured day in this window, so no cost.</p>")
    )
    return body + _cost_comparison(summary.get("measured_days") or [], tariff, other) + "</section>"


def _device_section(report: dict[str, Any] | None) -> str:
    head = "<h2>Thermostat</h2>"
    state = str((report or {}).get("state"))
    if state != "available":
        return head + f"<p role='status'>{_BRIDGE_STATES.get(state, 'The Core did not return the device state.')}</p>"
    items = []
    for d in (report or {}).get("devices") or []:
        item = (
            f"<li><strong>{_e(d['id'])}</strong>: {_e(d['mode'])}, target {_e(_tenths(d['target_tenths_c']))} C "
            f"<small>(connected home bridge, observed {_e(d['observed_at'])})</small>"
        )
        if d["can_change"]:
            item += (
                "<form method='post' action='/house/preview'>"
                + _hidden(device=d["id"])
                + "<label>New target, C <input name='target' inputmode='decimal' maxlength='4' required></label> "
                "<button type='submit'>Preview change</button></form>"
            )
        else:
            item += "<p>This reading is old or not a heating mode, so it cannot be changed.</p>"
        items.append(item + "</li>")
    return head + (f"<ul>{''.join(items)}</ul>" if items else "<p>The bridge reports no thermostat.</p>")


def _schedule_section(status: dict[str, Any] | None, devices: dict[str, Any] | None) -> str:
    head = "<h2>Heating schedule</h2>"
    if status is None:
        return head + "<p role='alert'>The Core did not return the heating schedule, so it is not shown as stopped.</p>"
    state = str(status.get("state"))
    body = head + f"<p role='status'>{_e(_SCHEDULE_STATES.get(state, state))}</p>"
    if status.get("program_id"):
        saved = "".join(
            f"<li>{WEEKDAYS[slot['weekday'] - 1]} {slot['minute'] // 60:02d}:{slot['minute'] % 60:02d} "
            f"({_e(status.get('zone'))}), target {_e(_tenths(slot['target']))} C</li>"
            for slot in status.get("slots") or []
        )
        return (
            body
            + f"<ul>{saved}</ul>"
            + (
                f"<p>Device {_e(status.get('device'))}. Expires {_e(status.get('expires'))}. Last scheduled change: "
                f"{_e(str(status.get('last_result')).replace('_', ' '))}.</p>"
                "<form method='post' action='/house/stop'>" + _hidden(program_id=status["program_id"]) + "<button type='submit'>Stop schedule</button></form>"
            )
        )
    days = "".join(f"<option value='{number}'>{name}</option>" for number, name in enumerate(WEEKDAYS, 1))
    for d in (devices or {}).get("devices") or []:
        if not d["can_change"]:
            continue
        body += (
            f"<form method='post' action='/house/arm'><fieldset><legend>Schedule {_e(d['id'])} for 7 days</legend>"
            + _hidden(device=d["id"], version=d["version"])
            + f"<label>Day <select name='weekday'>{days}</select></label> <label>Time <input name='time' type='time' required></label> "
            f"<label>Time zone <input name='zone' maxlength='64' value='{HEATING_ZONE}' required></label> "
            "<label>Target, C (12.0 to 26.0) <input name='target' inputmode='decimal' maxlength='4' required></label> "
            "<button type='submit'>Start schedule</button></fieldset></form>"
        )
    return body


def house_page(
    link: Any, tariff: str = "", notice: str = "", extra: str = "", compare_tariff: str = "", energy_query: dict[str, list[str]] | None = None
) -> bytes:
    """The compact panel: energy, thermostat state and schedule, each from its own signed Core read."""
    title = "Home energy"
    if link is None:
        return _house_html(title, empty_state("The Core is not connected", "Start Atlas with the Core connection to use this.", "/home", "Back to home"))
    if energy_query is not None:
        # Use the actual submitted value, never a truncated or first-of-many tariff.
        submitted = [energy_query.get(key, []) for key in ("tariff", "compare")]
        tariff, compare_tariff = (values[0] if len(values) == 1 else "" for values in submitted)
    tariff = tariff.strip()
    if tariff and not _TARIFF.fullmatch(tariff):
        notice, tariff = "That tariff was not understood, so no cost is shown. Use a number such as 0.30.", ""
    compare_tariff = compare_tariff.strip()
    if compare_tariff and not _TARIFF.fullmatch(compare_tariff):
        notice, compare_tariff = "The second tariff was not understood, so no comparison is shown.", ""
    devices = link.fetch(DEVICES_PATH)
    room_port = getattr(link, "household", None)
    room_before = room_port("/v1/home/energy-rooms", None) if callable(room_port) else None
    energy_report, schedule = link.fetch(ENERGY_PATH), link.fetch(SCHEDULE_PATH)
    room_after = room_port("/v1/home/energy-rooms", None) if callable(room_port) else None
    room_map = (room_after or {}).get("result") if room_before == room_after else {"state": "unavailable", "reason": "changed", "assignments": []}
    energy = _energy_section(energy_report, tariff, compare_tariff)
    analysis_query = energy_query if energy_query is not None else {"tariff": [tariff], "compare": [compare_tariff]}
    analysis = atlas_energy_web.render(energy_report, analysis_query, schedule=schedule, room_map=room_map)
    context = (
        "<details class='card'><summary>Full report context (not the selected analysis)</summary>"
        "<p>Includes the bridge's full-window readings, comfort and completed whole-home day evidence.</p>"
        f"<div class='panels'>{energy}</div></details>"
    )
    rest = (_device_section(devices), _schedule_section(schedule, devices), _inventory_section(link.fetch(INVENTORY_PATH)))
    cards = "".join(f"<section class='card'>{part}</section>" for part in rest)
    return _house_html(
        title,
        f"{_status(notice)}{extra}<p class='pill-row'><a href='/household'>Rooms, shopping and projects</a></p>{analysis}{context}<div class='panels'>{cards}</div>",
    )


def _house_html(title: str, body: str) -> bytes:
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{title}</title><style>" + _CSS + "</style></head>"
        f"<body>{open_shell('house')}<h1>{title}</h1>{body}{close_shell()}</body></html>"
    )
    return html.encode("utf-8")


def _house_preview(form: dict[str, str], link: Any) -> bytes:
    """Read the device again and show the exact change. Nothing is sent to the bridge as a change here."""
    target = _to_tenths(form.get("target", ""))
    report = link.fetch(DEVICES_PATH) or {}
    live = next((d for d in report.get("devices") or [] if d["id"] == form.get("device") and d["can_change"]), None)
    if live is None or target is None or target == live["target_tenths_c"]:
        return house_page(link, notice="No preview: the device cannot be changed now, or the target is not a different temperature such as 21.5.")
    fields = _hidden(
        id=live["id"],
        version=live["version"],
        expected_tenths_c=live["target_tenths_c"],
        target_tenths_c=target,
        key="web-heat-" + secrets.token_urlsafe(24),
    )
    extra = (
        f"<section><h2>Preview</h2><p>{_e(live['id'])}: target {_tenths(live['target_tenths_c'])} C to <strong>{_tenths(target)} C</strong>. "
        f"Nothing has changed yet.</p><form method='post' action='/house/set'>{fields}<button type='submit'>Set this target</button></form></section>"
    )
    return house_page(link, extra=extra)


def _house_set(form: dict[str, str], link: Any) -> bytes:
    expected, target = form.get("expected_tenths_c", ""), form.get("target_tenths_c", "")
    if not (expected.isascii() and expected.isdigit() and target.isascii() and target.isdigit() and _DEVICE.fullmatch(form.get("id", ""))):
        return house_page(link, notice="Nothing was sent: the form was not complete.")
    payload = {"id": form["id"], "version": form.get("version", ""), "expected_tenths_c": int(expected), "target_tenths_c": int(target)}
    reply = link.heating_set(payload, form.get("key", ""))
    if reply is None or reply.get("status") == "outcome_unknown":
        return house_page(link, notice="The outcome is unknown. Check the device and the receipts on the Actions page before trying again.")
    action_id = str(reply.get("action_id") or "")
    if reply.get("status") != "done" or not _RECEIPT_ID.fullmatch(action_id):
        return house_page(link, notice=f"Not changed: {str(reply.get('code') or reply.get('status')).replace('_', ' ')}.")
    extra = (
        f"<section><p role='status'>Target set to {_tenths(int(target))} C. <a href='/actions?receipt={action_id}'>Receipt {action_id}</a></p>"
        f"<form method='post' action='/house/undo'>{_hidden(action_id=action_id)}<button type='submit'>Undo</button></form></section>"
    )
    return house_page(link, extra=extra)


def _house_arm(form: dict[str, str], link: Any) -> bytes:
    clock, target, weekday = _CLOCK.fullmatch(form.get("time", "")), _to_tenths(form.get("target", "")), form.get("weekday", "")
    reply = None
    if clock and target is not None and weekday in {str(number) for number in range(1, 8)}:
        slot = {"weekday": int(weekday), "minute": int(clock[1]) * 60 + int(clock[2]), "target": target}
        request = {"device": form.get("device", ""), "version": form.get("version", ""), "zone": form.get("zone", ""), "slots": [slot]}
        reply = link.post(SCHEDULE_PATH, request)
    if reply is None:
        return house_page(link, notice="The schedule was not started. Check the time, the target (12.0 to 26.0 C) and that the device reading is fresh.")
    return house_page(link, notice="Schedule started.")


def _house_room_map(form: dict[str, str], link: Any) -> bytes:
    revision = form.get("revision", "")
    if not revision.isascii() or not revision.isdecimal() or len(revision) > MAX_ROOM_REVISION_DIGITS or form.get("reviewed") != "yes":
        return house_page(link, notice="Review the current room assignment before saving.")
    reply = link.household(
        "/v1/home/energy-rooms",
        {
            "revision": int(revision),
            "review": form.get("review", ""),
            "op": form.get("op", ""),
            "device": form.get("device", ""),
            "room": form.get("room", ""),
            "reviewed": True,
        },
    )
    text = (
        "Room assignment saved. No device changed."
        if "result" in reply
        else "Room assignment not saved. Reopen this page and review the current meter and link."
    )
    return house_page(link, notice=text)


def _house_post(path: str, form: dict[str, str], link: Any) -> bytes:
    if path == "/house/room-map":
        return _house_room_map(form, link)
    if path == "/house/preview":
        return _house_preview(form, link)
    if path == "/house/set":
        return _house_set(form, link)
    if path == "/house/undo":
        reply = link.undo(form.get("action_id", ""))
        done = reply is not None and reply.get("status") == "done"
        return house_page(link, notice="Undone." if done else "Not undone. Check the device and the receipts on the Actions page.")
    if path == "/house/arm":
        return _house_arm(form, link)
    program = form.get("program_id", "")
    reply = link.post(SCHEDULE_STOP_PATH, {"program_id": program}) if _PROGRAM.fullmatch(program) else None
    return house_page(link, notice="Schedule stopped." if reply is not None else "The schedule was not stopped. Read this page again.")
