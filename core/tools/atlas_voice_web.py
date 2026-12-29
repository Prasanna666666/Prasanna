"""Voice input on the local website (UC-013, PRD-4-21): record or upload a WAV clip, see what was heard, then accept it or correct it.

The clip goes to SpeechInput, which uses the on-device recogniser (speech_mac.py on a Mac). Nothing is acted on until the owner accepts the text.
If no recogniser is available, the page says so and the owner types instead.
"""

from __future__ import annotations

import json
from html import escape
from typing import Any
from urllib.parse import urlencode

from atlas_mail_connect_web import _page

from atlas_core.errors import CoreError
from atlas_core.speech import MAX_AUDIO_BYTES, MAX_TEXT_CHARS, SpeechInput

MAX_FORM_BYTES = 32768  # a correction of MAX_TEXT_CHARS characters, percent-encoded, is at most 24,000 bytes
HTTP_OK = 200


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def voice_page(speech: SpeechInput | None) -> bytes:
    """Render the voice input page, or a notice when voice is not available."""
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
            ".then(function(x){var j=x[1];if(j.status!=='needs_review'){d.textContent=j.message||'Type your request instead.';"
            "if(j.text){var q=document.createElement('blockquote');q.textContent=j.text;d.appendChild(q);}return;}"
            "var needs=j.confirm&&j.confirm.length?'<p>Some words need checking before use.</p>':'';"
            "d.innerHTML='<p>I heard:</p><blockquote>'+esc(j.text)+'</blockquote>'+needs+"
            '\'<form method="post" action="/voice/review"><input type="hidden" name="draft_id" value="\'+esc(j.draft_id)+\'">\''
            '+(j.confirm&&j.confirm.length?\'<label><input type="checkbox" name="confirmed" value="1"> I have checked it</label> \':\'\')+'
            f'\'<label>Correct it only if it is wrong (up to {MAX_TEXT_CHARS} characters) <input name="text" size="60"></label> \'+'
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
    if answer.get("code") == "transcript_too_long":
        answer["message"] = (
            f"What I heard is {len(answer['text'])} characters. The limit is {MAX_TEXT_CHARS}. Nothing was used. "
            "The full text is below: type a shorter request instead."
        )
    elif answer.get("status") != "needs_review":
        answer["message"] = "I could not hear a request. Try again or type it instead."
    return 200, answer


def review(speech: SpeechInput | None, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The owner's accept or correction. Only this makes the text usable; a refused one keeps the draft."""
    if speech is None:
        return 409, {"status": "refused", "code": "recogniser_unavailable"}
    draft_id = form.get("draft_id", "")[:64]
    text = form.get("text")
    correction = (text if text is not None else "") if form.get("edited") == "1" else (text or None)
    try:
        result = speech.review(draft_id, correction, confirmed=form.get("confirmed") == "1")
    except CoreError as error:
        code = str(error)
        refusal = {"status": "refused", "code": code if code in {"not_found", "conflict", "invalid_request"} else "conflict"}
        if text and len(" ".join(text.split())) > MAX_TEXT_CHARS:
            refusal["message"] = f"The correction is longer than {MAX_TEXT_CHARS} characters. Nothing was used. Go back and shorten it."
        elif code == "conflict":
            refusal["message"] = "Please check the marked words or correct the transcript before accepting."
        elif code == "invalid_request":
            refusal["message"] = "The edited transcript is empty or invalid. Nothing was used; edit it and try again."
        return (404 if code == "not_found" else 409), refusal
    return 200, {"status": "accepted", **result}


def composer_location(text: str) -> str:
    """UC-013: the Home page with the accepted text in its editable question box, ready to send into normal chat."""
    return "/home?" + urlencode({"draft": text})


def review_location(speech: SpeechInput | None, form: dict[str, str]) -> str | None:
    """UC-013: an accepted transcript goes to the Home composer, not to a raw JSON page. None when refused."""
    status, answer = review(speech, form)
    return composer_location(str(answer["text"])) if status == HTTP_OK else None


def read_json(payload: tuple[int, dict[str, Any]]) -> bytes:
    """Encode a JSON response payload as UTF-8 bytes."""
    return json.dumps(payload[1]).encode("utf-8")


def discard(speech: SpeechInput | None, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """Remove one local draft. Idempotent; no text is returned."""
    if speech is None:
        return 409, {"status": "refused", "code": "recogniser_unavailable"}
    speech.discard(form.get("draft_id", "")[:64])
    return HTTP_OK, {"status": "discarded"}


def voice_panel(speech: SpeechInput | None) -> str:
    """Contextual Home control; its accepted draft changes only the ordinary editable composer."""
    if speech is None or not speech.available:
        return "<p role='status'>Voice unavailable on this computer. Type instead.</p>"
    return (
        "<section class='card' id='atlas-voice' aria-label='Voice input'><h2>Voice</h2>"
        "<p>Microphone off until Start. Closing this panel discards any active recording. Audio is read locally; nothing is sent to chat.</p>"
        "<button type='button' id='v-start'>Start recording</button> <button type='button' id='v-stop' disabled>Stop and transcribe</button> "
        "<button type='button' id='v-cancel' disabled>Cancel</button> <button type='button' id='v-read' disabled>Read captured recording</button>"
        "<p role='status' id='v-status' aria-live='polite'></p><div id='v-review' hidden><p id='v-heard'></p>"
        "<label>Reviewed transcript <textarea id='v-text' maxlength='2000' rows='3'></textarea></label>"
        "<label id='v-confirm-line' hidden><input type='checkbox' id='v-confirm'>I checked the marked words</label>"
        "<button type='button' id='v-accept'>Add reviewed text to question</button> <button type='button' id='v-drop'>Discard transcript</button></div></section>"
        "<script>" + VOICE_PANEL_SCRIPT + "</script>"
    )


VOICE_PANEL_SCRIPT = r"""
(function () {
  'use strict';
  const p = document.getElementById('atlas-voice');
  if (!p) return;
  const el = id => p.querySelector('#v-' + id);
  const start = el('start'), stop = el('stop'), cancel = el('cancel'), read = el('read'), accept = el('accept');
  const outer = p.closest('details.voice-tools');
  const AC = window.AudioContext || window.webkitAudioContext;
  const supported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && AC);
  let state = 'idle', serial = 0, stream, ctx, source, proc, mute, timer;
  let frames = [], count = 0, rate = 0, cap = 0, clip = null, draft = '', original = '';

  function status(s) { el('status').textContent = s; }
  function set(s) {
    state = s;
    start.disabled = !supported || s !== 'idle';
    stop.disabled = s !== 'recording';
    cancel.disabled = !['permission', 'recording', 'captured', 'reading'].includes(s);
    read.disabled = s !== 'captured';
  }
  function release() {
    clearTimeout(timer);
    if (proc) proc.onaudioprocess = null;
    [source, proc, mute].forEach(n => { if (n) try { n.disconnect(); } catch (_) {} });
    source = proc = mute = null;
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null;
    if (ctx) try { ctx.close().catch(() => {}); } catch (_) {}
    ctx = null;
  }
  function wipe() { frames = []; count = 0; clip = null; }
  function cancelClip() {
    serial++; set('idle'); release(); wipe();
    status('Recording discarded. Microphone off.');
  }
  function wav() {
    const buf = new ArrayBuffer(44 + count * 2), v = new DataView(buf);
    const word = (n, s) => { for (let i = 0; i < s.length; i++) v.setUint8(n+i, s.charCodeAt(i)); };
    word(0, 'RIFF'); v.setUint32(4, buf.byteLength-8, true);
    word(8, 'WAVE'); word(12, 'fmt '); v.setUint32(16, 16, true);
    v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, rate, true); v.setUint32(28, rate*2, true);
    v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    word(36, 'data'); v.setUint32(40, count*2, true);
    let n = 44;
    for (const f of frames) for (const x of f) { v.setInt16(n, x, true); n += 2; }
    return new Blob([buf], {type:'audio/wav'});
  }
  function captured(explicit) {
    if (state !== 'recording') return;
    set('stopping'); release();
    if (!count) { wipe(); set('idle'); status('No recording. Type instead.'); return; }
    clip = wav(); frames = []; count = 0;
    if (explicit) transcribe();
    else { set('captured'); status('Limit reached. Microphone off; read or discard.'); }
  }
  async function begin() {
    if (!supported || state !== 'idle') return;
    const mine = ++serial; wipe(); set('permission'); status('Waiting for microphone permission…');
    try {
      const s = await navigator.mediaDevices.getUserMedia({audio:true, video:false});
      if (mine !== serial || state !== 'permission') { s.getTracks().forEach(t => t.stop()); return; }
      stream = s; ctx = new AC(); await ctx.resume();
      if (mine !== serial || state !== 'permission') return;
      rate = ctx.sampleRate;
      if (!ctx.createScriptProcessor || !Number.isFinite(rate) || rate <= 0) throw Error();
      cap = Math.min(Math.floor(rate*60), Math.floor((20971520-44)/2));
      source = ctx.createMediaStreamSource(stream); proc = ctx.createScriptProcessor(4096,1,1);
      mute = ctx.createGain(); mute.gain.value = 0;
      proc.onaudioprocess = e => {
        if (state !== 'recording') return;
        const f = e.inputBuffer.getChannelData(0), n = Math.min(f.length,cap-count), out = new Int16Array(n);
        for (let i=0;i<n;i++) { const x=Math.max(-1,Math.min(1,f[i]||0)); out[i]=Math.round(x*(x<0?32768:32767)); }
        frames.push(out); count += n;
        if (count >= cap) captured(false);
      };
      source.connect(proc); proc.connect(mute); mute.connect(ctx.destination);
      stream.getTracks().forEach(t => t.addEventListener('ended', () => { if (state === 'recording') captured(false); }, {once:true}));
      set('recording'); status('Recording. Stop or Cancel.'); timer=setTimeout(() => captured(false),60000);
    } catch (_) {
      if (mine === serial) { release(); wipe(); set('idle'); status('Microphone unavailable or denied. Type instead.'); }
    }
  }
  async function discardId(id) {
    if (!id) return;
    try {
      await fetch('/voice/discard',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({draft_id:id}),credentials:'same-origin',keepalive:true});
    } catch (_) {}
  }
  function clearDraft() {
    draft = original = ''; el('review').hidden = true; el('text').value = '';
    el('heard').replaceChildren(); el('confirm').checked = false; el('confirm-line').hidden = true;
  }
  async function transcribe() {
    if (!clip || clip.size > 20971520) return;
    const mine = ++serial; set('reading'); release(); status('Reading locally…');
    try {
      const r = await fetch('/voice/listen',{method:'POST',headers:{'Content-Type':'audio/wav'},body:clip,credentials:'same-origin'}), j = await r.json();
      if (mine !== serial) { if (j.draft_id) discardId(j.draft_id); return; }
      if (j.status !== 'needs_review') {
        set('idle'); status(j.message || 'Could not hear a request. Type instead.');
        if (j.text) { const q = document.createElement('blockquote'); q.textContent = j.text; el('status').appendChild(q); }
        return;
      }
      draft = j.draft_id; original = j.text; el('text').value = original; el('heard').replaceChildren();
      (j.segments||[]).forEach((w,i) => {
        if (i) el('heard').appendChild(document.createTextNode(' '));
        const n = document.createElement((j.uncertain||[]).includes(i)?'mark':'span');
        n.textContent = w.text; el('heard').appendChild(n);
      });
      el('confirm-line').hidden = !(j.confirm&&j.confirm.length);
      el('review').hidden = false; set('review'); status('Review before adding to chat.');
    } catch (_) {
      if (mine === serial) { set('idle'); status('Local recognition unavailable. Type instead.'); }
    } finally { if (mine === serial) wipe(); }
  }
  async function use() {
    if (state !== 'review') return;
    const q = document.querySelector('#home-ask input[name=q]'), text = el('text').value, edited = text !== original;
    if (!q || !text.trim() || text.length>2000 || ((q.value.trim()?q.value.trimEnd()+' ':'')+text.trim()).length>2000) {
      status('Question would be empty or too long; edit it first.'); return;
    }
    if (!el('confirm-line').hidden && !edited && !el('confirm').checked) { status('Check marked words or correct them first.'); return; }
    const before = q.value, was = q.readOnly, mine = serial; q.readOnly=true; accept.disabled=true;
    try {
      const f = new URLSearchParams({draft_id:draft,text,edited:edited?'1':'0'});
      if (el('confirm').checked) f.set('confirmed','1');
      const r = await fetch('/voice/review',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},body:f,credentials:'same-origin'}), j = await r.json();
      if (mine !== serial) return;
      if (j.status !== 'accepted') { status(j.message || 'Review not accepted.'); return; }
      const prefix = q.value.trim()?q.value.trimEnd()+' ':'';
      if (q.value !== before && (prefix+j.text).length>2000) {
        clearDraft(); set('idle'); status('Question changed; copy the accepted text yourself: '+j.text); return;
      }
      q.value = prefix+j.text; q.dispatchEvent(new Event('input',{bubbles:true}));
      clearDraft(); set('idle'); status('Reviewed voice added. Send when ready.'); q.focus();
    } catch (_) { status('Review unavailable. Question unchanged.'); }
    finally { q.readOnly=was; accept.disabled=false; }
  }
  start.onclick=begin; stop.onclick=()=>captured(true); cancel.onclick=cancelClip; read.onclick=transcribe; accept.onclick=use;
  el('drop').onclick=()=>{const id=draft;serial++;clearDraft();set('idle');discardId(id);status('Transcript closed.');};
  const recordingStates = ['permission','recording','captured','reading'];
  if (outer) outer.addEventListener('toggle',()=>{if(!outer.open&&recordingStates.includes(state))cancelClip();});
  window.addEventListener('pagehide',()=>{const id=draft;serial++;set('idle');release();wipe();clearDraft();discardId(id);status('Microphone off.');});
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&recordingStates.includes(state))cancelClip();});
  set('idle');
  if (!supported) status('Microphone unavailable in this browser; type instead.');
})();
"""
