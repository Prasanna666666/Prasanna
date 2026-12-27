"""UC-060: local, owner-initiated playback of one current assistant response.

The host must inject its qualified installed offline speech renderer and an
owner-scoped resolver for exactly the selected response. No renderer is enabled
here. Generated audio is a transient bounded PCM WAV, never saved to conversation
history, speech input, memory or another destination.
"""

from __future__ import annotations

import io
import re
import threading
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from struct import error as StructError
from time import monotonic
from typing import Protocol

from .errors import CoreError

MAX_SPOKEN_CHARS = 4_000
MAX_WAV_BYTES = 20 * 1024 * 1024
MAX_SPOKEN_SECONDS = 120
_MIN_RATE, _MAX_RATE = 8_000, 192_000
_WAV_HEADER_BYTES, _PCM_SAMPLE_WIDTH = 44, 2
_MAX_CANCELLED = 64
_MAX_ACTIVE = 8
_CANCEL_SECONDS = 180
_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")


@dataclass(frozen=True)
class QualifiedVoice:
    """Trusted host qualification of an installed renderer, not data accepted from a request."""

    voice_id: str
    installed: bool
    on_device: bool
    verified_offline: bool

    @property
    def available(self) -> bool:
        """Return whether a voice is installed, on the device and verified, so that playback can run."""
        return bool(self.voice_id) and self.installed is True and self.on_device is True and self.verified_offline is True


class LocalSpeechRenderer(Protocol):
    """The interface for rendering text to speech audio on the device."""

    def render(self, text: str, stopped: Callable[[], bool]) -> bytes:
        """Render only the supplied answer as local PCM WAV; stop promptly when requested."""
        ...


@dataclass(frozen=True)
class SpeechAnswer:
    """An answer to be spoken: its conversation identifier, its answer identifier and its text."""

    conversation_id: str
    answer_id: str
    text: str


@dataclass(frozen=True)
class PlaybackRequest:
    """A request to play an answer: its conversation, answer and operation identifiers."""

    conversation_id: str
    answer_id: str
    operation_id: str


@dataclass(frozen=True)
class SpeechClip:
    """A rendered speech clip: its operation identifier, its audio and a check that it is still current."""

    operation_id: str
    audio: bytes = field(repr=False)
    current: Callable[[], bool] = field(repr=False)
    content_type: str = "audio/wav"


@dataclass
class _Run:
    request: PlaybackRequest
    answer_sha256: str
    expires: float
    stopped: threading.Event = field(default_factory=threading.Event)
    ready: bool = False


AnswerResolver = Callable[[str, str, str], SpeechAnswer | None]


def _identifier(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _check_request(request: PlaybackRequest) -> None:
    if not all(_identifier(value) for value in (request.conversation_id, request.answer_id, request.operation_id)):
        raise CoreError("invalid_request")


def _text(answer: SpeechAnswer) -> str:
    text = answer.text
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_SPOKEN_CHARS:
        raise CoreError("invalid_request")
    if any(not c.isprintable() and c not in "\r\n\t" for c in text):
        raise CoreError("invalid_request")
    return text


def _pcm_wave(raw: bytes) -> bytes:
    """Validate a renderer's bounded uncompressed waveform and emit PCM only, omitting metadata."""
    if not isinstance(raw, bytes) or not _WAV_HEADER_BYTES <= len(raw) <= MAX_WAV_BYTES:
        raise CoreError("model_unavailable")
    try:
        with wave.open(io.BytesIO(raw), "rb") as reader:
            channels, width, rate, count = reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getnframes()
            if (
                reader.getcomptype() != "NONE"
                or channels not in (1, 2)
                or width != _PCM_SAMPLE_WIDTH
                or not _MIN_RATE <= rate <= _MAX_RATE
                or not 0 < count <= rate * MAX_SPOKEN_SECONDS
                or count * width * channels > MAX_WAV_BYTES - _WAV_HEADER_BYTES
            ):
                raise CoreError("model_unavailable")
            audio = reader.readframes(count)
            if len(audio) != count * width * channels:
                raise CoreError("model_unavailable")
        output = io.BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setnchannels(channels)
            writer.setsampwidth(width)
            writer.setframerate(rate)
            writer.writeframes(audio)
        return output.getvalue()
    except (wave.Error, EOFError, ValueError, OSError, StructError):
        raise CoreError("model_unavailable") from None


class SpeechPlayback:
    """One current explicit playback per owner/host, no network or data-writing port."""

    def __init__(
        self,
        renderer: LocalSpeechRenderer | None,
        voice: QualifiedVoice | None,
        resolve_answer: AnswerResolver,
        *,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._renderer, self._voice, self._resolve, self._clock = renderer, voice, resolve_answer, clock
        self._active: dict[str, _Run] = {}
        # A stop can reach the local service before its matching prepare request.
        self._cancelled: dict[tuple[str, str], float] = {}
        self._lock = threading.RLock()

    @property
    def available(self) -> bool:
        """Return whether speech playback is available, which needs both a renderer and an available voice."""
        return self._renderer is not None and self._voice is not None and self._voice.available

    def _expire_cancelled(self) -> None:
        now = self._clock()
        for key, expires in tuple(self._cancelled.items()):
            if expires <= now:
                del self._cancelled[key]

    def _mark_cancelled(self, owner: str, operation_id: str) -> None:
        self._expire_cancelled()
        while len(self._cancelled) >= _MAX_CANCELLED:
            self._cancelled.pop(next(iter(self._cancelled)))
        self._cancelled[owner, operation_id] = self._clock() + _CANCEL_SECONDS

    def _expire_active(self) -> None:
        now = self._clock()
        for owner, run in tuple(self._active.items()):
            if run.expires <= now:
                run.stopped.set()
                del self._active[owner]

    def status(self, owner: str, owner_current: Callable[[], bool]) -> str:
        """Ready means bytes prepared, not that a device is playing them."""
        if not owner_current():
            raise CoreError("forbidden")
        if not self.available:
            return "unavailable"
        with self._lock:
            self._expire_active()
            run = self._active.get(owner)
            if run is None or run.stopped.is_set():
                return "idle"
        if not self._live(owner, run, owner_current):
            self._drop_failed(owner, run)
            return "idle"
        return "ready" if run.ready else "preparing"

    def stop(self, owner: str, operation_id: str, owner_current: Callable[[], bool]) -> None:
        """Stop the selected playback only, safe even if dispatched before preparation."""
        if not owner_current():
            raise CoreError("forbidden")
        if not _identifier(operation_id):
            raise CoreError("invalid_request")
        with self._lock:
            self._expire_active()
            self._mark_cancelled(owner, operation_id)
            active = self._active.get(owner)
            if active is not None and active.request.operation_id == operation_id:
                active.stopped.set()
                del self._active[owner]

    def _live(self, owner: str, run: _Run, owner_current: Callable[[], bool], *, compare: bool = True) -> bool:
        if not owner_current() or run.stopped.is_set() or not self.available:
            return False
        with self._lock:
            self._expire_active()
            if self._active.get(owner) is not run:
                return False
        if compare:
            try:
                answer = self._resolve(owner, run.request.conversation_id, run.request.answer_id)
                if answer is None or (answer.conversation_id, answer.answer_id) != (run.request.conversation_id, run.request.answer_id):
                    return False
                if sha256(_text(answer).encode()).hexdigest() != run.answer_sha256:
                    return False
            except CoreError:
                return False
        with self._lock:
            return owner_current() and self._active.get(owner) is run and not run.stopped.is_set()

    def _begin(self, owner: str, request: PlaybackRequest, owner_current: Callable[[], bool]) -> tuple[_Run, str]:
        if not owner_current():
            raise CoreError("forbidden")
        if not self.available:
            raise CoreError("model_unavailable")
        _check_request(request)
        answer = self._resolve(owner, request.conversation_id, request.answer_id)
        if answer is None or (answer.conversation_id, answer.answer_id) != (request.conversation_id, request.answer_id):
            raise CoreError("not_found")
        text = _text(answer)
        if not owner_current():
            raise CoreError("forbidden")
        with self._lock:
            self._expire_cancelled()
            self._expire_active()
            if (owner, request.operation_id) in self._cancelled:
                raise CoreError("task_cancelled")
            active = self._active.get(owner)
            if active is not None:
                if active.request.operation_id == request.operation_id:
                    raise CoreError("conflict")
                active.stopped.set()  # a new explicit owner playback replaces the previous one
            if active is None and len(self._active) >= _MAX_ACTIVE:
                raise CoreError("conflict")
            run = _Run(request, sha256(text.encode()).hexdigest(), self._clock() + _CANCEL_SECONDS)
            self._active[owner] = run
            return run, text

    def _drop_failed(self, owner: str, run: _Run) -> None:
        with self._lock:
            if self._active.get(owner) is run:
                del self._active[owner]
            run.stopped.set()

    def prepare(self, owner: str, request: PlaybackRequest, owner_current: Callable[[], bool]) -> SpeechClip:
        """Render the one selected current response; service must check clip.current immediately before delivery."""
        run, text = self._begin(owner, request, owner_current)

        def current() -> bool:
            return self._live(owner, run, owner_current)

        try:
            if not current():
                raise CoreError("source_denied")
            renderer = self._renderer
            if renderer is None:
                raise CoreError("model_unavailable")
            try:
                raw = renderer.render(text, lambda: not self._live(owner, run, owner_current, compare=False))
            except Exception:  # noqa: BLE001 - local renderer failure must not reveal content or switch to another renderer
                if run.stopped.is_set():
                    raise CoreError("task_cancelled") from None
                if not current():
                    raise CoreError("source_denied") from None
                raise CoreError("model_unavailable") from None
            if not current():
                raise CoreError("task_cancelled" if run.stopped.is_set() else "source_denied")
            audio = _pcm_wave(raw)
            if not current():
                raise CoreError("task_cancelled" if run.stopped.is_set() else "source_denied")
            with self._lock:
                if self._active.get(owner) is not run or run.stopped.is_set():
                    raise CoreError("task_cancelled")
                run.ready = True
            return SpeechClip(request.operation_id, audio, current)
        except CoreError:
            self._drop_failed(owner, run)
            raise


@dataclass(frozen=True)
class RendererProfile:
    """A host-registered offline engine. Only profiles the host itself lists are ever considered; nothing from a request is."""

    engine_id: str
    platform: str  # "darwin", "linux", "win32" ...: the platform it is qualified for
    probe: Callable[[], bool] = field(repr=False)  # local check that the engine is installed; an error counts as not installed
    renderer: LocalSpeechRenderer = field(repr=False)
    on_device: bool = False
    verified_offline: bool = False


UNAVAILABLE_REASON = "Local speech playback is unavailable: no qualified offline speech renderer is installed on this computer."

# The host's qualified engines. None is shipped or qualified for Linux or other portable platforms yet, so those
# platforms report UNAVAILABLE_REASON and never enable Hear. Adding an entry is a qualification decision, not a code default.
PROFILES: tuple[RendererProfile, ...] = ()


def _installed(profile: RendererProfile) -> bool:
    try:
        return profile.probe() is True
    except Exception:  # noqa: BLE001 - a broken probe means the engine is not installed, and its details stay private
        return False


def qualify(
    profiles: tuple[RendererProfile, ...],
    platform: str,
    resolve_answer: AnswerResolver,
    *,
    clock: Callable[[], float] = monotonic,
) -> tuple[SpeechPlayback | None, str]:
    """Return a SpeechPlayback for the first host-trusted installed offline profile on this platform, else (None, reason).

    The reason is for the disclosure line on the page; it never names a model file or path.
    """
    for profile in profiles:
        if profile.platform != platform or not profile.engine_id:
            continue
        voice = QualifiedVoice(profile.engine_id, _installed(profile), profile.on_device, profile.verified_offline)
        if voice.available:
            return SpeechPlayback(profile.renderer, voice, resolve_answer, clock=clock), ""
    return None, UNAVAILABLE_REASON
