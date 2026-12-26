"""The specialist workforce: each source has an access check and a read; a source that is denied or fails is reported alone, the others
are still collected, and nothing is read from a source whose access check said no."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from atlas_core import ask_workforce
from atlas_core.gate import Retrieved

MOMENT = datetime(2026, 12, 18, tzinfo=UTC)
SCOPE = frozenset({"documents", "mail", "photos"})


def _passage(kind):
    return {"evidence": {"source_type": kind, "source_id": kind + "-1"}, "text": "boiler"}


def _run(read, check=None):
    return ask_workforce.collect("owner", SCOPE, MOMENT + timedelta(seconds=30), lambda: MOMENT, lambda: False, read, check)


def test_every_source_is_checked_and_read_and_all_completed_publish_everything():
    value, rows = _run(lambda kind: Retrieved([_passage(kind)], 0, (kind,)))
    assert value is not None and set(value.searched_types) == SCOPE
    assert {row["state"] for row in rows} == {"completed"}


def test_a_failed_source_is_reported_alone_and_the_others_are_still_collected():
    def read(kind):
        if kind == "mail":
            raise RuntimeError("the mail reader stopped")
        return Retrieved([_passage(kind)], 0, (kind,))

    value, rows = _run(read)
    assert value is not None and set(value.searched_types) == {"documents", "photos"}
    assert {row["source_type"]: row["state"] for row in rows} == {"documents": "completed", "mail": "failed", "photos": "completed"}


def test_a_source_whose_access_check_says_no_is_never_read():
    reads = []

    def read(kind):
        reads.append(kind)
        return Retrieved([_passage(kind)], 0, (kind,))

    value, rows = _run(read, check=lambda kind: kind != "photos")
    assert "photos" not in reads and sorted(reads) == ["documents", "mail"]
    assert {row["source_type"]: row["state"] for row in rows}["photos"] == "failed"
    assert set(value.searched_types) == {"documents", "mail"}


def test_when_every_source_fails_nothing_is_published():
    def read(kind):
        raise RuntimeError("down")

    value, rows = _run(read)
    assert value is None and {row["state"] for row in rows} == {"failed"}


def test_a_read_that_searches_another_source_is_failed_and_its_passages_are_dropped():
    def read(kind):
        if kind == "mail":
            return Retrieved([_passage("documents")], 0, ("mail",))  # claims mail, returns a document
        return Retrieved([_passage(kind)], 0, (kind,))

    value, rows = _run(read)
    assert {row["source_type"]: row["state"] for row in rows}["mail"] == "failed"
    assert all(item["evidence"]["source_type"] != "mail" for item in value.passages)


def test_a_collect_task_that_settles_still_runs_after_a_failed_dependency_and_the_run_is_partial():
    from atlas_core.orchestrator import AgentSpec, ExecutionTerms, Registry, RunOptions, TaskContract, run

    registry = Registry()
    registry.register(AgentSpec("reader", "1", frozenset({"read"}), frozenset({"documents"}), frozenset(), "restricted"))
    registry.register(AgentSpec("reader2", "1", frozenset({"read"}), frozenset({"mail"}), frozenset(), "restricted"))
    registry.register(AgentSpec("coordinator", "1", frozenset({"collect"}), frozenset({"documents", "mail"}), frozenset(), "restricted"))
    registry.seal()
    terms = ExecutionTerms("owner", MOMENT + timedelta(seconds=30), 0, "evidence", "citation")
    plan = [
        TaskContract(
            "documents", "read", "reader", "read", sources=frozenset({"documents"}), sensitivity="restricted", parent="coordinator", seconds=10, terms=terms
        ),
        TaskContract("mail", "read", "reader2", "read", sources=frozenset({"mail"}), sensitivity="restricted", parent="coordinator", seconds=10, terms=terms),
        TaskContract(
            "coordinator",
            "collect",
            "coordinator",
            "collect",
            sources=frozenset({"documents", "mail"}),
            sensitivity="restricted",
            depends_on=("documents", "mail"),
            seconds=10,
            terms=terms,
            collects_settled=True,
        ),
    ]

    def boom(ctx):
        raise RuntimeError("down")

    seen = {}

    def collect(ctx):
        seen.update(ctx.inputs)
        return "collected"

    report = run(
        plan,
        registry,
        {"reader": boom, "reader2": lambda ctx: "mail-passages", "coordinator": collect},
        RunOptions(cancelled=lambda: False, clock=lambda: MOMENT, total_seconds=30, require_terms=True, workers=2, output_check=lambda c, v: True),
    )
    assert report.tasks["coordinator"].state == "completed"
    assert seen == {"mail": "mail-passages"}  # only the source that completed is handed over
    assert report.status == "partially_completed"


def test_a_capped_specialist_search_stays_reported_as_limited():
    def read(kind):
        return Retrieved([_passage(kind)], 0, (kind,), (kind,) if kind == "mail" else ())

    value, _ = _run(read)
    assert value.capped_types == ("mail",)


def test_a_source_given_as_a_list_is_rejected_not_a_crash():
    from atlas_core import chat_plan

    plan = chat_plan.validate('{"lookups": [{"source": [], "query": "a"}]}', frozenset({"documents"}), "question")
    assert not plan.proposed and plan.reason == "bad_entry" and plan.queries == {"documents": "question"}
