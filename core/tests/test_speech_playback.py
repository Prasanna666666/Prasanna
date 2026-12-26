"""UC-060 playback state and current answer binding using synthetic silent PCM only."""

from __future__ import annotations

import io
import threading
import wave

import pytest

from atlas_core.errors import CoreError
from atlas_core.speech_playback import PlaybackRequest, QualifiedVoice, SpeechAnswer, SpeechPlayback

OWNER, CONVERSATION, ANSWER = "local-owner", "conversation-123", "answer-123"
REQUEST = PlaybackRequest(CONVERSATION, ANSWER, "operation-123")
VOICE = QualifiedVoice("synthetic-offline-fixture", True, True, True)
TEXT = "This is a synthetic conversational answer."


def silent_fixture() -> bytes:
    """A few zero-valued synthetic PCM samples, not music or a live recording."""
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(8_000)
        writer.writeframes(b"\0\0" * 100)
    return output.getvalue()


class Renderer:
    def __init__(self):
        self.texts = []
        self.after = lambda: None
        self.raw = silent_fixture()
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.wait = False

    def render(self, text, stopped):
        self.texts.append(text)
        self.entered.set()
        if self.wait:
            assert self.resume.wait(2)
            self.after()
        return self.raw


class World:
    def __init__(self, voice=VOICE, renderer=True):
        self.allowed = True
        self.answer = SpeechAnswer(CONVERSATION, ANSWER, TEXT)
        self.looked = []
        self.renderer = Renderer() if renderer else None
        self.clock = 0.0
        self.playback = SpeechPlayback(self.renderer, voice, self.resolve, clock=lambda: self.clock)

    def resolve(self, owner, conversation, answer):
        self.looked.append((owner, conversation, answer))
        if not self.allowed or owner != OWNER or conversation != CONVERSATION or answer != ANSWER:
            return None
        return self.answer

    def prepare(self, request=REQUEST):
        return self.playback.prepare(OWNER, request, lambda: self.allowed)

    def stop(self, request=REQUEST):
        self.playback.stop(OWNER, request.operation_id, lambda: self.allowed)

    def status(self):
        return self.playback.status(OWNER, lambda: self.allowed)


def test_one_owner_selected_answer_gets_transient_pcm_and_text_context_remains():
    world = World()
    assert world.status() == "idle" and not world.renderer.texts
    clip = world.prepare()
    assert clip.content_type == "audio/wav" and clip.current() and world.status() == "ready"
    assert world.renderer.texts == [TEXT]
    assert set(world.looked) == {(OWNER, CONVERSATION, ANSWER)}
    assert world.answer == SpeechAnswer(CONVERSATION, ANSWER, TEXT)
    with wave.open(io.BytesIO(clip.audio), "rb") as reader:
        assert reader.readframes(100) == b"\0\0" * 100
    world.stop()
    assert world.status() == "idle" and not clip.current()
    assert world.answer.text == TEXT


@pytest.mark.parametrize(
    "voice,renderer",
    [
        (None, True),
        (VOICE, False),
        (QualifiedVoice("not-installed", False, True, True), True),
        (QualifiedVoice("not-on-device", True, False, True), True),
        (QualifiedVoice("not-offline", True, True, False), True),
    ],
)
def test_unqualified_or_missing_local_voice_is_unavailable_without_rendering_or_lookup(voice, renderer):
    world = World(voice, renderer)
    assert world.status() == "unavailable"
    with pytest.raises(CoreError, match="model_unavailable"):
        world.prepare()
    assert world.looked == [] and (world.renderer is None or world.renderer.texts == [])


def test_stop_during_preparation_discards_late_audio_and_keeps_answer_text():
    world = World()
    world.renderer.wait = True
    result = []

    def prepare():
        try:
            result.append(world.prepare())
        except CoreError as e:
            result.append(e.code)

    worker = threading.Thread(target=prepare)
    worker.start()
    assert world.renderer.entered.wait(1)
    assert world.status() == "preparing"
    world.stop()
    assert world.status() == "idle"
    world.renderer.resume.set()
    worker.join(2)
    assert result == ["task_cancelled"] and world.answer.text == TEXT


def test_new_explicit_playback_invalidates_old_clip_and_stopping_old_does_not_stop_new():
    world = World()
    a = world.prepare()
    newer = PlaybackRequest(CONVERSATION, ANSWER, "operation-456")
    b = world.prepare(newer)
    assert not a.current() and b.current()
    world.stop()
    assert b.current() and world.status() == "ready"
    world.stop(newer)
    assert not b.current() and world.status() == "idle"


def test_current_answer_change_or_owner_revocation_refuses_delivery():
    world = World()
    clip = world.prepare()
    world.answer = SpeechAnswer(CONVERSATION, ANSWER, "Corrected answer.")
    assert not clip.current()
    current = world.prepare(PlaybackRequest(CONVERSATION, ANSWER, "operation-456"))
    world.allowed = False
    assert not current.current()


def test_owner_can_cancel_a_request_before_preparation_arrives():
    world = World()
    world.stop()
    with pytest.raises(CoreError, match="task_cancelled"):
        world.prepare()
    assert not world.renderer.texts


def test_oversized_answer_or_wrong_conversation_is_not_rendered():
    world = World()
    with pytest.raises(CoreError, match="not_found"):
        world.prepare(PlaybackRequest("different-conversation", ANSWER, "operation-456"))
    world.answer = SpeechAnswer(CONVERSATION, ANSWER, "x" * 4001)
    with pytest.raises(CoreError, match="invalid_request"):
        world.prepare()
    assert not world.renderer.texts


def test_invalid_audio_leaves_idle_typed_fallback():
    world = World()
    world.renderer.raw = b"no audio"
    with pytest.raises(CoreError, match="model_unavailable"):
        world.prepare()
    assert world.status() == "idle" and world.answer.text == TEXT


def test_rendered_audio_has_an_expiry_and_is_not_replayed_automatically():
    world = World()
    clip = world.prepare()
    world.clock += 181
    assert world.status() == "idle" and not clip.current()


def test_unavailable_browser_control_does_not_offer_playback():
    from atlas_speech_playback_web import playback_controls

    unavailable = playback_controls(False, CONVERSATION, ANSWER)
    assert "unavailable" in unavailable and "Hear answer" not in unavailable
    html = playback_controls(True, CONVERSATION, ANSWER)
    assert "Hear answer" in html and "Stop playback" in html and "autoplay" not in html


# UC-060 renderer wiring: host-qualified profiles only; synthetic fake engines, no real speech output.
import atlas_speech_playback_web as playback_web  # noqa: E402

from atlas_core import speech_playback as sp  # noqa: E402


class FakeEngine:
    def __init__(self, raw=None, error=None):
        self.raw, self.error, self.texts = raw if raw is not None else silent_fixture(), error, []

    def render(self, text, stopped):
        self.texts.append(text)
        if self.error:
            raise self.error
        return self.raw


def _profile(platform="darwin", *, installed=True, on_device=True, offline=True, engine=None, probe=None):
    return sp.RendererProfile(
        "synthetic-engine",
        platform,
        probe or (lambda: installed),
        engine or FakeEngine(),
        on_device=on_device,
        verified_offline=offline,
    )


def _broken_probe():
    raise OSError("path detail /private/model")


def _resolver(answer=True):
    def resolve(owner, conversation, answer_id):
        if not answer or owner != OWNER or conversation != CONVERSATION or answer_id != ANSWER:
            return None
        return SpeechAnswer(CONVERSATION, ANSWER, TEXT)

    return resolve


def test_portable_and_linux_without_qualified_renderer_are_honestly_unavailable():
    engine = FakeEngine()
    for platform in ("linux", "win32", "darwin"):
        playback, reason = sp.qualify(sp.PROFILES, platform, _resolver())
        assert playback is None and reason == sp.UNAVAILABLE_REASON
    playback, reason = sp.qualify((_profile("linux", engine=engine),), "darwin", _resolver())
    assert playback is None and "no qualified offline" in reason and engine.texts == []


@pytest.mark.parametrize(
    "profile",
    [
        _profile(installed=False),
        _profile(on_device=False),
        _profile(offline=False),
        _profile(probe=_broken_probe),
        sp.RendererProfile("", "darwin", lambda: True, FakeEngine(), on_device=True, verified_offline=True),
    ],
)
def test_untrusted_or_uninstalled_profile_never_enables_playback(profile):
    playback, reason = sp.qualify((profile,), "darwin", _resolver())
    assert playback is None and reason == sp.UNAVAILABLE_REASON
    assert "/private/model" not in reason


def test_qualified_installed_offline_profile_prepares_only_the_selected_answer():
    engine = FakeEngine()
    playback, reason = sp.qualify((_profile(engine=engine),), "darwin", _resolver())
    assert reason == "" and playback is not None and playback.available
    clip = playback.prepare(OWNER, REQUEST, lambda: True)
    assert clip.audio.startswith(b"RIFF") and clip.current()
    assert engine.texts == [TEXT]
    assert playback.status(OWNER, lambda: True) == "ready"


def test_renderer_failure_is_typed_and_does_not_reveal_text():
    engine = FakeEngine(error=RuntimeError("secret answer text " + TEXT))
    playback, _ = sp.qualify((_profile(engine=engine),), "darwin", _resolver())
    with pytest.raises(CoreError) as error:
        playback.prepare(OWNER, REQUEST, lambda: True)
    assert error.value.code == "model_unavailable"
    assert playback.status(OWNER, lambda: True) == "idle"


def test_answer_not_current_is_refused_before_rendering():
    engine = FakeEngine()
    playback, _ = sp.qualify((_profile(engine=engine),), "darwin", _resolver(answer=False))
    with pytest.raises(CoreError) as error:
        playback.prepare(OWNER, REQUEST, lambda: True)
    assert error.value.code == "not_found" and engine.texts == []


def test_hear_control_is_disabled_without_qualified_renderer_and_enabled_with_one():
    answer = {"answer_id": ANSWER, "answer": TEXT}
    disabled = playback_web.answer_control(None, CONVERSATION, answer)
    assert "disabled" in disabled and "Local speech playback is unavailable" in disabled
    assert "/voice/playback" not in disabled and "atlas-playback" not in disabled
    playback, _ = sp.qualify((_profile(),), "darwin", _resolver())
    enabled = playback_web.answer_control(playback, CONVERSATION, answer)
    assert "atlas-playback" in enabled and "<button type='button' class='play-answer'>Hear answer</button>" in enabled


def test_no_playback_endpoint_work_without_renderer():
    status, body, _ = playback_web.prepare_response(None, {"conversation_id": CONVERSATION, "answer_id": ANSWER, "operation_id": "operation-123"})
    assert status == 503 and b"model_unavailable" in body
    status, body, _ = playback_web.stop_response(None, {"operation_id": "operation-123"})
    assert status == 200 and b"idle" in body
