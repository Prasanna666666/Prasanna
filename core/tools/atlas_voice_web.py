"""Voice input on the local website (UC-013, PRD-4-21): record or upload a WAV clip, see what was heard, then accept it or correct it.

The clip goes to SpeechInput, which uses the on-device recogniser (speech_mac.py on a Mac). Nothing is acted on until the owner accepts the text.
If no recogniser is available, the page says so and the owner types instead.
"""

from __future__ import annotations

import json
from html import escape
from typing import Any
from urllib.parse import urlencode

from atlas_mail_web import _page

from atlas_core.errors import CoreError
from atlas_core.speech import MAX_AUDIO_BYTES, SpeechInput

MAX_FORM_BYTES = 4096
HTTP_OK = 200


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def voice_page(speech: SpeechInput | None) -> bytes:
    if speech is None:
        body = "<p role='status'><mark>Voice input is not available on this computer. Type your request instead.</mark></p>"
    else:
        body = (
            "<p>Choose a WAV recording of up to 20 MB. It is read on this computer; the audio is deleted after it is read.</p>"
            "<input type='file' id='clip' accept='audio/wav,.wav' aria-label='Recording to read (WAV file)'> <button type='button' id='send'>Read the recording</button>"
            "<div id='draft' aria-live='polite'></div>"
            "<script>(function(){var b=document.getElementById('send'),d=document.getElementById('draft');"
            "function esc(s){return String(s).replace(/[&<>\"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c];});}"
            "b.onclick=function(){var f=document.getElementById('clip').files[0];if(!f){d.textContent='Choose a file first.';return;}"
            "fetch('/voice/listen',{method:'POST',headers:{'Content-Type':'audio/wav'},body:f}).then(function(r){return r.json().then(function(j){return [r.status,j];});})"
            ".then(function(x){var j=x[1];if(j.status!=='needs_review'){d.textContent=j.message||'Type your request instead.';return;}"
            "var needs=j.confirm&&j.confirm.length?'<p>Some words need checking before use.</p>':'';"
            "d.innerHTML='<p>I heard:</p><blockquote>'+esc(j.text)+'</blockquote>'+needs+"
            '\'<form method="post" action="/voice/review"><input type="hidden" name="draft_id" value="\'+esc(j.draft_id)+\'">\''
            '+(j.confirm&&j.confirm.length?\'<label><input type="checkbox" name="confirmed" value="1"> I have checked it</label> \':\'\')+'
            '\'<label>Correct it only if it is wrong <input name="text" maxlength="2000" size="60"></label> \'+'
            "'<button type=\"submit\">Use this request</button></form>';});};})();</script>"
        )
    return _page("Voice", body)


def listen(speech: SpeechInput | None, audio: bytes) -> tuple[int, dict[str, Any]]:
    """Read one clip. Returns (HTTP status, JSON). The audio is not kept after this call."""
    if not audio or len(audio) > MAX_AUDIO_BYTES:
        return 413, {"status": "type_instead", "code": "audio_too_long", "message": "The recording is empty or larger than 20 MB."}
    if speech is None:
        return 200, {
            "status": "type_instead",
            "code": "recogniser_unavailable",
            "message": "Voice input is not available on this computer. Type your request instead.",
        }
    answer = speech.listen(audio)
    del audio
    if answer.get("status") != "needs_review":
        answer["message"] = "I could not hear a request. Try again or type it instead."
    return 200, answer


def review(speech: SpeechInput | None, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The owner's accept or correction. Only this makes the text usable; a refused one keeps the draft."""
    if speech is None:
        return 409, {"status": "refused", "code": "recogniser_unavailable"}
    draft_id = form.get("draft_id", "")[:64]
    text = form.get("text")
    try:
        result = speech.review(draft_id, text[:2000] if text else None, confirmed=form.get("confirmed") == "1")
    except CoreError as error:
        code = str(error)
        return (404 if code == "not_found" else 409), {
            "status": "refused",
            "code": code if code in {"not_found", "conflict", "invalid_request"} else "conflict",
        }
    return 200, {"status": "accepted", **result}


def composer_location(text: str) -> str:
    """UC-013: the Home page with the accepted text in its editable question box, ready to send into normal chat."""
    return "/home?" + urlencode({"draft": text[:2000]})


def review_location(speech: SpeechInput | None, form: dict[str, str]) -> str | None:
    """UC-013: an accepted transcript goes to the Home composer, not to a raw JSON page. None when refused."""
    status, answer = review(speech, form)
    return composer_location(str(answer["text"])) if status == HTTP_OK else None


def read_json(payload: tuple[int, dict[str, Any]]) -> bytes:
    return json.dumps(payload[1]).encode("utf-8")
