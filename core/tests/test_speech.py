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
    accepted = speech.review(first["draft_id"], confirmed=True)
    assert accepted == {"text": "when is the dentist", "source": "speech_reviewed", "corrected": False}
    assert usable(accepted) == "when is the dentist"
    second = speech.listen(AUDIO)
    fixed = speech.review(second["draft_id"], "when is the dental check-up")
    assert fixed["corrected"] is True and usable(fixed) == "when is the dental check-up"
    assert speech.pending() == 0


def test_a_draft_is_used_once_and_a_discarded_one_is_gone():
    speech = SpeechInput(Local())
    draft = speech.listen(AUDIO)
    speech.review(draft["draft_id"], confirmed=True)
    with pytest.raises(CoreError):
        speech.review(draft["draft_id"], confirmed=True)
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


def test_a_clear_transcript_is_accepted_in_one_step():
    speech = SpeechInput(Local(segments=[{"text": "remind me to call the plumber", "confidence": 0.93}]))
    draft = speech.listen(AUDIO)
    assert draft["uncertain"] == [] and draft["confirm"] == []
    assert speech.review(draft["draft_id"])["text"] == "remind me to call the plumber"


def test_a_slightly_unsure_ordinary_word_is_marked_but_needs_no_confirmation():
    speech = SpeechInput(Local(segments=[{"text": "call the", "confidence": 0.95}, {"text": "plumber", "confidence": 0.62}]))
    draft = speech.listen(AUDIO)
    assert draft["uncertain"] == [1] and draft["confirm"] == []
    assert speech.review(draft["draft_id"])["source"] == "speech_reviewed"


@pytest.mark.parametrize(
    "segment", [{"text": "pay 450 euro", "confidence": 0.66}, {"text": "on 12 March", "confidence": 0.6}, {"text": "Dana", "confidence": 0.3}]
)
def test_an_unsure_number_date_amount_or_guess_must_be_confirmed_or_corrected(segment):
    speech = SpeechInput(Local(segments=[{"text": "please", "confidence": 0.95}, segment]))
    draft = speech.listen(AUDIO)
    assert draft["confirm"] == [1]
    with pytest.raises(CoreError) as caught:
        speech.review(draft["draft_id"])
    assert caught.value.code == "conflict" and speech.pending() == 1  # the draft is kept for the owner to confirm or fix
    fixed = speech.review(draft["draft_id"], "please pay 405 euro")
    assert fixed["corrected"] is True and speech.pending() == 0


@pytest.mark.parametrize("correction", ["", "   ", "x" * 2001])
def test_a_refused_correction_keeps_the_draft_so_the_owner_can_try_again(correction):
    speech = SpeechInput(Local())
    draft = speech.listen(AUDIO)
    with pytest.raises(CoreError) as refused:
        speech.review(draft["draft_id"], correction)
    assert refused.value.code == "invalid_request"
    assert speech.pending() == 1
    fixed = speech.review(draft["draft_id"], "when is the dental check-up", confirmed=True)
    assert fixed["corrected"] is True and usable(fixed) == "when is the dental check-up"
    assert speech.pending() == 0
