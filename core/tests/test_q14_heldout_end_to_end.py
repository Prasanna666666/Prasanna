"""PRD-Q14: the frozen held-out set, asked cold and warm through the normal Home Ask at the design size (1,400 documents, a 26,000-item mailbox),
documents indexed by the Core, the mailbox read as asked. Real website Handler on a signed Core. The local model is scripted (it plans the case's words and quotes what it is given),
so this shows that the lookups reach the right line and cite its source, not how well an installed model plans. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import atlas_core_link
import atlas_mail_gmail_web as gmail
import atlas_web
import ondemand_benchmark as bench
import q14_heldout as heldout
from test_agent_run import AgentWorld

from atlas_core.gate import ModelAnswer
from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SET_SHA256 = "c734fdefbbe30d13c68b0848cd99fb6b3cbdfe67393de34e58a3c804303ddc84"
CEILING_SECONDS = 60.0  # catches a design regression; the target-machine figures come from q14_heldout.py --url there


def test_the_held_out_set_is_frozen():
    assert hashlib.sha256(heldout.SET.read_bytes()).hexdigest() == SET_SHA256
    cases = heldout.cases()
    assert len(cases) == 10 and {case["source"] for case in cases} == {"documents", "mail"}
    for case in cases:  # a paraphrase: the question never carries the planned words whole
        assert case["query"].casefold() not in case["question"].casefold()


def _mailbox():
    sessions = ProviderMailSession(ProviderMailSearch(bench.StandInProvider()))
    scope = "https://www.googleapis.com/auth/gmail.readonly"
    sessions.install(gmail.OWNER, MailCredentials(gmail.PROVIDER, scope, time.monotonic() + 3600, "syntheticReadToken", None), owner_current=lambda: True)
    return ProviderMailConnect(sessions)


@pytest.fixture
def launched(tmp_path):
    world = AgentWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    heldout.write_corpus(world.docs)
    core = world.build()
    core.start()
    world.enable(core, "documents", index=True)
    for _ in range(3000):
        if core.indexes["documents"].coverage()["complete"]:
            break
        time.sleep(0.02)
    core._stop.set()
    for thread in core._threads:
        thread.join(5)
    web = atlas_web.Site(world.docs, save_topics=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Bound", (atlas_web.Handler,), {"site": web}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    web.core_link = atlas_core_link.CoreLink(world.client())
    web.mail_connect = _mailbox()
    by_question = {case["question"]: case for case in heldout.cases()}
    web.tool_model = lambda question, prompt: json.dumps({"lookups": [{"source": by_question[question]["source"], "query": by_question[question]["query"]}]})

    def generate(context, *args, **kwargs):  # quotes the lines holding the expected answer, if they reached the model at all
        case = by_question[context.question]
        if context.purpose == "plan":  # the Core's own planning step, answered by the held-out set
            return ModelAnswer(text=json.dumps({"lookups": [{"source": case["source"], "query": case["query"]}]}))
        lines = [line for p in context.passages for line in p["text"].splitlines() if line == case["expect"]][:1]
        if not lines:
            return ModelAnswer(text="Not found.")
        passage = next(p for p in context.passages if lines[0] in p["text"])
        return ModelAnswer(text=lines[0], citations=({"evidence": passage["evidence"], "quote": lines[0]},))

    core.gateway.generate = generate
    call = heldout.live(f"http://127.0.0.1:{port}", web.token)  # the same client the target-machine measurement uses
    done = threading.Event()

    def answer_questions():  # the Core's own worker is stopped so nothing is indexed; the questions still need their turn
        while not done.wait(0.01):
            core.tick()

    worker = threading.Thread(target=answer_questions, daemon=True)
    worker.start()
    yield call, world
    done.set()
    worker.join(5)
    server.shutdown()
    server.server_close()
    world.close()


def test_the_runner_measures_only_the_local_website():
    with pytest.raises(SystemExit):
        heldout.live("http://example.invalid:8765", "token")


def test_every_held_out_question_is_answered_with_its_cited_line_cold_and_warm(launched):
    call, world = launched
    before = sorted(path.name for path in world.docs.iterdir())
    assert len(before) == heldout.DOCUMENTS
    rows = heldout.run(call, heldout.cases(), lambda: heldout.drop_cache(world.docs))
    for row in rows:
        print(row)
    assert [(row["id"], row["run"]) for row in rows if not row["cited"]] == []
    assert len(rows) == 2 * len(heldout.cases()) and all(row["seconds"] < CEILING_SECONDS for row in rows)
    status = world.client()._json("GET", "/v1/index/status")
    indexed = {row["source_type"]: row.get("indexed") for row in status["sources"]}
    assert indexed["documents"] == heldout.DOCUMENTS and not indexed.get("mail")  # the documents once each; the mailbox is read as asked
    assert sorted(path.name for path in world.docs.iterdir()) == before  # nothing was indexed beside the documents
