"""Voice input on the local website (UC-013 and PRD-4-21 in docs/REQUIREMENTS.md). A fake on-device recogniser and synthetic audio bytes only."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_voice_web import listen, review, voice_page

from atlas_core.speech import SpeechInput


class FakeOnDevice:
    on_device = True

    def __init__(self, segments):
        self._segments = segments

    def transcribe(self, audio):
        return self._segments


AUDIO = b"RIFF synthetic wav bytes"


def speech_with(segments):
    return SpeechInput(FakeOnDevice(segments))


def test_without_a_recogniser_the_page_says_to_type_and_listen_says_type_instead():
    assert b"not available on this computer" in voice_page(None)
    status, answer = listen(None, AUDIO)
    assert status == 200 and answer["code"] == "recogniser_unavailable"


def test_the_page_pre_fills_no_correction_so_accepting_as_heard_is_not_a_correction():
    page = voice_page(speech_with([])).decode()
    assert "Correct it only if it is wrong" in page
    assert "value=\\\"'+esc(j.text)" not in page


def test_an_empty_or_oversized_clip_is_refused_before_reading():
    assert listen(speech_with([]), b"")[0] == 413
    assert listen(speech_with([]), b"x" * (20 * 1024 * 1024 + 1))[0] == 413


def test_a_heard_request_is_a_draft_that_is_not_usable_until_accepted():
    status, answer = listen(speech_with([{"text": "pay the bill", "confidence": 0.95}]), AUDIO)
    assert status == 200 and answer["status"] == "needs_review" and answer["text"] == "pay the bill"


def test_an_uncertain_number_must_be_confirmed_and_a_refused_acceptance_keeps_the_draft():
    speech = speech_with([{"text": "pay", "confidence": 0.95}, {"text": "250", "confidence": 0.4}])
    _, answer = listen(speech, AUDIO)
    draft = answer["draft_id"]
    refused_status, refused = review(speech, {"draft_id": draft})
    assert refused_status == 409 and refused["code"] == "conflict"
    assert speech.pending() == 1
    status, accepted = review(speech, {"draft_id": draft, "confirmed": "1"})
    assert status == 200 and accepted["source"] == "speech_reviewed" and accepted["text"] == "pay 250" and accepted["corrected"] is False
    assert speech.pending() == 0


def test_a_correction_is_used_only_when_the_owner_gives_one():
    speech = speech_with([{"text": "meet tuesday", "confidence": 0.9}])
    _, answer = listen(speech, AUDIO)
    status, accepted = review(speech, {"draft_id": answer["draft_id"], "text": "meet Thursday"})
    assert status == 200 and accepted["text"] == "meet Thursday" and accepted["corrected"] is True


def test_an_unknown_draft_is_not_found():
    status, answer = review(speech_with([]), {"draft_id": "unknown"})
    assert status == 404 and answer["code"] == "not_found"


def test_the_answer_is_json_with_no_audio_in_it():
    _, answer = listen(speech_with([{"text": "hello", "confidence": 0.9}]), AUDIO)
    text = json.dumps(answer)
    assert "RIFF" not in text and "synthetic" not in text


def test_identical_correction_does_not_remove_required_review():
    speech = speech_with([{"text": "pay", "confidence": 0.95}, {"text": "250", "confidence": 0.4}])
    _, heard = listen(speech, AUDIO)
    draft = heard["draft_id"]
    status, refused = review(speech, {"draft_id": draft, "edited": "1", "text": "pay   250"})
    assert status == 409 and refused["code"] == "conflict" and speech.pending() == 1
    status, refused = review(speech, {"draft_id": draft, "edited": "1", "text": ""})
    assert status == 409 and refused["code"] == "invalid_request" and speech.pending() == 1
    assert review(speech, {"draft_id": draft, "edited": "1", "text": "pay 205"})[1]["text"] == "pay 205"


def test_discards_and_expired_review_drafts_cannot_be_used():
    from atlas_voice_web import discard

    now = [0.0]
    speech = SpeechInput(FakeOnDevice([{"text": "synthetic request", "confidence": 0.95}]), clock=lambda: now[0])
    _, heard = listen(speech, AUDIO)
    assert discard(speech, {"draft_id": heard["draft_id"]}) == (200, {"status": "discarded"})
    assert review(speech, {"draft_id": heard["draft_id"]})[0] == 404
    _, heard = listen(speech, AUDIO)
    now[0] += 15 * 60
    assert speech.pending() == 0 and review(speech, {"draft_id": heard["draft_id"]})[0] == 404


def test_non_device_recogniser_has_no_capture_button():
    from atlas_voice_web import voice_panel

    class Cloud(FakeOnDevice):
        on_device = False

    assert "Start recording" not in voice_panel(SpeechInput(Cloud([])))
    assert "not available" in voice_panel(SpeechInput(Cloud([]))) or "unavailable" in voice_panel(SpeechInput(Cloud([])))
