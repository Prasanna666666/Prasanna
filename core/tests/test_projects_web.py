"""UC-021: ordinary project and application forms over the synthetic real Core's signed actions and local records."""

from datetime import date

import atlas_projects_web as projects
from test_operations_api import OpsWorld
from test_trip_preparation import call

from atlas_core.records import Record
from atlas_core.work_projects import local_dependency_states, project_snapshot

TODAY = date(2026, 12, 14)
REFERENCE = "https://careers.example.invalid/sample"


class Link:
    def __init__(self, world, core):
        self.world, self.core, self.calls = world, core, []

    def fetch(self, path):
        self.calls.append(path)
        status, result = call(self.world, self.core, "GET", path)
        return result if status == 200 else None

    def project_act(self, name, payload, key):
        assert name in projects.ACTIONS and projects.KEY.fullmatch(key)
        status, result = call(self.world, self.core, "POST", "/v1/actions", {"action": name, "payload": payload, "idempotency_key": key})
        return result if status == 200 else None


def form(nonce, **more):
    return {"view": "local", "nonce": f"{nonce:024x}", "status": "open", "title": "Synthetic project", **more}


def saved_id(nonce):
    return f"project-{nonce:024x}"


def record(link, identity):
    return next(row for row in projects.local_records(link).rows if row["id"] == identity)


def test_persistent_project_dependency_deadline_version_and_receipts(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        link = Link(world, core)
        prepare = form(1, title="Prepare sample", deliverable="Review specification", due_on="2026-12-13")
        assert "Saved to your local records" in projects.handle(projects.CREATE, prepare, link, TODAY).decode()
        review = form(2, title="Review sample", blocked_by=saved_id(1), due_on="2026-12-15", blocker="Waiting for spec", decision="Review first")
        html = projects.handle(projects.CREATE, review, link, TODAY).decode()
        assert "Waiting on unfinished work" in html and "Prepare sample" in html and "days overdue" in html
        assert f"focus={saved_id(1)}" in html and "Review first" in html
        projects.handle(projects.CREATE, review, link, TODAY)
        assert projects.local_records(link).total == 2  # repeat does not create another project
        early = form(3, title="", id=saved_id(2), version="1", status="resolved", blocked_by=saved_id(1))
        assert "Finish the recorded dependencies" in projects.handle(projects.EDIT, early, link, TODAY).decode()
        assert record(link, saved_id(2))["fields"]["status"] == "open"
        complete = form(4, title="", id=saved_id(1), version="1", status="resolved", deliverable="Review specification", due_on="2026-12-13")
        assert "Saved to your local records" in projects.handle(projects.EDIT, complete, link, TODAY).decode()
        assert "Dependencies reported done" in projects.page(link, TODAY).decode()
        stale = form(5, title="Should never replace", id=saved_id(1), version="1", status="open")
        assert "This record was edited" in projects.handle(projects.EDIT, stale, link, TODAY).decode()
        assert record(link, saved_id(1))["title"] == "Prepare sample"
        assert core.close()
        restarted = Link(world, world.build())
        assert record(restarted, saved_id(1))["fields"]["status"] == "resolved"
        assert record(restarted, saved_id(2))["fields"]["decision"] == "Review first"
        assert "Dependencies reported done" in projects.page(restarted, TODAY).decode()
        assert world.sent == [] and world.erased == []
    finally:
        world.close()


def test_career_stage_next_action_evidence_and_followup_are_local_owner_notes(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        link = Link(world, core)
        new = form(
            10,
            view="career",
            title="Synthetic role",
            employer="Fixture employer",
            stage="saved",
            due_on="2026-12-18",
            deliverable="Review requirements",
            decision="Owner note: compare C++ skills",
            reference=REFERENCE,
        )
        html = projects.handle(projects.CREATE, new, link, TODAY).decode()
        assert "Synthetic role" in html and "Open recorded source" in html and REFERENCE in html
        assert "No external action was taken" in html and "not checked here" in html
        changed = {**new, "nonce": f"{11:024x}", "title": "", "id": saved_id(10), "version": "1", "stage": "interview", "deliverable": "Prepare examples"}
        assert "Saved to your local records" in projects.handle(projects.EDIT, changed, link, TODAY).decode()
        row = record(link, saved_id(10))
        assert row["fields"]["application_stage"] == "interview" and row["fields"]["deliverable"] == "Prepare examples"
        closed = {**changed, "nonce": f"{12:024x}", "version": "2", "stage": "closed", "decision": "Owner closed opportunity"}
        assert "Saved to your local records" in projects.handle(projects.EDIT, closed, link, TODAY).decode()
        assert record(link, saved_id(10))["fields"]["status"] == "resolved"
        assert "id='prj-" + saved_id(10) + "'" not in projects.page(link, TODAY, "local").decode()
        assert "id='prj-" + saved_id(10) + "'" in projects.page(link, TODAY, "career").decode()
        assert call(world, core, "GET", projects.RECORDS, device=True)[0] == 403
        assert world.sent == [] and world.erased == []
        assert all(path.startswith(projects.RECORDS) for path in link.calls)
    finally:
        world.close()


def test_partial_or_changed_paging_never_claims_an_unseen_dependency_is_done(tmp_path, monkeypatch):
    from atlas_core import operations

    monkeypatch.setattr(operations, "RECORD_PAGE_SIZE", 1)
    monkeypatch.setattr(projects, "MAX_PAGES", 1)
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        core.edits.create(Record("old", "projects", "2026-12-12", "Earlier task", {"status": "resolved"}))
        core.edits.create(Record("new", "projects", "2026-12-14", "Recent task", {"status": "open", "blocked_by": "old"}))
        link = Link(world, core)
        html = projects.page(link, TODAY).decode()
        assert "1 of 2 local project records read" in html and "Partial snapshot" in html and "Dependency not included or status unknown" in html
        assert "Dependencies reported done" not in html
        monkeypatch.setattr(projects, "MAX_PAGES", 2)
        assert "Dependencies reported done" in projects.page(link, TODAY).decode()
        assert projects.local_records(link).complete

        class Changed(Link):
            def fetch(self, path):
                if "?cursor=" in path:
                    self.core.edits.update("old", 1, title="Corrected earlier task")
                return super().fetch(path)

        refused = projects.page(Changed(world, core), TODAY).decode()
        assert "Local records unavailable" in refused and "Recent task" not in refused
    finally:
        world.close()


def test_connected_work_explicit_read_only_and_unknown_dependency():
    class Fake:
        def __init__(self):
            self.calls = []

        def fetch(self, path):
            self.calls.append(path)
            assert path == projects.WORK_API
            return project_snapshot(
                {
                    "projects": [
                        {
                            "id": "external-one",
                            "title": "Provider project",
                            "stage": "active",
                            "due": None,
                            "deliverable": "Provider deliverable",
                            "blocker": "Provider note",
                            "depends_on": ["not-listed"],
                        }
                    ],
                    "more": True,
                }
            )

    link = Fake()
    body = projects.page(link, TODAY, "work").decode()
    assert link.calls == [projects.WORK_API] and "Provider project" in body
    assert "Dependency not included" in body and "list is partial" in body
    assert "Edit recorded details" not in body and "Your local record" not in body


def test_bad_input_and_reopened_or_missing_dependency_never_appear_ready():
    rows = [
        {"id": "a", "fields": {"status": "open", "blocked_by": "b"}},
        {"id": "b", "fields": {"status": "resolved", "blocked_by": "c"}},
        {"id": "c", "fields": {"status": "open"}},
        {"id": "d", "fields": {"status": "open", "blocked_by": "missing"}},
    ]
    assert local_dependency_states(rows) == {"a": "pending", "b": "pending", "c": "none", "d": "not_reported"}
    assert "href=" not in projects._reference("https://career.example.invalid/path?secret=private")
    assert "&lt;tag&gt;" in projects._reference("<tag>")

    class Fake:
        def fetch(self, path):
            assert path == projects.RECORDS
            return {"records": [], "offset": 0, "total": 0, "next_cursor": None}

        def project_act(self, *args):
            raise AssertionError("Invalid form must not dispatch")

    link = Fake()
    assert "Nothing changed" in projects.handle(projects.CREATE, form(1, view="work"), link, TODAY).decode()
    assert "Nothing changed" in projects.handle(projects.CREATE, form(1, due_on="2026-02-31"), link, TODAY).decode()


def test_bounded_display_preserves_access_to_another_page_and_a_dependency_focus(monkeypatch):
    monkeypatch.setattr(projects, "MAX_CARDS", 1)

    class Fake:
        def fetch(self, path):
            assert path == projects.RECORDS
            rows = [
                {"id": "alpha", "title": "First", "version": 1, "fields": {"status": "open", "blocked_by": "beta"}},
                {"id": "beta", "title": "Second", "version": 1, "fields": {"status": "resolved"}},
            ]
            return {"records": rows, "offset": 0, "total": len(rows), "next_cursor": None}

    link = Fake()
    first = projects.page(link, TODAY).decode()
    assert "Items 1–1 of 2" in first and "id='prj-alpha'" in first and "id='prj-beta'" not in first
    assert "focus=beta" in first and "Dependencies reported done" in first
    second = projects.page(link, TODAY, offset="1").decode()
    assert "Items 2–2 of 2" in second and "id='prj-beta'" in second
    assert "id='prj-beta'" in projects.page(link, TODAY, focus="beta").decode()


def test_lost_create_reply_preserves_exact_retry_even_after_midnight(tmp_path):
    from datetime import timedelta
    from html.parser import HTMLParser

    class RetryForm(HTMLParser):
        def __init__(self):
            super().__init__()
            self.active = False
            self.values = {}

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if tag == "section" and values.get("class") == "card prj-draft":
                self.active = True
            if self.active and tag == "input" and values.get("type") == "hidden":
                self.values[values["name"]] = values["value"]

        def handle_endtag(self, tag):
            if tag == "section" and self.active:
                self.active = False

    class LostReply(Link):
        def __init__(self, world, core):
            super().__init__(world, core)
            self.requests = []

        def project_act(self, name, payload, key):
            self.requests.append((name, payload, key))
            answer = super().project_act(name, payload, key)
            return None if len(self.requests) == 1 else answer

    world = OpsWorld(tmp_path)
    try:
        link = LostReply(world, world.build())
        original = form(901, title="Saved despite a lost reply", deliverable="Review launch plan", decision="Keep this draft")
        first = projects.handle(projects.CREATE, original, link, TODAY).decode()
        assert "Retry same save" in first and "Keep this draft" in first
        assert projects.local_records(link).total == 1
        parser = RetryForm()
        parser.feed(first)
        assert parser.values["nonce"] == original["nonce"] and parser.values["recorded_on"] == TODAY.isoformat()
        result = projects.handle(projects.CREATE, parser.values, link, TODAY + timedelta(days=1)).decode()
        assert "Saved to your local records" in result and "href='/actions?receipt=" in result
        assert link.requests[0] == link.requests[1] and projects.local_records(link).total == 1
    finally:
        world.close()


def test_invalid_form_preserves_owner_entered_fields_without_dispatch():
    class Fake:
        def fetch(self, path):
            assert path == projects.RECORDS
            return {"records": [], "offset": 0, "total": 0, "next_cursor": None}

        def project_act(self, *args):
            raise AssertionError("Invalid date must not dispatch")

    html = projects.handle(projects.CREATE, form(1, title="Retained title", due_on="2026-02-31", decision="Retained notes"), Fake(), TODAY).decode()
    assert "Your unsaved draft" in html and "Correct and save" in html
    assert "value='Retained title'" in html and "Retained notes" in html
