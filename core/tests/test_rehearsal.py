"""UC-064: owner-requested, local, bounded interactive rehearsal. All context is synthetic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from atlas_core.errors import CoreError
from atlas_core.evidence import StoredSource
from atlas_core.gate import ModelAnswer, ModelContext, ModelUnavailable
from atlas_core.mlx_runtime import build_prompt
from atlas_core.policy import PURPOSE, InMemoryGrants, PolicyEngine
from atlas_core.rehearsal import MAX_MODEL_CALLS, MAX_ROUNDS, PracticeCoach, PracticeEvidence, PracticeSetup, _cited, _evidence_notes

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
CV = StoredSource("picked-cv", "documents", "Built a synthetic garden sensor simulator.", title="Reviewed CV excerpt")
UNSELECTED = StoredSource("unselected", "documents", "Entire unrelated private record.", title="Not selected")
AGREEMENT = StoredSource("picked-quote", "documents", "Synthetic quote includes delivery, excludes assembly.", title="Selected quote")
SECRET = StoredSource("not-permitted", "mail", "Unselected private message.")


class Store:
    def __init__(self):
        self.items = {s.source_id: s for s in (CV, UNSELECTED, AGREEMENT, SECRET)}
        self.reads = []

    def get(self, source_id):
        self.reads.append(source_id)
        return self.items.get(source_id)


def ref(source):
    return {
        "source_id": source.source_id,
        "source_type": source.source_type,
        "version_sha256": source.version_sha256,
        "locator": {"kind": "span_only"},
        "span": {"start": 0, "end": len(source.text)},
    }


class ScriptedLocalModel:
    """A test double at the real existing model gate, varied by the actual recent turn and owner adjustment."""

    def __init__(self):
        self.calls: list[ModelContext] = []
        self.after = lambda: None
        self.fail = False
        self.bad_citation = False
        self.no_citation = False
        self.invalid_output = False

    def generate(self, context):
        self.calls.append(context)
        if self.fail:
            raise ModelUnavailable("busy")
        if self.invalid_output:
            return ModelAnswer("No structured response")
        adjustment = context.turns[-1][0] if context.turns else ""
        if "challenge" in adjustment:
            question = "Which measurable result can you defend under a challenge?"
            feedback = "Use a specific example and explain your role."
        elif "budget" in adjustment:
            question = "Which part of the budget would you revise?"
            feedback = "Ask for an itemised price before negotiating."
        elif "difficult conversation" in context.question:
            question = "How might you clarify what the quote includes?"
            feedback = ""
        elif "interview" in context.question:
            question = "Tell me about a project you enjoyed."
            feedback = ""
        else:
            question = "What would be a fair compromise?"
            feedback = ""
        citations = ({"evidence": deepcopy_ref(context.passages[0]["evidence"]), "quote": context.passages[0]["text"]},)
        if self.bad_citation:
            citations = ({"evidence": ref(UNSELECTED), "quote": UNSELECTED.text},)
        notes = "Selected quote: " + context.passages[0]["text"] if "difficult conversation" in context.question else "Practice a concise answer."
        if self.no_citation:
            citations = ()
        formatted = (
            f"FEEDBACK: {feedback or 'Review your final answer.'}\nNOTES: {notes}"
            if "final reply" in context.question
            else f"QUESTION: {question}\nFEEDBACK: {feedback}\nNOTES: {notes}"
        )
        answer = ModelAnswer(formatted, citations)
        self.after()
        return answer


def deepcopy_ref(reference):
    # Prove matching is by value, not object identity.
    return {**reference, "span": dict(reference["span"]), "locator": dict(reference["locator"])}


class Owner:
    def __init__(self):
        self.current = True
        self.now = NOW
        self.store = Store()
        self.model = ScriptedLocalModel()
        self.grant = {
            "grant_id": "reviewed-doc",
            "source_type": "documents",
            "purpose": PURPOSE,
            "expires_at": None,
            "revoked": False,
            "max_sensitivity": "high",
        }
        self.grants = InMemoryGrants([self.grant])
        self.coach = PracticeCoach(self.store, PolicyEngine(self.grants), self.model, lambda: self.now)

    def start(self, kind="interview", goal="Prepare for a synthetic technical interview.", selected=None):
        return self.coach.start(PracticeSetup(kind, goal), [ref(CV)] if selected is None else selected, lambda: self.current)


def test_interview_round_and_owner_adjustment_reach_the_gated_model_with_only_the_selected_cv():
    owner = Owner()
    session = owner.start()
    first = session.view()
    assert first.turns[0].question == "Tell me about a project you enjoyed."
    assert first.selected_evidence[0].excerpt == CV.text
    assert first.turns[0].cited[0].excerpt == CV.text
    changed = session.reply(first.revision, "I described my simulator.", "Please challenge my results.")
    assert changed.turns[0].answer == "I described my simulator."
    assert changed.turns[1].question == "Which measurable result can you defend under a challenge?"
    assert "specific example" in changed.turns[1].feedback
    prompt = build_prompt(owner.model.calls[-1])
    assert "I described my simulator." in prompt and "Please challenge my results." in prompt
    assert CV.text in prompt and UNSELECTED.text not in prompt and SECRET.text not in prompt
    assert all(call.purpose == "answer" for call in owner.model.calls)
    assert set(owner.store.reads) == {CV.source_id}
    assert [p["text"] for p in owner.model.calls[-1].passages] == [CV.text]


def test_negotiation_uses_a_different_selected_quote_and_notes_remain_editable_after_feedback():
    owner = Owner()
    session = owner.start("negotiation", "Prepare to discuss the synthetic quote.", [ref(AGREEMENT)])
    first = session.view()
    assert first.turns[0].question == "What would be a fair compromise?"
    edited = session.edit_notes(first.revision, "Ask about assembly; do not make an offer.")
    assert edited.notes == "Ask about assembly; do not make an offer."
    # A previous form cannot overwrite the owner's newer edit.
    with pytest.raises(CoreError, match="conflict"):
        session.reply(first.revision, "Old entry")
    updated = session.reply(edited.revision, "I would like to compare options.", "Focus on the budget.")
    assert updated.turns[-1].question == "Which part of the budget would you revise?"
    assert "itemised price" in updated.turns[-1].feedback
    assert updated.notes == edited.notes
    assert updated.selected_evidence[0].excerpt == AGREEMENT.text
    assert updated.turns[-1].cited[0].excerpt == AGREEMENT.text
    assert set(owner.store.reads) == {AGREEMENT.source_id}
    assert CV.text not in build_prompt(owner.model.calls[-1])
    session.end()
    with pytest.raises(CoreError, match="source_denied"):
        session.view()


def test_no_source_selection_never_reads_owner_store_or_contacts_a_service():
    owner = Owner()
    owner.grant["revoked"] = True
    session = owner.start("difficult conversation", "Practise asking for a quiet hour.", [])
    view = session.view()
    assert view.selected_evidence == () and view.turns[0].cited == ()
    assert owner.store.reads == []
    assert [p["text"] for p in owner.model.calls[0].passages] == ["Practise asking for a quiet hour."]


def test_unpermitted_selection_fails_before_read_or_model():
    owner = Owner()
    with pytest.raises(CoreError, match="source_denied"):
        owner.start(selected=[ref(CV), ref(SECRET)])
    assert owner.store.reads == [] and owner.model.calls == []


@pytest.mark.parametrize("change", ["grant", "version", "owner", "expiry"])
def test_selected_source_or_owner_change_prevents_further_practice_or_view(change):
    owner = Owner()
    session = owner.start()
    first = session.view()
    if change == "grant":
        owner.grant["revoked"] = True
    elif change == "version":
        owner.store.items[CV.source_id] = StoredSource(CV.source_id, CV.source_type, "New source version.")
    elif change == "owner":
        owner.current = False
    else:
        owner.now += timedelta(minutes=31)
    with pytest.raises(CoreError, match="source_denied"):
        session.reply(first.revision, "Try again")
    with pytest.raises(CoreError, match="source_denied"):
        session.view()
    assert len(owner.model.calls) == 1


def test_owner_revocation_during_model_handoff_returns_no_practice_content():
    owner = Owner()
    owner.model.after = lambda: setattr(owner, "current", False)
    with pytest.raises(CoreError, match="source_denied"):
        owner.start()
    assert len(owner.model.calls) == 1


@pytest.mark.parametrize("failure,code", [("fail", "model_unavailable"), ("bad_citation", "citation_failed"), ("invalid_output", "model_unavailable")])
def test_model_failure_leaves_existing_round_and_owner_notes_unchanged(failure, code):
    owner = Owner()
    session = owner.start()
    before = session.edit_notes(1, "Owner-reviewed note.")
    setattr(owner.model, failure, True)
    with pytest.raises(CoreError, match=code):
        session.reply(before.revision, "A reply")
    assert session.view() == before


def test_rounds_are_bounded_and_final_reply_gets_coaching():
    owner = Owner()
    session = owner.start()
    view = session.view()
    for _ in range(MAX_ROUNDS):
        assert not view.finished
        view = session.reply(view.revision, "One short reply", "Please challenge my results.")
    assert view.finished and view.turns[-1].feedback and view.turns[-1].question == ""
    assert len(view.turns) == MAX_MODEL_CALLS <= len(owner.model.calls) < 2 * MAX_MODEL_CALLS  # one more call for a question it had already asked
    assert sum(bool(turn.question) for turn in view.turns) == MAX_ROUNDS
    assert "Do not ask another question" in owner.model.calls[-1].question
    import atlas_rehearsal_web as web

    rendered = web.practice_card(view)
    assert "Wrap-up after 8 rounds" in rendered and "Simulated question:" not in rendered and web.REPLY not in rendered
    assert all(len(call.turns) <= 2 for call in owner.model.calls)
    with pytest.raises(CoreError, match="conflict"):
        session.reply(view.revision, "Extra turn")


def test_the_home_practice_component_handles_real_form_submissions_and_escapes_text():
    import atlas_rehearsal_web as web

    owner = Owner()
    session = owner.start(goal="Practice a synthetic <script>example</script>.")
    first = session.view()
    page = web.practice_card(first)
    assert web.REPLY in page and web.NOTES in page and web.END in page
    assert "<script>example</script>" not in page and "&lt;script&gt;example&lt;/script&gt;" in page
    assert "suggestions, not facts" in page and CV.text in page
    assert "Nothing is sent or saved" in web.start_card("Only one selected source")

    def post(path, view, **fields):
        form = {"session_id": view.session_id, "revision": str(view.revision), **fields}
        return web.handle_post(path, form, session.view(), session.reply, session.edit_notes, session.end)

    next_page = post(web.REPLY, first, answer="Here is my project.", adjustment="Please challenge my results.")
    assert "Which measurable result" in next_page and "specific example" in next_page
    assert "This practice changed" in post(web.NOTES, first, notes="Old edit")
    second = session.view()
    notes_page = post(web.NOTES, second, notes="<b>My preparation</b>")
    assert "&lt;b&gt;My preparation&lt;/b&gt;" in notes_page
    assert "Practice closed" in post(web.END, session.view())
    with pytest.raises(CoreError, match="source_denied"):
        session.view()


def test_signed_core_and_normal_home_form_complete_a_practice_without_external_or_memory_effect(tmp_path):
    """Call the ordinary Home route through CoreLink and the real signed Core API; no socket needed in this portable test."""
    import io
    import json
    from urllib.parse import urlencode

    import atlas_client
    import atlas_core_link
    import atlas_web
    from test_operations_api import OpsWorld

    from atlas_core.api import Request
    from atlas_core.identity import H_VERSION, sign_request

    world = OpsWorld(tmp_path)
    local = ScriptedLocalModel()
    world.runtime.complete = lambda model_id, context, max_context, should_stop=lambda: False: local.generate(context)
    core = world.build()

    class SignedClient:
        def call(self, method, path, body=None, *, status=200, client="client-mac-0001", key=world.key):
            payload = b"" if body is None else json.dumps(body).encode()
            headers = sign_request(key, client, method, path, payload, world.clock(), version="1.1") if key is not None else {H_VERSION: "1.1"}
            response = core.api.handle(Request(method, path, headers, payload))
            result = json.loads(response.body)
            assert response.status == status, result
            if response.delivery_guard:
                response.delivery_guard()
            return result

        def get(self, path):
            """As the real client: a route this Core does not serve is a refusal the website handles, not a crash."""
            headers = sign_request(world.key, "client-mac-0001", "GET", path, b"", world.clock(), version="1.1")
            response = core.api.handle(Request("GET", path, headers, b""))
            if response.status != 200:
                raise atlas_client.ClientError("not_found", "That does not exist.")
            return json.loads(response.body)

        def post_json(self, path, body):
            return self.call("POST", path, body)

    client = SignedClient()
    link = atlas_core_link.CoreLink(client)
    site = atlas_web.Site(world.docs, save_topics=False)
    site.core_link = link

    def request(method, path, form=None):
        handler = object.__new__(atlas_web.Handler)
        handler.site, handler.path = site, path
        raw = urlencode(form or {}).encode()
        handler.headers = {"Host": "127.0.0.1", "Cookie": f"{atlas_web.COOKIE}={site.token}", "Content-Length": str(len(raw))}
        handler.rfile = io.BytesIO(raw)
        output = []
        handler._send = lambda status, body, *args, **kwargs: output.append((status, body.decode() if isinstance(body, bytes) else body))
        if method == "POST":
            handler._post()
        else:
            handler._home({"practice": ["1"]})
        assert output and output[-1][0] == 200
        return output[-1][1]

    try:
        # Owner-only signed route is enforced prior to model invocation.
        client.call("GET", "/v1/practice", status=401, key=None)
        client.call("GET", "/v1/practice", status=403, client="phone-device-0001", key=world.device_key)
        assert not local.calls and client.get("/v1/practice") == {"state": "idle"}
        home = request("GET", "/home")
        assert "Practice a conversation" in home and "No source selected" in home

        first = request("POST", "/home/practice/start", {"kind": "interview", "goal": "Prepare for a synthetic interview."})
        assert "Tell me about a project you enjoyed" in first
        view = client.get("/v1/practice")["session"]
        assert view["selected_evidence"] == []
        identity = {key: view[key] for key in ("session_id", "revision")}
        revised = request("POST", "/home/practice/reply", {**identity, "answer": "My project was a simulator.", "adjustment": "Please challenge my results."})
        assert "Which measurable result" in revised and "specific example" in revised
        view = client.get("/v1/practice")["session"]
        identity = {key: view[key] for key in ("session_id", "revision")}
        notes = request("POST", "/home/practice/notes", {**identity, "notes": "My own preparation note."})
        assert "My own preparation note." in notes
        view = client.get("/v1/practice")["session"]
        assert view["notes"] == "My own preparation note."
        identity = {key: view[key] for key in ("session_id", "revision")}
        end = request("POST", "/home/practice/end", identity)
        assert "Start practice" in end and client.get("/v1/practice") == {"state": "idle"}
        # A second ordinary signed scenario selects one actual indexed original, while another is permitted but unselected.
        from atlas_core.documents import source_id_for

        (world.docs / "quote-fixture.txt").write_text(AGREEMENT.text, encoding="utf-8")
        (world.docs / "unselected-fixture.txt").write_text(UNSELECTED.text, encoding="utf-8")
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        selected = core.service._d.sources.get(source_id_for("quote-fixture.txt"))
        assert selected is not None
        state = client.post_json(
            "/v1/practice", {"operation": "start", "kind": "negotiation", "goal": "Prepare to negotiate this fixture quote.", "selected": [ref(selected)]}
        )
        assert AGREEMENT.text in state["session"]["selected_evidence"][0]["excerpt"]
        page = request("GET", "/home")
        assert "What would be a fair compromise?" in page and AGREEMENT.text in page and UNSELECTED.text not in page
        identity = {key: state["session"][key] for key in ("session_id", "revision")}
        revised = request("POST", "/home/practice/reply", {**identity, "answer": "I will ask about assembly.", "adjustment": "Focus on the budget."})
        assert "Which part of the budget would you revise?" in revised
        assert all(p["evidence"]["source_id"] == selected.source_id for p in local.calls[-1].passages)
        view = client.get("/v1/practice")["session"]
        identity = {key: view[key] for key in ("session_id", "revision")}
        request("POST", "/home/practice/end", identity)
        # Third scenario: ordinary Home start with one explicitly selected exact quote.
        page = request(
            "POST",
            "/home/practice/start",
            {
                "kind": "difficult conversation",
                "goal": "Practise discussing whether assembly is included.",
                "source_0": json.dumps(ref(selected)),
            },
        )
        assert "How might you clarify what the quote includes?" in page
        view = client.get("/v1/practice")["session"]
        assert view["notes"] == f"Source 1: “{AGREEMENT.text}”"
        assert view["turns"][0]["note_suggestions"] == "Selected quote: " + AGREEMENT.text
        assert view["turns"][0]["cited"][0]["reference"] == ref(selected)
        assert view["turns"][0]["cited"][0]["excerpt"] == AGREEMENT.text
        identity = {key: view[key] for key in ("session_id", "revision")}
        edited_notes = "Ask calmly about assembly. " + AGREEMENT.text
        page = request("POST", "/home/practice/notes", {**identity, "notes": edited_notes})
        assert edited_notes in page
        view = client.get("/v1/practice")["session"]
        identity = {key: view[key] for key in ("session_id", "revision")}
        page = request("POST", "/home/practice/reply", {**identity, "answer": "Could you clarify assembly costs?", "adjustment": "Focus on the budget."})
        assert "Which part of the budget would you revise?" in page
        view = client.get("/v1/practice")["session"]
        assert view["notes"] == edited_notes
        assert view["turns"][-1]["cited"][0]["excerpt"] == AGREEMENT.text
        assert all(p["evidence"]["source_id"] == selected.source_id for p in local.calls[-1].passages)
        assert UNSELECTED.text not in page
        core.designation.withdraw("documents", "review-practice-withdrawn")
        assert client.get("/v1/practice") == {"state": "idle"}
        assert AGREEMENT.text not in request("GET", "/home")
        assert world.sent == [] and core.tasks.conversations() == []
    finally:
        site.close()
        world.close()


def test_home_practice_source_choices_are_opt_in_and_keep_the_current_chat_task():
    """The ordinary Home card transmits only a checked citation, not every available answer source."""
    from html.parser import HTMLParser

    from atlas_rehearsal_web import START, remote_card, wire_post

    from atlas_core.rehearsal import view_payload

    class Fields(HTMLParser):
        def __init__(self):
            super().__init__()
            self.items = {}

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if tag == "input" and values.get("name"):
                self.items[values["name"]] = values

    task_id = "prior-home-task-0001"
    answer = {"citations": [{"evidence": ref(AGREEMENT), "quote": AGREEMENT.text}, {"evidence": ref(CV), "quote": CV.text}]}
    page, active = remote_card({"state": "idle"}, answer, task_id)
    fields = Fields()
    fields.feed(page)
    assert not active and fields.items["home_task"]["value"] == task_id
    assert all("checked" not in fields.items[key] for key in ("source_0", "source_1"))
    payload = wire_post(
        START,
        {"kind": "difficult conversation", "goal": "Clarify the quote.", "source_0": fields.items["source_0"]["value"], "home_task": task_id},
    )
    assert payload["selected"] == [ref(AGREEMENT)]
    owner = Owner()
    session = owner.start(payload["kind"], payload["goal"], payload["selected"])
    page, active = remote_card(view_payload(session.view()), answer, task_id)
    fields = Fields()
    fields.feed(page)
    assert active and fields.items["home_task"]["value"] == task_id
    assert AGREEMENT.text in page and CV.text not in page
    assert set(owner.store.reads) == {AGREEMENT.source_id}


def test_only_checked_excerpts_seed_editable_notes_and_free_coaching_stays_separate():
    import atlas_rehearsal_web as web

    owner = Owner()
    session = owner.start("negotiation", "Prepare to discuss the synthetic quote.", [ref(AGREEMENT)])
    first = session.view()
    assert first.notes == f"Source 1: “{AGREEMENT.text}”"
    assert first.turns[0].draft_notes == first.notes
    assert first.turns[0].note_suggestions == "Practice a concise answer."
    assert first.turns[0].cited[0].reference == ref(AGREEMENT)
    rendered = web.practice_card(first, "prior-home-task-0001")
    assert "Coach's optional preparation suggestions (not verified claims)" in rendered
    assert "Checked excerpts used in your starting notes" in rendered
    assert AGREEMENT.version_sha256 in rendered and "/home?task=prior-home-task-0001" in rendered
    edited = session.edit_notes(first.revision, "Owner-reviewed note, not a quotation.")
    owner.model.no_citation = True
    second = session.reply(edited.revision, "I will ask.", "Focus on the budget.")
    assert second.notes == edited.notes
    assert second.turns[-1].cited == ()
    assert "No checked evidence" in second.turns[-1].draft_notes
    assert "Practice a concise answer." not in second.turns[-1].draft_notes

    no_source = Owner()
    no_source.model.no_citation = True
    typed = no_source.start("difficult conversation", "Prepare calmly.", [])
    assert typed.view().notes == "Your stated practice goal: Prepare calmly."
    assert typed.view().turns[0].cited == ()


def test_a_wrap_up_question_is_not_silently_discarded():
    owner = Owner()
    session = owner.start()
    current = session.view()
    for _ in range(MAX_ROUNDS - 1):
        current = session.reply(current.revision, "One short reply")
    original = owner.model.generate

    def unexpected_question(context):
        draft = original(context)
        return ModelAnswer("QUESTION: Another question?\n" + draft.text, draft.citations)

    owner.model.generate = unexpected_question
    with pytest.raises(CoreError, match="model_unavailable"):
        session.reply(current.revision, "Final answer")
    assert session.view() == current


def test_one_character_quote_is_not_recorded_as_checked_evidence_but_a_long_exact_quote_is():
    evidence = (PracticeEvidence(ref(AGREEMENT), AGREEMENT.text, "Selected quote"),)
    one_letter = ModelAnswer("Suggestion.", ({"evidence": ref(AGREEMENT), "quote": "S"},))
    assert _cited(one_letter, evidence) == ()
    assert _evidence_notes(_cited(one_letter, evidence), PracticeSetup("negotiation", "Goal."), True).startswith("No checked evidence")
    exact = ModelAnswer("Suggestion.", ({"evidence": ref(AGREEMENT), "quote": AGREEMENT.text},))
    cited = _cited(exact, evidence)
    assert [item.excerpt for item in cited] == [AGREEMENT.text]
    assert _evidence_notes(cited, PracticeSetup("negotiation", "Goal."), True) == f"Source 1: “{AGREEMENT.text}”"


def test_source_numbering_stays_contiguous_when_a_long_excerpt_is_skipped():
    long_one = PracticeEvidence(ref(CV), "L" * 1000, "Long one")
    long_two = PracticeEvidence(ref(UNSELECTED), "M" * 1000, "Long two")
    short = PracticeEvidence(ref(AGREEMENT), "Synthetic quote includes delivery.", "Short")
    notes = _evidence_notes((long_one, long_two, short), PracticeSetup("negotiation", "Goal."), True)
    assert notes.startswith(f"Source 1: “{'L' * 1000}”\nSource 2: “Synthetic quote includes delivery.”")
    assert "Source 3" not in notes
    assert notes.endswith("1 further checked excerpt(s) shown in the evidence below, not copied here.")


def test_a_coach_that_says_its_own_instructions_back_is_never_shown():
    owner = Owner()
    owner.model.generate = lambda context: ModelAnswer(f"QUESTION: {context.question}\nFEEDBACK:\nNOTES: Be ready.")
    with pytest.raises(CoreError):
        owner.start()
    owner.model.generate = lambda _context: ModelAnswer("ASK: What did you build?\n\nFEEDBACK:\n\nNOTES: Be ready.")
    assert owner.start().view().turns[0].question == "What did you build?"
