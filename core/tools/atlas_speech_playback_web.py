"""UC-060 local playback controls embedded next to an ordinary Home answer.

Only a host-qualified installed offline voice enables the control. The owner
chooses playback, not a model or page. The local binary response is held as an
object URL only until playback ends or the owner stops it; the text remains.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from html import escape
from typing import Any

from atlas_core.errors import CoreError
from atlas_core.speech_playback import MAX_WAV_BYTES, AnswerResolver, PlaybackRequest, SpeechAnswer, SpeechPlayback

PLAY = "/voice/playback"
STOP = "/voice/playback/stop"
OWNER = "local-owner"  # the one owner of this website; the cookie and Host checks run before these handlers
_STATUS = {
    "invalid_request": 400,
    "forbidden": 403,
    "not_found": 404,
    "conflict": 409,
    "source_denied": 409,
    "task_cancelled": 409,
    "model_unavailable": 503,
}


def _json(status: int, body: dict) -> tuple[int, bytes, str]:
    return status, json.dumps(body).encode(), "application/json"


def prepare_response(playback: SpeechPlayback | None, form: dict[str, str]) -> tuple[int, bytes, str]:
    """Render the owner-selected current answer as a transient WAV, or refuse with a typed code. No renderer means no lookup."""
    if playback is None or not playback.available:
        return _json(503, {"status": "unavailable", "code": "model_unavailable"})
    request = PlaybackRequest(str(form.get("conversation_id", ""))[:64], str(form.get("answer_id", ""))[:64], str(form.get("operation_id", ""))[:64])
    try:
        clip = playback.prepare(OWNER, request, lambda: True)
        if not clip.current():
            raise CoreError("task_cancelled")
    except CoreError as error:
        return _json(_STATUS.get(error.code, 503), {"status": "refused", "code": error.code})
    return 200, clip.audio, "audio/wav"


def stop_response(playback: SpeechPlayback | None, form: dict[str, str]) -> tuple[int, bytes, str]:
    """Stop the selected playback only. Safe before preparation and when no renderer is qualified."""
    operation = str(form.get("operation_id", ""))[:64]
    if playback is None:
        return _json(200, {"status": "idle"})
    try:
        playback.stop(OWNER, operation, lambda: True)
    except CoreError as error:
        return _json(_STATUS.get(error.code, 400), {"status": "refused", "code": error.code})
    return _json(200, {"status": "stopped"})


def answer_resolver(link: Callable[[], Any]) -> AnswerResolver:
    """What a qualified renderer may read: the Core's current answer of that task, only while its identifier still matches (a changed, withdrawn
    or unverified answer has none). The conversation is the task."""

    def resolve(owner: str, conversation_id: str, answer_id: str) -> SpeechAnswer | None:
        core = link()
        answer = core.task(conversation_id, "answer") if owner == OWNER and core is not None else None
        if not answer or answer.get("answer_id") != answer_id:
            return None
        return SpeechAnswer(conversation_id, answer_id, str(answer.get("answer", "")))

    return resolve


def answer_control(playback: SpeechPlayback | None, task_id: str, answer: dict[str, Any]) -> str:
    """The Hear control of one answer on the page. Only a verified answer (one the Core gave an identifier) has one; without a qualified renderer
    it is shown disabled and says why."""
    answer_id = answer.get("answer_id")
    if not isinstance(answer_id, str):
        return ""
    if playback is not None and playback.available:
        return playback_controls(True, task_id, answer_id)
    return (
        "<p class='muted'><button type='button' class='play-answer' disabled>Hear answer</button> "
        "Local speech playback is unavailable on this computer. You can still read and type.</p>"
    )


def playback_controls(available: bool, conversation_id: str, answer_id: str) -> str:
    """The host supplies its current verified answer identifiers, never arbitrary text or a provider URL."""
    if not available:
        return "<p class='muted'>Local speech playback is unavailable on this computer. You can still read and type.</p>"
    return (
        f"<section class='card atlas-playback' aria-label='Hear this answer' data-conversation='{escape(conversation_id, quote=True)}' "
        f"data-answer='{escape(answer_id, quote=True)}' data-max-bytes='{MAX_WAV_BYTES}'>"
        "<button type='button' class='play-answer'>Hear answer</button>"
        "<button type='button' class='stop-answer' disabled>Stop playback</button>"
        "<p role='status' class='playback-status' aria-live='polite'>Text is always available.</p>"
        "<audio controls preload='none' hidden aria-label='Local spoken answer'></audio></section>"
        "<script>" + PLAYBACK_SCRIPT + "</script>"
    )


PLAYBACK_SCRIPT = r"""
(function () {
  'use strict';
  const panel = document.currentScript.previousElementSibling;
  if (!panel || !panel.classList.contains('atlas-playback')) return;
  const play = panel.querySelector('.play-answer'), stop = panel.querySelector('.stop-answer');
  const audio = panel.querySelector('audio'), status = panel.querySelector('.playback-status');
  const maxBytes = Number(panel.dataset.maxBytes);
  let generation = 0, operation = '', controller = null, objectUrl = null;
  let stopping = false;

  function say(text) { status.textContent = text; }
  function operationId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2,'0')).join('');
  }
  async function notifyStop(id) {
    if (!id) return;
    try {
      await fetch('/voice/playback/stop', {method:'POST',
        headers:{'Content-Type':'application/x-www-form-urlencoded'},credentials:'same-origin',keepalive:true,
        body:new URLSearchParams({operation_id:id})});
    } catch (_) {} // the sound on this device has already stopped, regardless of the backend
  }
  function clearSound() {
    stopping = true;
    audio.pause();
    audio.removeAttribute('src'); audio.load(); audio.hidden = true;
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
    stopping = false;
  }
  function halt(message) {
    generation++;
    const old = operation;
    operation = '';
    if (controller) controller.abort();
    controller = null;
    clearSound();
    if (window.__atlasActivePlayback === halt) window.__atlasActivePlayback = null;
    stop.disabled = true; play.disabled = false;
    say(message || 'Playback stopped. Your conversation is unchanged.');
    notifyStop(old);
  }
  async function hear() {
    if (operation) return;
    if (window.__atlasActivePlayback) window.__atlasActivePlayback('Playback interrupted by another answer.');
    let id;
    try { id = operationId(); } catch (_) { say('Local playback is unavailable in this browser. Read the answer instead.'); return; }
    const mine = ++generation;
    operation = id;
    window.__atlasActivePlayback = halt;
    controller = new AbortController();
    play.disabled = true; stop.disabled = false; say('Preparing local spoken answer…');
    try {
      const r = await fetch('/voice/playback',{method:'POST',
        headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'audio/wav'},
        body:new URLSearchParams({conversation_id:panel.dataset.conversation,answer_id:panel.dataset.answer,operation_id:id}),
        credentials:'same-origin',signal:controller.signal});
      if (mine !== generation) return;
      if (!r.ok || !(r.headers.get('Content-Type')||'').toLowerCase().startsWith('audio/wav')) {
        halt('Local speech playback is unavailable. The text is still available.'); return;
      }
      const blob = await r.blob();
      if (mine !== generation) return;
      if (!blob.size || blob.size > maxBytes) { halt('Local speech output is unavailable or too long. Read the answer instead.'); return; }
      objectUrl = URL.createObjectURL(blob);
      audio.src = objectUrl; audio.hidden = false;
      say('Local speech is ready. Press Play if the browser requires it.');
      try {
        await audio.play();
      } catch (_) {
        if (mine === generation) say('Audio is ready. Press Play on the local audio control, or keep reading.');
      }
    } catch (_) {
      if (mine === generation) halt('Local speech playback is unavailable. Read the answer instead.');
    }
  }
  play.addEventListener('click',hear);
  stop.addEventListener('click',()=>halt());
  audio.addEventListener('playing',()=>{if(operation) say('Playing locally. Stop at any time.');});
  audio.addEventListener('pause',()=>{if(operation && !stopping) say('Paused. Use Play or Stop, or continue reading.');});
  audio.addEventListener('ended',()=>{if(operation) halt('Playback complete. Your conversation is unchanged.');});
  audio.addEventListener('error',()=>{if(operation && !stopping) halt('Audio could not be played locally. Read the answer instead.');});
  window.addEventListener('pagehide',()=>{if(operation) halt();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&operation) halt();});
})();
"""
