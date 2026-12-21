"""PRD-4-21: speech uses an on-device recogniser, the owner reviews the transcript before it is used, and typing is always the fallback."""

from __future__ import annotations

import pytest

from atlas_core.errors import CoreError
from atlas_core.speech import MAX_AUDIO_BYTES, SpeechInput, typed, usable


class Local:
    on_device = True

    def __init__(self, segments=None, fail=False):
        self.segments = segments if segments is not None else [{"text": "when is the", "confidence": 0.95}, {"text": "dentist", "confidence": 0.4}]
        self.fail = fail
        self.heard = 0

    def transcribe(self, audio):
        self.heard += 1
        if self.fail:
            raise RuntimeError("secret detail from the engine")
        return self.segments


class Cloud(Local):
    on_device = False


AUDIO = b"\x00\x01" * 100


def test_a_transcript_is_a_draft_with_its_uncertain_words_marked():
    draft = SpeechInput(Local()).listen(AUDIO)
    assert draft["status"] == "needs_review" and draft["text"] == "when is the dentist" and draft["uncertain"] == [1]
    assert "audio" not in draft


def test_an_unreviewed_draft_is_never_acted_on():
    draft = SpeechInput(Local()).listen(AUDIO)
    with pytest.raises(CoreError) as caught:
        usable(draft)
    assert caught.value.code == "conflict"


def test_the_owner_accepts_or_corrects_and_only_then_it_is_usable():
    speech = SpeechInput(Local())
    first = speech.listen(AUDIO)
    accepted = speech.review(first["draft_id"])
    assert accepted == {"text": "when is the dentist", "source": "speech_reviewed", "corrected": False}
    assert usable(accepted) == "when is the dentist"
    second = speech.listen(AUDIO)
    fixed = speech.review(second["draft_id"], "when is the dental check-up")
    assert fixed["corrected"] is True and usable(fixed) == "when is the dental check-up"
    assert speech.pending() == 0


def test_a_draft_is_used_once_and_a_discarded_one_is_gone():
    speech = SpeechInput(Local())
    draft = speech.listen(AUDIO)
    speech.review(draft["draft_id"])
    with pytest.raises(CoreError):
        speech.review(draft["draft_id"])
    other = speech.listen(AUDIO)
    assert speech.discard(other["draft_id"]) and speech.pending() == 0


def test_a_recogniser_that_is_not_on_device_is_refused_and_never_hears_the_audio():
    cloud = Cloud()
    assert SpeechInput(cloud).listen(AUDIO) == {"status": "type_instead", "code": "not_on_device"}
    assert cloud.heard == 0


@pytest.mark.parametrize(
    ("speech", "audio", "code"),
    [
        (SpeechInput(None), AUDIO, "recogniser_unavailable"),
        (SpeechInput(Local(fail=True)), AUDIO, "recognition_failed"),
        (SpeechInput(Local(segments=[])), AUDIO, "nothing_heard"),
        (SpeechInput(Local()), b"", "no_audio"),
        (SpeechInput(Local()), b"x" * (MAX_AUDIO_BYTES + 1), "audio_too_long"),
    ],
)
def test_every_failure_falls_back_to_typing(speech, audio, code):
    out = speech.listen(audio)
    assert out == {"status": "type_instead", "code": code}


def test_typing_is_always_usable_and_checked():
    assert usable(typed("  what is due   this week ")) == "what is due this week"
    with pytest.raises(CoreError):
        typed("")
    with pytest.raises(CoreError):
        typed("x" * 2001)
