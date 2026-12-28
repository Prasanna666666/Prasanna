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
from urllib.parse import urlencode

import atlas_energy_web
from atlas_core_link import draft_digest
from atlas_shell import WAYFINDER, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page
from atlas_style import field_error, field_error_attributes

from atlas_core.connectors import catalogue
from atlas_core.documents import source_id_for
from atlas_core.errors import CoreError
from atlas_core.purchase_compare import Option, compare, windows


def _e(value: object) -> str:
    return escape(str(value), quote=True)


HOME_CSS = """
/* The chat: one quiet column. The question is a green bubble; the answer is plain words beside the Atlas mark; the composer floats at the bottom. */
.content:has(.home){padding-top:0;padding-bottom:0;background:radial-gradient(60% 46% at 50% 0,color-mix(in srgb,var(--accent) 12%,transparent),transparent 100%) no-repeat;background-size:100% 100dvh;animation:none}
.home{position:relative;display:flex;flex-direction:column;width:100%;min-height:100dvh}
.home p{max-width:76ch}.home [hidden]{display:none!important}
.home .sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.home .page-head{position:fixed;top:24px;right:28px;z-index:4}
.home .page-head a.new{display:grid;place-items:center;width:46px;height:46px;border-radius:50%;background:var(--surface);color:var(--ink);box-shadow:var(--lift);transition:transform .2s}
.home .page-head a.new:hover{transform:scale(1.06);text-decoration:none}
.home .notice{margin:16px 0 0;padding:12px 18px;border-radius:18px;background:var(--accent-soft);color:var(--ink);font-size:.94rem}
.home .chat-log{flex:1;display:flex;flex-direction:column;gap:26px;padding:54px 0 34px}
@media (max-width:760px){.home:not(.fresh) .chat-log{padding-top:84px}}
.home.fresh .chat-log{flex:0 0 auto;margin-top:auto;padding:0 0 28px}
.home.fresh .composer{position:static;padding:0;background:none}
.home.fresh .suggestions{margin-bottom:auto;padding-bottom:12vh}
.home .hero{display:flex;flex-direction:column;align-items:center;gap:18px;text-align:center}
.home .hmark{width:62px;height:62px;padding:13px;border-radius:21px;background:linear-gradient(145deg,#14675c,#0f2b27);fill:#a2d8c8;box-shadow:0 18px 34px -16px rgba(20,103,92,.7);animation:float 6s ease-in-out infinite}
@keyframes float{50%{transform:translateY(-6px)}}
.home .greet{margin:0;font-size:clamp(2.4rem,6cqi,3.7rem);font-weight:700;letter-spacing:-.055em;line-height:1}
/* what is coming up: a quiet row, not a wall of buttons */
.home .suggestions{display:flex;justify-content:center;flex-wrap:wrap;gap:4px 34px;margin-top:26px}
.home .suggestions form{margin:0}
.home .sugg{position:relative;display:grid;gap:1px;min-height:0;padding:8px 4px 8px 20px;background:none;color:var(--ink);font-size:.98rem;font-weight:600;text-align:left}
.home .sugg::before{content:"";position:absolute;left:0;top:15px;width:9px;height:9px;border-radius:50%;background:currentColor}
.home .sugg small{color:var(--muted);font-weight:500}.home .sugg:hover{filter:none}.home .sugg:hover span{text-decoration:underline;text-underline-offset:4px}
/* turns */
.home .bubble.you{align-self:flex-end;max-width:min(82%,560px);margin:0;padding:13px 20px;border-radius:26px 26px 8px 26px;background:var(--brand-bubble);color:#fff;font-size:1.03rem;line-height:1.5;white-space:pre-wrap;transform-origin:bottom right}
.home{--brand-bubble:linear-gradient(140deg,#14675c,#0f4f46)}
.home .bubble.you.sent{animation:pop .38s cubic-bezier(.2,1.2,.3,1) both}@keyframes pop{from{opacity:0;transform:translateY(26px) scale(.94)}}
.home .answer,.home .found{position:relative;margin:0;padding-left:52px;min-height:36px}
.home .amark{position:absolute;left:0;top:0;width:36px;height:36px;padding:8px;border-radius:13px;background:var(--rail);fill:#a2d8c8}
.home .reply{margin:0;padding-top:4px;font-size:1.07rem;line-height:1.7;white-space:pre-wrap}
.home .stream::after{content:"";display:inline-block;width:9px;height:1.05em;margin-left:3px;border-radius:3px;background:var(--accent);vertical-align:-.16em;animation:blink 1s steps(2) infinite}@keyframes blink{50%{opacity:0}}
.home .stream+.typing{display:none}
.home .typing{display:inline-flex;align-items:center;gap:6px;height:36px}
.home .typing i{width:9px;height:9px;border-radius:50%;background:var(--accent);animation:typing 1.2s ease-in-out infinite}
.home .typing i:nth-of-type(2){animation-delay:.15s}.home .typing i:nth-of-type(3){animation-delay:.3s}
@keyframes typing{0%,60%,100%{opacity:.25;transform:none}30%{opacity:1;transform:translateY(-6px)}}
/* what is under an answer: quiet pills, opened by a tap */
.home .reply :is(p,ul,ol){margin:0 0 .7em}.home .reply :is(ul,ol){padding-left:1.3em;white-space:normal}.home .answer .reply li{font-size:inherit;margin:.25em 0}.home .reply.rich{white-space:normal}.home .reply>:last-child{margin-bottom:0}
.home .answer>details,.home .reply-details{display:inline-block;margin:14px 8px 0 0;vertical-align:top}
.home .answer>details[open],.home .reply-details[open]{display:block}
.home .chat-log details>summary{list-style:none;cursor:pointer;color:var(--muted);font-size:.86rem;font-weight:600}
.home .answer>details:not(.searched)>summary{display:inline-flex;padding:7px 15px;border-radius:99px;background:var(--surface);box-shadow:var(--lift);color:var(--ink)}
.home .chat-log summary::-webkit-details-marker{display:none}
.home .answer h2{margin:14px 0 6px;font-size:.92rem}.home .answer details h2:first-child{display:none}
.home .answer>:is(form,p:not(.reply)),.home .answer li{font-size:.92rem}
.home .chat-log button{min-height:36px;padding:6px 15px;border-radius:99px;background:var(--accent-soft);color:var(--ink);font-size:.87rem}
.home .citations,.home .results{display:grid;gap:10px;margin:12px 0 0;padding:0;list-style:none}
.home .citations li,.home .results li{display:grid;gap:3px;margin:0;padding:15px 18px;border-radius:20px;background:var(--surface);box-shadow:var(--lift);font-size:.95rem}
.home .results{grid-template-columns:repeat(auto-fill,minmax(min(100%,250px),1fr))}
.home .results .pill{display:flex;align-items:center;gap:7px;padding:0;background:none;color:var(--muted);font-size:.8rem;font-weight:600;text-transform:capitalize}
.home .results p{display:-webkit-box;margin:0;overflow:hidden;-webkit-box-orient:vertical;-webkit-line-clamp:3;color:var(--muted);font-size:.88rem;line-height:1.45}
.home .results small{display:none}.home .results strong{line-height:1.3}
.home .searched>.now{font-size:1rem;color:transparent!important;background:linear-gradient(90deg,var(--muted) 30%,var(--accent) 50%,var(--muted) 70%) 0/300% 100%!important;-webkit-background-clip:text!important;background-clip:text!important;animation:shine 1.8s linear infinite}@keyframes shine{from{background-position:100% 0}to{background-position:0 0}}
.home .stream{animation:none}.home .trail{display:grid;gap:9px;margin:12px 0 14px;padding:0;list-style:none;font-size:.92rem;color:var(--muted)}.home .trail li{position:relative;margin:0;padding-left:22px;animation:rise .3s both}.home .trail li::before{content:"";position:absolute;left:3px;top:.5em;width:8px;height:8px;border-radius:50%;background:currentColor;color:var(--accent)}.home .trail .doing{color:var(--ink)}.home .trail .doing::before{animation:beat 1.1s infinite}@keyframes rise{from{opacity:0;transform:translateY(6px)}}
.home .searched{display:block!important;margin:0 0 6px!important;padding-top:7px}.home .searched>summary{display:inline-flex!important;align-items:center;gap:6px;padding:0!important;background:none;box-shadow:none!important;color:var(--muted)!important;font-weight:500!important}.home .searched>summary::after{content:"";width:6px;height:6px;border:solid;border-width:0 1.6px 1.6px 0;transform:rotate(-45deg);transition:transform .2s}.home .searched[open]>summary::after{transform:rotate(45deg)}
.home .made{margin:12px 0 18px;padding:4px 18px 14px;border-left:2px solid var(--line);color:var(--muted);font-size:.88rem;overflow-wrap:anywhere}.home .made dl{display:grid;grid-template-columns:auto 1fr;gap:4px 16px}.home .made dd{margin:0}
.home .chips{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 0;padding:0;list-style:none}.home .chips li{display:contents;box-shadow:none}.home .chips details{margin:0}.home .chips details[open]{flex:1 1 100%;order:9}
.home .chips summary,.home .more-hits>summary{display:inline-flex;align-items:center;gap:8px;padding:7px 14px;border-radius:99px;background:var(--surface);box-shadow:var(--lift);color:var(--ink)!important}.home .chips summary::before,.home .results .pill::before{content:"";width:8px;height:8px;border-radius:50%;background:currentColor;color:var(--accent)}
.home [data-kind=finance]::before{color:#1f5fae!important}.home [data-kind=health]::before{color:#b3313f!important}.home [data-kind=travel]::before{color:#3d6a17!important}.home [data-kind=documents]::before{color:#5a4fb0!important}.home [data-kind=photos]::before{color:#a3276f!important}
.home .chips blockquote{margin:10px 0 0;padding:14px 18px;border-radius:18px;background:var(--surface);border:0;color:var(--ink);font-size:.94rem}.home .chips small{display:block;color:var(--muted)}
.home .more-hits{margin-top:10px}
/* the composer */
.home .composer{position:sticky;bottom:0;z-index:3;padding:14px 0 22px;background:linear-gradient(to top,var(--bg) 74%,transparent)}
.home .ask-card{display:flex;flex-direction:column;padding:9px;border-radius:33px;background:var(--surface);box-shadow:0 0 0 1px var(--line),0 22px 50px -22px rgba(15,43,39,.42);transition:box-shadow .25s}
.home .ask-card:focus-within{box-shadow:0 0 0 2px var(--accent),0 22px 50px -22px rgba(15,43,39,.42)}
.home .ask-card.drop{box-shadow:0 0 0 3px var(--accent)}
.home .ask-card>[role=alert]{order:-1;margin:6px 12px}
.home .bar{display:flex;align-items:center;gap:4px;margin:0;flex-wrap:nowrap}
.home .bar input[name=q]{flex:1 1 auto;min-width:0;min-height:50px;padding:0 8px;border:0;background:none;font-size:1.07rem}.home .bar input:focus-visible{outline:none}
.home .bar input::placeholder{color:var(--muted);opacity:1}
.home .bar :is(.round,.send){position:relative;flex:0 0 auto;display:grid;place-items:center;width:48px;height:48px;min-height:0;padding:0;margin:0;border-radius:50%;cursor:pointer;transition:transform .2s,background .2s,opacity .2s}
.home .bar .round{background:none;color:var(--muted)}.home .bar .round:hover{background:var(--surface-2);color:var(--ink);filter:none}
.home .bar .round svg{width:23px;height:23px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.home .bar .round input{position:absolute;inset:0;opacity:0;min-height:0;cursor:pointer;font-size:0}.home .bar .round:focus-within{outline:3px solid var(--focus)}
.home .bar .mic.on{background:#b3313f;color:#fff;animation:beat 1.3s ease-in-out infinite}@keyframes beat{50%{box-shadow:0 0 0 9px rgba(179,49,63,.2)}}
.home .bar .send{background:var(--accent);color:var(--accent-ink);font-size:0}.home .bar .send::before{content:"";position:absolute;inset:0;margin:auto;width:20px;height:20px;background:currentColor;clip-path:polygon(50% 4%,94% 48%,80% 62%,60% 42%,60% 98%,40% 98%,40% 42%,20% 62%,6% 48%)}
.home .bar .send:hover{transform:scale(1.06)}.home .bar .send:active{transform:scale(.94)}
.home.busy .bar .send::before{width:15px;height:15px;clip-path:none;border-radius:4px}
.home .heard{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:10px 14px}.home .heard button{min-height:34px;padding:4px 14px;border-radius:99px;font-size:.86rem}
.home .ask-foot{padding:0 18px;font-size:.84rem;color:var(--muted)}.home .composer-note{display:flex}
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
.home .attached{background:var(--surface-2);border-radius:24px}
@media (max-width:820px){
.content:has(.home){padding:0 18px}
.home .composer{bottom:0;padding-bottom:100px}.home.fresh .composer{padding:0}
.home .page-head{top:14px;right:14px}
.home .suggestions{flex-direction:column;align-items:flex-start;padding-left:14px}
.home.fresh .suggestions{padding-bottom:120px}
.home .answer,.home .found{padding-left:44px}.home .amark{width:32px;height:32px;padding:7px}
}
@media (prefers-reduced-motion:reduce){.home *{animation:none!important;transition:none!important}}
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
            "<span role='status'>Temporary chat on. "
            "<a href='/home?notice=Temporary+chat+ended.+Saved+facts+are+used+again.'>End</a></span>"
        )
    return hidden  # Home shows no visible conversation controls; the question still follows the shown conversation (hidden field)


def _group(title: str, body: str) -> str:
    return f"<h2>{title}</h2>{body}" if body else ""


def model_picker(state: dict[str, Any] | None, follow: str = "") -> str:
    """PRD-4-06: the model for the next question: Auto, or one eligible local model the Core reports. Only what the Core lists is offered; with no Core, nothing is offered.
    `follow` is the conversation the next question continues; it is sent back with the choice so the same conversation stays open."""
    if not isinstance(state, dict) or not isinstance(state.get("eligible"), list):
        return "<span class='lede'>Model: the Core is not connected.</span>"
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


# The chat in place. A question shows at once as a bubble, the composer glides to the bottom, and the reply grows word by word where it will stay
# (atlas_chat_web LIVE_SCRIPT). Everything is fetched from this server; without script the forms post as plain ones.
SEND_SCRIPT = r"""
(function(){
  document.documentElement.classList.add('live');
  var nonce=(document.currentScript||{}).nonce||'',calm=matchMedia('(prefers-reduced-motion: reduce)').matches;
  function home(){return document.querySelector('.home');}
  function field(){return document.querySelector('#home-ask input[name=q]');}
  function down(){window.scrollTo({top:document.documentElement.scrollHeight,behavior:calm?'auto':'smooth'});}
  function run(root){root.querySelectorAll('script').forEach(function(old){var s=document.createElement('script');s.nonce=nonce;s.textContent=old.textContent;old.replaceWith(s);});}
  function busy(){home().classList.toggle('busy',!!document.getElementById('answer-live'));var b=document.querySelector('.home .send');if(b)b.setAttribute('aria-label',home().classList.contains('busy')?'Stop':'Ask');}
  function put(html,typed){
    var doc=new DOMParser().parseFromString(html,'text/html'),next=doc.querySelector('.home'),now=home();if(!next||!now)throw new Error('no chat');
    now.className=next.className;
    ['.page-head','.notice','.suggestions'].forEach(function(name){var a=now.querySelector(name),b=next.querySelector(name);if(a&&b)a.replaceWith(b);else if(a)a.remove();else if(b){if(name==='.suggestions')now.querySelector('.composer').after(b);else now.prepend(b);}});
    now.querySelector('.chat-log').replaceWith(next.querySelector('.chat-log'));
    now.querySelector('.composer-note').replaceWith(next.querySelector('.composer-note'));
    var card=now.querySelector('.ask-card');card.querySelectorAll('.attached,[role=alert]').forEach(function(x){x.remove();});
    next.querySelectorAll('.ask-card>.attached,.ask-card>[role=alert]').forEach(function(x){card.append(x);});
    if(typed!==undefined)field().value=typed;else if(next.querySelector('.ask-card>.attached'))field().value=next.querySelector('#home-ask input[name=q]').value;
    run(now.querySelector('.chat-log'));busy();
  }
  function go(url,opt,typed){return fetch(url,Object.assign({credentials:'same-origin',cache:'no-store'},opt||{})).then(function(r){return r.text();}).then(function(html){put(html,typed);});}
  window.atlasSwap=function(url,quiet){
    var seen=(document.querySelector('#answer-live .stream')||{}).textContent;
    return go(url,null,field().value).then(function(){
      var all=document.querySelectorAll('.home .answer'),last=all[all.length-1];
      if(last&&!seen&&!calm)last.animate([{opacity:0,transform:'translateY(10px)'},{opacity:1,transform:'none'}],{duration:420,easing:'ease-out'});
      down();}).catch(function(){location.reload();});};
  function show(text){
    var h=home(),box=h.querySelector('.composer'),was=box.getBoundingClientRect().top,log=h.querySelector('.chat-log');
    if(h.classList.contains('fresh')){h.classList.remove('fresh');log.textContent='';var cards=h.querySelector('.suggestions');if(cards)cards.remove();}
    var bubble=document.createElement('p');bubble.className='bubble you sent';bubble.textContent=text;
    var wait=document.createElement('div');wait.className='answer draft';wait.innerHTML="<svg class='amark' viewBox='0 0 100 100' aria-hidden='true'>"+MARK+"</svg><details class='searched'><summary class='now' role='status'>Thinking</summary></details>";
    log.append(bubble,wait);h.classList.add('busy');
    var gap=was-box.getBoundingClientRect().top;
    if(!calm&&Math.abs(gap)>2)box.animate([{transform:'translateY('+gap+'px)'},{transform:'none'}],{duration:620,easing:'cubic-bezier(.2,.85,.2,1)'});
    down();
  }
  var MARK="@MARK@";
  document.addEventListener('submit',function(e){
    var f=e.target;if(!(f instanceof HTMLFormElement)||f.getAttribute('action')!=='/chat')return;
    e.preventDefault();e.stopPropagation();
    var live=document.getElementById('answer-live');
    if(live){var stop=live.querySelector("form[action='/chat/stop']");if(stop)fetch('/chat/stop',{method:'POST',body:new URLSearchParams(new FormData(stop))});return;}
    var data=new FormData(f),by=e.submitter,text;if(by&&by.name&&!data.has(by.name))data.append(by.name,by.value);
    text=String(data.get('q')||'').trim();if(!text){field().focus();return;}
    if(f.id!=='home-ask')new FormData(document.getElementById('home-ask')).forEach(function(v,k){if(k!=='q'&&!data.has(k))data.append(k,v);});
    field().value='';show(text);
    go('/chat',{method:'POST',body:new URLSearchParams(data)}).then(down).catch(function(){location.href='/home';});
  },true);
  /* + : one file on the question, read here and shown in the composer. */
  function attach(file){var data=new FormData(document.getElementById('home-ask'));data.set('attach',file);go('/attach',{method:'POST',body:data}).catch(function(){});}
  var pick=document.getElementById('attach-file');
  if(pick)pick.addEventListener('change',function(){if(pick.files.length)attach(pick.files[0]);pick.value='';});
  var card=document.querySelector('.ask-card');
  card.addEventListener('dragover',function(e){e.preventDefault();card.classList.add('drop');});card.addEventListener('dragleave',function(){card.classList.remove('drop');});
  card.addEventListener('drop',function(e){e.preventDefault();card.classList.remove('drop');if(e.dataTransfer.files.length)attach(e.dataTransfer.files[0]);});
  document.addEventListener('click',function(e){
    var b=e.target.closest(".attached button[formaction]");if(!b)return;e.preventDefault();e.stopPropagation();
    go(b.getAttribute('formaction'),{method:'POST',body:new URLSearchParams(new FormData(document.getElementById('home-ask')))}).catch(function(){});
  },true);
  /* Microphone: tap to talk, tap to stop. The words are read on this computer and land in the box for the owner to check; nothing is sent. */
  var mic=document.querySelector('.home .mic'),rec=null;
  function wav(parts,rate){var n=parts.reduce(function(t,p){return t+p.length;},0),v=new DataView(new ArrayBuffer(44+n*2)),at=44;function w(o,s){for(var i=0;i<s.length;i++)v.setUint8(o+i,s.charCodeAt(i));}
    w(0,'RIFF');v.setUint32(4,36+n*2,true);w(8,'WAVEfmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);v.setUint32(28,rate*2,true);v.setUint16(32,2,true);v.setUint16(34,16,true);w(36,'data');v.setUint32(40,n*2,true);
    parts.forEach(function(p){for(var i=0;i<p.length;i++,at+=2)v.setInt16(at,Math.max(-1,Math.min(1,p[i]))*32767,true);});return new Blob([v],{type:'audio/wav'});}
  function hush(){if(!rec)return null;var r=rec;rec=null;clearTimeout(r.timer);r.node.onaudioprocess=null;r.stream.getTracks().forEach(function(t){t.stop();});r.ctx.close();mic.classList.remove('on');return r;}
  function heard(){var r=hush();if(!r||!r.parts.length)return;
    fetch('/voice/listen',{method:'POST',headers:{'Content-Type':'audio/wav'},body:wav(r.parts,r.ctx.sampleRate)}).then(function(a){return a.json();}).then(function(j){
      if(j.status!=='needs_review'){field().placeholder=j.message||'Type instead';return;}
      if(j.confirm&&j.confirm.length)return check(j);use(j,false);}).catch(function(){field().placeholder='Voice did not work. Type instead.';});}
  function use(j,sure){var f=new URLSearchParams({draft_id:j.draft_id,text:j.text,edited:'0'});if(sure)f.set('confirmed','1');
    return fetch('/voice/review',{method:'POST',headers:{Accept:'application/json'},body:f}).then(function(r){return r.json();}).then(function(k){if(k.status!=='accepted')return;var q=field();q.value=(q.value?q.value.trimEnd()+' ':'')+k.text;q.dispatchEvent(new Event('input',{bubbles:true}));q.focus();});}
  /* Words the recogniser was unsure of are marked and need a tap before they go in the box. */
  function check(j){var row=document.createElement('div');row.className='heard';(j.segments||[]).forEach(function(w,i){var n=document.createElement((j.uncertain||[]).includes(i)?'mark':'span');n.textContent=w.text+' ';row.append(n);});
    [['Use',true],['Discard',false]].forEach(function(x){var b=document.createElement('button');b.type='button';b.textContent=x[0];b.onclick=function(){row.remove();if(x[1])use(j,true);else fetch('/voice/discard',{method:'POST',body:new URLSearchParams({draft_id:j.draft_id})});};row.append(b);});
    document.querySelector('.ask-card').prepend(row);}
  if(mic)mic.addEventListener('click',function(){
    if(rec)return heard();
    navigator.mediaDevices.getUserMedia({audio:true}).then(function(stream){var ctx=new AudioContext(),node=ctx.createScriptProcessor(4096,1,1),parts=[];ctx.createMediaStreamSource(stream).connect(node);node.connect(ctx.destination);
      node.onaudioprocess=function(e){parts.push(new Float32Array(e.inputBuffer.getChannelData(0)));};rec={stream:stream,ctx:ctx,node:node,parts:parts,timer:setTimeout(heard,60000)};mic.classList.add('on');}).catch(function(){});
  });
  window.addEventListener('pagehide',hush);
  busy();if(!home().classList.contains('fresh'))window.scrollTo(0,document.documentElement.scrollHeight);
})();
""".replace("@MARK@", WAYFINDER.replace('"', "'"))
DRAFT_SCRIPT = """
(function(){
  var q=document.querySelector("#home-ask input[name='q']"),timer=null,last=q?q.value:'';
  if(!q||!window.fetch)return;
  function keep(){
    if(q.value===last||document.querySelector("[name=temporary]:is([type=hidden],:checked)"))return;
    last=q.value;fetch('/home/draft',{method:'POST',body:new URLSearchParams({draft:q.value}),keepalive:true}).catch(function(){});
  }
  q.addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(keep,300);});
  window.addEventListener('pagehide',keep);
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


GREETINGS = ((5, "Good morning"), (12, "Good afternoon"), (18, "Good evening"), (22, "Good night"))


def _greeting(hour: int) -> str:
    """The time-of-day greeting, from the clock the Core runs on: morning from 05:00, afternoon 12:00, evening 18:00, night 22:00."""
    word = GREETINGS[-1][1] if hour < GREETINGS[0][0] else [w for start, w in GREETINGS if hour >= start][-1]
    return word


def _greeting_block() -> str:
    """The empty chat's greeting: the Atlas mark and the time-of-day word, centred above the composer."""
    mark = f"<svg class='hmark' viewBox='0 0 100 100' aria-hidden='true' focusable='false'>{WAYFINDER}</svg>"
    return f"<section class='hero'>{mark}<h2 class='greet'>{_greeting(datetime.now().hour)}</h2></section>"  # noqa: DTZ005 - the hour on this computer


MIC = (
    "<button type='button' class='round mic' aria-label='Dictate'><svg viewBox='0 0 24 24' aria-hidden='true' focusable='false'><rect x='9' y='3' width='6' height='12' rx='3'/>"
    "<path d='M5 11a7 7 0 0 0 14 0M12 18v3'/></svg></button>"
)  # shown only where this computer can read speech


def _next_up(link: Any) -> list[tuple[str, str, str, str]]:
    """(day, kind, words, question) of the next things in the owner's own data: planned bills and trips from today on, soonest first. Empty when there are none."""
    if link is None:
        return []
    today = date.today().isoformat()  # noqa: DTZ011 - the owner's own day on this computer
    rows = []
    for bill in (link.fetch("/v1/finance/summary") or {}).get("planned_bills") or []:
        sign = {"EUR": "€", "GBP": "£", "USD": "$"}.get(str(bill.get("currency")), f"{bill.get('currency')} ")
        rows.append(
            (
                str(bill.get("due_date")),
                "finance",
                f"{bill.get('description')} · {sign}{bill.get('amount')}",
                f"What do I know about {bill.get('description')}?",
            )
        )
    for trip in (link.fetch("/v1/records/travel") or {}).get("records") or []:
        fields = trip.get("fields") or {}
        rows.append((str(fields.get("starts") or trip.get("date"))[:10], "travel", str(trip.get("title")), f"Tell me about {trip.get('title')}"))
    ahead = sorted(row for row in rows if row[0] >= today)
    trips = [row for row in ahead if row[1] == "travel"][:1]
    return sorted([row for row in ahead if row[1] != "travel"][: 3 - len(trips)] + trips)


def _when(day: str) -> str:
    left = (date.fromisoformat(day) - date.today()).days  # noqa: DTZ011
    return {0: "Today", 1: "Tomorrow"}.get(left, f"In {left} days")


def _suggestions(link: Any) -> str:
    """What is coming up, from the owner's own data. A tap asks about it. Nothing is shown when nothing is coming up."""
    rows = "".join(
        f"<form method='post' action='/chat'><button type='submit' class='sugg' data-kind='{kind}' name='q' value='{_e(question)}'><small>{_when(day)}</small><span>{_e(words)}</span></button></form>"
        for day, kind, words, question in _next_up(link)
    )
    return f"<div class='suggestions'>{rows}</div>" if rows else ""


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
    alert = f"<div class='notice' role='status'>{_e(notice)}</div>" if notice else ""
    ask_note = field_error("ask-error", ask_error) if ask_error else ""
    ask_attrs = field_error_attributes("ask-error") if ask_error else ""
    # Home is the chat and nothing else. An empty chat shows the greeting and four suggestion cards, and the question box is the only input.
    # The answer, notices and errors appear when they exist. New chat is an icon with an accessible name, shown only while a conversation is open.
    fresh = not (core_html or attached)
    new = (
        (
            "<a class='new' href='/home?new=1' aria-label='New chat' title='New chat'>"
            "<svg viewBox='0 0 24 24' width='18' height='18' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' aria-hidden='true'><path d='M12 5v14M5 12h14'/></svg></a>"
        )
        if follow and not temporary
        else ""
    )
    page = (
        f"<div class='home{' fresh' if fresh else ''}'><h1 class='visually-hidden'>Chat</h1>"
        + (f"<header class='page-head'><nav aria-label='Conversation'>{new}</nav></header>" if new else "")
        + f"{alert}<div class='chat-log'>{_greeting_block() if fresh else core_html}</div><div class='composer'><div class='ask-card'>{ask_note}"
        "<form id='home-ask' class='bar' method='post' action='/chat' role='form' aria-label='Chat'>"
        "<label class='round plus' title='Add a file'><svg viewBox='0 0 24 24' aria-hidden='true' focusable='false'><path d='M12 5v14M5 12h14'/></svg><input type='file' id='attach-file' aria-label='Add a file'></label>"
        f"<input type='text' name='q' value='{_e(draft[:2000])}' aria-label='Ask a question' placeholder='Ask anything' autocomplete='off'{ask_attrs}>"
        f"{MIC if getattr(getattr(site, 'speech', None), 'available', False) else ''}"
        "<button type='submit' class='send' aria-label='Ask'>&#8593;</button></form>"
        f"{attached}</div>"
        f"<div class='ask-foot'><div class='composer-note'>{_conversation_controls(follow, temporary, tick_temporary)}</div></div></div>"
        + (_suggestions(getattr(site, "core_link", None)) if fresh else "")  # the empty state's cards sit below the composer, which is the centre of the screen
        + f"{panel}</div>"  # the answer's own follow-ups (public lookup on this answer, practice, index progress), shown under the answer without a box
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + HOME_CSS + "</style></head>"
        "<body>"
        + open_shell("home", quick_find=False)
        + page
        + close_shell(quick_find=False)
        + f"<script>{DRAFT_SCRIPT}</script><script>{SEND_SCRIPT}</script></body></html>"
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


ACTIVITY_CSS = """
@layer pages{
.activity-page{display:grid;grid-template-columns:minmax(0,1fr);gap:22px}.activity-page>section{min-width:0;overflow-wrap:anywhere}.activity-page>section{padding:24px;border-radius:28px;background:var(--surface);box-shadow:var(--lift)}.activity-page>section>h2{margin:0 0 14px;font-size:1.15rem}
.activity-page .wait{background:linear-gradient(140deg,#14675c,#0f3f38);color:#fff}
.activity-page .clear{display:grid;place-items:center;align-content:center;gap:20px;min-height:340px;background:radial-gradient(circle at 50% 42%,color-mix(in srgb,var(--accent) 20%,transparent),transparent 58%),var(--surface)}
.clear svg{width:128px;height:128px;fill:none;stroke:var(--accent);stroke-width:7;stroke-linecap:round;stroke-linejoin:round}.clear circle{opacity:.22}.clear path{stroke-dasharray:80;animation:draw .8s .15s ease-out both}@keyframes draw{from{stroke-dashoffset:80}to{stroke-dashoffset:0}}.activity-page .clear h2{margin:0;font-size:1.7rem;letter-spacing:-.04em}
.rare{display:flex;flex-wrap:wrap;align-items:flex-start;gap:8px 26px;font-size:.94rem}.rare details{margin:0}.rare details[open]{flex:1 1 100%;order:2}.rare summary,.rare>a{padding:8px 0;color:var(--muted);font-weight:600;cursor:pointer}
}
"""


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
        alert = f"<p class='said' role='status'>{_e(notice)}</p>" if notice else ""
        done = receipts.get("receipts") if receipts is not None else None
        waiting = "" if not approvals or "Nothing is waiting" in approvals else f"<section class='wait'><h2>Waiting for you</h2>{approvals}</section>"
        listing = f"<section><h2>Done</h2>{_receipt_rows(receipts or {})}</section>" if done else ""
        running = tasks if "task-card" in tasks or "<article" in tasks or "role='alert'" in tasks else ""
        quiet = (
            "<section class='clear' role='status'><svg viewBox='0 0 120 120' aria-hidden='true'><circle cx='60' cy='60' r='52'/><path d='m38 61 15 15 30-32'/></svg><h2>All clear</h2></section>"
            if not (waiting or listing or running)
            else ""
        )
        lost = "<p role='alert'>The Core did not return the action receipts.</p>" if receipts is None else ""
        # Looking up an old decision and changing many records at once are rare: each is its own view, never on the page itself.
        if bulk is not None:
            waiting, running, quiet, listing = "", "", "", f"<section><h2>Change many at once</h2>{_bulk_forms(bulk)}</section>"
        elif decisions:
            waiting, running, quiet, listing = "", "", "", f"<section><h2>Past decisions</h2>{decisions}</section>"
        body = f"{alert}{lost}{waiting}{running}{quiet}{listing}<div class='rare'><a href='/history'>Past chats</a><a href='/actions?view=decisions'>Past decisions</a></div>"
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Activity</title><style>" + _CSS + ACTIVITY_CSS + "</style></head>"
        f"<body>{open_shell('actions')}<h1>Activity</h1><div class='activity-page'>{body}</div>{close_shell()}</body></html>"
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
    said = ANSWER_WORDS.get(str(item.get("answer")), "unknown")
    about = [
        _day_words(str(item.get("created_at"))),
        *([] if item.get("answer") == "ready" else [said]),
        *([marks] if marks else []),
    ]  # an answered chat needs no word for it
    return (
        f"<li class='past'><a href='/home?task={_e(task_id)}'>{_e(item.get('question'))}<small>{_e(' · '.join(part for part in about if part))}</small></a>"
        f"<details><summary aria-label='Options for this chat'>···</summary><div>{pin}{archive}{delete}</div></details></li>"
    )


def _day_words(stamp: str) -> str:
    """ "28 December, 08:27" for a stored time, or the stored words when they are not a time."""
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp
    return f"{at.day} {at.strftime('%B')}, {at.strftime('%H:%M')}"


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
