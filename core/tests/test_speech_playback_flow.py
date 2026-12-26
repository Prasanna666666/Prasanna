"""UC-060 synthetic transcript-to-answer-to-playback flow and the local playback routes.

A fake on-device recogniser, a fake qualified renderer and synthetic silent PCM only. No real
speech recogniser, speaker, installed model or cloud audio is involved.
"""

from __future__ import annotations

import io
import wave

from atlas_speech_playback_web import prepare_response, stop_response
from atlas_voice_web import listen, review

from atlas_core.speech import SpeechInput
from atlas_core.speech_playback import PlaybackRequest, QualifiedVoice, SpeechAnswer, SpeechPlayback

OWNER = "local-owner"
CONVERSATION = "conversation-123"
VOICE = QualifiedVoice("synthetic-offline-fixture", True, True, True)
AUDIO = b"RIFF synthetic wav bytes"


class OnDevice:
    on_device = True

    def __init__(self, segments):
        self._segments = segments

    def transcribe(self, audio):
        return self._segments


class Renderer:
    def __init__(self):
        self.texts = []

    def render(self, text, stopped):
        self.texts.append(text)
        output = io.BytesIO()
        with wave.open(output, "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(8_000)
            writer.writeframes(b"\0\0" * 80)
        return output.getvalue()


class Conversation:
    """An in-memory owner conversation: the answers the playback resolver may read, and nothing else."""

    def __init__(self):
        self.messages = []

    def ask(self, text, answer_id):
        self.messages.append(("owner", text))
        self.messages.append(("assistant", answer_id, f"Synthetic answer to: {text}"))
        return answer_id

    def answer(self, answer_id):
        for message in self.messages:
            if message[0] == "assistant" and message[1] == answer_id:
                return message[2]
        return None

    def resolver(self, owner, conversation, answer_id):
        if owner != OWNER or conversation != CONVERSATION:
            return None
        text = self.answer(answer_id)
        return None if text is None else SpeechAnswer(CONVERSATION, answer_id, text)


def spoken_request(text):
    speech = SpeechInput(OnDevice([{"text": text, "confidence": 0.95}]))
    _, heard = listen(speech, AUDIO)
    status, accepted = review(speech, {"draft_id": heard["draft_id"]})
    assert status == 200
    return accepted["text"]


def form(answer_id, operation_id, conversation_id=CONVERSATION):
    return {"conversation_id": conversation_id, "answer_id": answer_id, "operation_id": operation_id}


def test_transcript_becomes_a_question_then_its_answer_is_played_and_stopped_without_losing_the_conversation():
    conversation = Conversation()
    question = spoken_request("when does the lease end")
    answer_id = conversation.ask(question, "answer-0001")
    before = list(conversation.messages)
    renderer = Renderer()
    playback = SpeechPlayback(renderer, VOICE, conversation.resolver)

    status, audio, kind = prepare_response(playback, form(answer_id, "operation-0001"))
    assert (status, kind) == (200, "audio/wav")
    assert renderer.texts == [f"Synthetic answer to: {question}"]
    with wave.open(io.BytesIO(audio), "rb") as reader:
        assert reader.getnframes() == 80

    assert stop_response(playback, {"operation_id": "operation-0001"})[0] == 200
    assert playback.status(OWNER, lambda: True) == "idle"
    assert conversation.messages == before  # playback does not write to the conversation
    assert conversation.answer(answer_id) == f"Synthetic answer to: {question}"  # typed fallback still reads the same answer


def test_a_newer_explicit_playback_refuses_the_older_clip_and_a_typed_follow_up_still_works():
    conversation = Conversation()
    first = conversation.ask(spoken_request("what is due this week"), "answer-0002")
    second = conversation.ask("typed follow up about the boiler", "answer-0003")
    playback = SpeechPlayback(Renderer(), VOICE, conversation.resolver)

    old = playback.prepare(OWNER, _request(first, "operation-0002"), lambda: True)
    assert prepare_response(playback, form(second, "operation-0003"))[0] == 200
    assert not old.current()
    assert conversation.answer(second) == "Synthetic answer to: typed follow up about the boiler"


def test_without_a_qualified_renderer_playback_is_refused_before_any_lookup():
    conversation = Conversation()
    answer_id = conversation.ask(spoken_request("is the car insured"), "answer-0004")
    looked = []

    def resolver(owner, conv, ans):
        looked.append(ans)
        return conversation.resolver(owner, conv, ans)

    for playback in (None, SpeechPlayback(None, VOICE, resolver), SpeechPlayback(Renderer(), None, resolver)):
        status, body, kind = prepare_response(playback, form(answer_id, "operation-0004"))
        assert (status, kind) == (503, "application/json")
        assert b"model_unavailable" in body and b"RIFF" not in body
    assert looked == []
    assert stop_response(None, {"operation_id": "operation-0004"})[0] == 200


def test_malformed_or_foreign_requests_are_refused_and_nothing_is_rendered():
    conversation = Conversation()
    answer_id = conversation.ask("a typed question", "answer-0005")
    renderer = Renderer()
    playback = SpeechPlayback(renderer, VOICE, conversation.resolver)

    assert prepare_response(playback, form("bad id!", "operation-0005"))[0] == 400
    assert prepare_response(playback, form(answer_id, "operation-0005", "other-conversation"))[0] == 404
    assert prepare_response(playback, form(answer_id, ""))[0] == 400
    assert renderer.texts == []


def test_a_stop_for_an_unknown_operation_is_harmless_and_refuses_nothing_else():
    conversation = Conversation()
    answer_id = conversation.ask("a typed question", "answer-0006")
    playback = SpeechPlayback(Renderer(), VOICE, conversation.resolver)
    clip = playback.prepare(OWNER, _request(answer_id, "operation-0006"), lambda: True)
    assert stop_response(playback, {"operation_id": "operation-9999"})[0] == 200
    assert clip.current()


def _request(answer_id, operation_id):
    return PlaybackRequest(CONVERSATION, answer_id, operation_id)
