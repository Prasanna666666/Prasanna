"""Criteria 8 and 12: the dependency direction is enforced by tests, nothing reaches storage or a model around the policy, and every acceptance criterion has evidence."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "atlas_core"
TESTS = ROOT / "tests"
LAYER = {
    "__init__": 0,
    "errors": 1,
    "rules": 1,
    "weather": 1,  # owner weather: stdlib only, a read-only provider interface
    "sources_list": 1,  # GET /v1/sources rows: pure, built from the policy table and the facts the app passes; imports nothing from the Core
    "folder_lock": 1,  # OS-only primitive shared by Core launch and recovery
    "contracts": 1,
    "values": 1,
    "task_outcome": 1,  # UC-016: pure mapping of a task state to one owner-facing outcome; imports nothing
    "models": 1,
    "coverage": 1,
    "exact": 1,
    "vocabulary": 1,  # owner word lists loaded from data files; imports nothing
    # Pure bounded computations; API calls through TaskService and does not import these.
    "home_energy": 1,
    "energy_analysis": 1,
    "energy_rooms": 5,
    "asked_photo": 5,  # CHAT-03: what the phone or the Mac saw in the picture sent with a question
    "live_home": 5,  # UC-052: the connected home asked live by a question, nothing copied
    "decision_workspace": 1,
    "life_rewind": 1,
    "home_devices": 2,
    "heating_schedule": 2,
    "work_projects": 1,
    "permission_recovery": 1,
    "speech_playback": 1,
    "meal_week": 2,  # UC-065: pure week, constraint and grocery rules; no storage or model
    "household_quote": 1,
    "household": 5,  # UC-065 / UC-066: the owner's week and quote workspaces over the encrypted record store
    "goal_workflow": 5,
    "ask_workforce": 5,
    "ingredient_check": 1,
    "investment_performance": 1,
    "investment_attribution": 1,
    "investment_preview": 1,
    "statement_reconcile": 1,
    "investment_fees": 1,
    "investment_fx": 1,
    "investment_snapshot": 1,
    "connected_portfolio": 2,
    "investment_overlap": 1,
    "news_desk": 1,
    "news_file": 1,
    "news_briefing_model": 2,  # source-bounded local orchestration via injected service ports
    "wall_time": 1,
    "calendar_plan": 1,
    # Offline pack verification/install uses the existing model storage primitive.
    "model_pack": 2,
    "events": 2,
    "identity": 2,
    "reply_proof": 1,
    "policy": 3,
    "gate": 4,
    "evidence": 4,
    "recommendation": 5,
    "documents": 4,
    "document_details": 4,  # best-effort properties of documents: standard library, defusedxml and pypdf only
    "document_formats": 1,
    "document_worker": 1,  # imports only the sandbox and the formats
    "public_parser": 1,  # untrusted HTML and feeds, parsed in a separate confined process
    "document_service": 3,  # the replacement document reader client (not yet enabled); talks to its worker over a local pipe
    "rehearsal": 6,  # UC-064: ephemeral owner practice over the existing local model gate
    "reviewed_domain_ask": 6,  # ephemeral join through the Core policy gate
    "domain_answer": 6,  # G-021: one restricted Finance or Health answer through the same local gate
    "attachment_answer": 6,  # one ephemeral owner-selected answer through the same local gate
    "attachment_check": 2,  # G-O18: the byte-level safety check before any attachment is opened
    "attachment_review": 2,  # quarantined byte-only review; no live Mail or task integration
    "booking_workflow": 5,  # exact selected provider offer plus private records, only the action gateway writes
    "approval_queue": 5,  # depends on actions and encrypted RecordStore; no execution path
    "attachment_review_cli": 9,  # native chooser pipe only, outside Core API and inference
    "emergency_packet": 9,  # disconnected recipient CLI; no other Core modules or active grants
    "designation": 4,
    "access": 4,
    "mail": 4,
    "intelligence": 4,
    "model_route": 4,
    "mlx_runtime": 4,
    "gguf_runtime": 4,
    "isolated": 4,
    "release_smoke": 9,
    "release_egress": 9,
    "frozen_evals": 9,
    "frozen_upgrade": 9,
    "worker": 4,
    "sandbox": 1,
    "web_forms": 1,  # inert HTML structure; no networking or outbound actions
    "egress": 1,
    "fetch_worker": 1,  # the confined public fetch process: the egress gateway's transport, which only performs a request the gateway already checked
    "confinement": 1,
    "backup": 1,
    "device_backup": 1,  # inert authenticated history from the copied registry
    "access_history_backup": 1,  # encrypted audit-only archive; no active access store or network
    "backup_schedule": 1,
    "briefing": 1,
    "briefing_inputs": 5,  # app-specific input ports with exact encrypted priority marks
    "source_watch": 1,
    "photo_earlier": 1,  # what an earlier photo index already found: read-only
    "photo_look": 0,  # what a photo shows, from Apple's on-device recognition; imports nothing of the Core
    "understanding": 0,  # what one item means: pure checks of a model reply, imports nothing of the Core
    "material_monitor": 1,  # pure reviewed material criteria and bounded cadence, no retrieval or action
    "read_audit": 1,  # 27 Dec 2026: append-only, hash-chained read log; standard library only, writes no values (DECISIONS 27 Dec)
    "monitor_queue": 1,  # PRD-4-03 pure read-only queue ordering over monitor entries; standard library only
    "invoice_monitor": 5,  # existing invoice extraction plus current watched snapshot and content-free ledger
    "invoice_monitor_control": 5,  # owner plan lifecycle over the same read-only watcher and metadata state
    "follow_up": 5,  # UC-058 reviewed follow-up plan over watched documents and goal steps; no action port
    "memory": 1,
    "goals": 2,  # UC-051: goals and milestones over the memory store; its reads of citations and grants are passed in
    "fact_proposals": 2,  # PRD-P05: a fact proposed from feedback, held in memory until the owner accepts it
    "keyrestore": 1,
    "storage": 1,
    "state_file": 1,
    "packing": 0,
    "records": 4,
    "finance_calc": 4,
    "trip_weather": 2,  # weather at upcoming trips' destinations: pure, imports only the weather provider interface
    "ledger": 4,  # PRD-4-15: the encrypted store of what every item says; imports access, evidence, rules and understanding
    "entries": 4,  # PRD-4-15: pure linking of ledger facts and exact sums
    "day_glance": 2,  # the day at a glance for Today: pure date and weather wording, imports nothing of the Core
    "insights": 4,  # INS-01: pure card builder over granted inputs; numbers from code
    "pages": 5,  # PAGE-01: pure page builder over granted inputs (insights, health_calc, rules); numbers from code, the page map is policy data
    "health_calc": 4,
    "health_history": 5,  # UC-018: one measure's dated readings, page by page
    "health_export": 4,
    "photo_timeline": 4,
    "photo_folder": 4,  # metadata reader for the photos folder; uses the records layer
    "unified_search": 4,
    "apple_sources": 1,  # read-only Apple Reminders and Notes as files; standard library only
    "skill_calls": 5,  # runs the skill calls the model asks for inside a draft; imports the gate and the registry, nothing above
    "skill_registry": 2,  # validates the model's skill calls; imports only the skills loader
    "skills": 2,  # loads the markdown rules and skills; reads files and imports nothing from the Core
    "chat_plan": 4,  # checks the model's lookup plan; imports nothing from the Core  # one search across sources; uses the photo index and the source indexes
    "photo_index": 4,  # encrypted, metadata-only photos index; uses the photos reader
    "screen_text_mac": 1,  # standard library only (the macOS text capture is injected)
    "speech_mac": 1,  # standard library only (the macOS recogniser is injected)
    "migration": 4,
    "legacy_statement_links": 4,  # private offline membership proof shared with Finance arithmetic
    "legacy_vault": 4,  # offline vault uses the existing migration and backup primitives
    "legacy_set": 4,  # batches the same offline encrypted vault without enabling any source
    "legacy_projects": 5,  # reversible owner-only project creation over the action gateway and edits store
    "recordstore": 4,
    "trip_compare": 4,
    "trip_destination_chat": 4,  # one sentence in chat sets a trip destination: pure parse, one write through the Travel store (recordstore, layer 4)
    "travel_itinerary": 1,  # pure owner itinerary validation and conflict arithmetic
    "travel_research": 2,  # deliberately scoped evidence preparation via service ports
    "trip_packet": 1,  # isolated authenticated packet format, no authority or transport
    "actions": 1,
    "action_plan": 1,  # UC-030: a planned task is checked against the registry and run only through the gateway
    "local_files_bridge": 1,  # owner-chosen folder names and metadata only; loopback with a token
    "loopback_bridge": 1,  # the shared handler for the loopback bridges: token check, JSON, GET routes, POST refused
    "url_policy": 1,  # the one scheme and host check, shared by the browser and sign-in code
    "mail_safety": 1,  # MAIL-12: fixed rules and the local ClamAV daemon; it reads bytes and gives a verdict, nothing else
    "desktop_bridge": 1,  # open app names and window titles only; loopback with a token; no actions
    "desktop_task": 2,  # UC-062: an ordinary task in one chosen window, as approved desktop actions only
    "apple_actions": 1,  # APL-01: create and edit Apple Reminders and Notes, as reversible gateway actions; imports the gateway only
    "desktop_actions": 1,  # DSK-02: click and type in desktop apps, only as approved gateway actions
    "automation_levels": 1,  # PRD-4-13: observe/prepare/reversible/consequential/delegate narrow what the gateway runs
    "speech": 1,  # PRD-4-21: on-device recogniser only, reviewed transcript, typed fallback
    "screen_summary": 1,  # UC-036: one-shot screen summary on explicit owner request; no continuous capture
    "live_mail_evidence": 5,  # provider-backed mail evidence; shared chat and dashboard retrieval, no mailbox index
    "mail_mirror": 5,  # MAIL-01: the encrypted local copy of Gmail, its sync, and the evidence and page reads over it
    "mail_send": 6,  # MAIL-04..06: encrypted drafts and the approved Gmail send
    "mail_safety": 1,  # MAIL-12: the malware check on every message; imports nothing of Atlas
    "mail_attachment_facts": 1,  # INS-01 / PAGE-01: pure attachment facts from stored entries; imports nothing; no network
    "learning": 4,  # encrypted, owner-scoped learning store
    "mail_compose": 2,  # encrypted drafts and approval-gated send (through actions only)
    "occasions": 2,  # UC-024: owner-approved dates, preferences and commitments; prepares drafts, never sends
    "web_task": 2,  # reads first, then every act waits for one approval (through actions only)
    "site_sessions": 5,  # owner-typed sign-in passes, encrypted with a Keychain key; uses the browser engine
    "site_profiles": 5,  # which hosts, ports and paths the browser may visit; public-address check through egress
    "record_actions": 5,
    "native_calendar_block": 4,  # narrow reversible local-calendar action
    "bulk": 5,  # UC-035: bulk changes over the Action Gateway and the edits store
    "connectors": 5,
    "mcp_connector": 5,  # PRD-4-22: named, owner-approved MCP servers as adapters under the connector hub
    "connector_transport": 1,
    "connector_custody": 4,  # offline encryption only; it cannot re-authorize a connection
    "provider_mail_search": 3,  # fixed read-only provider requests; no account or user-selected URL
    "provider_native_search": 1,  # PRD-4-18: fixed read-only calendar, file and work searches over the constrained transport; keeps nothing
    "provider_mail_loopback": 1,  # fixed short-lived IPv4 loopback OAuth callback; no outbound connection
    "gmail_sign_in": 4,  # fixed OAuth sign-in and token renewal over the provider transport
    "provider_mail_oauth": 3,  # one-use PKCE for fixed desktop providers; no listener or persistence
    "provider_mail_connect": 5,  # owner-scoped desktop OAuth lifecycle; no browser launch
    "provider_mail_session": 4,  # scoped in-memory provider links and exact search tickets
    "github_issues": 1,  # read-only adapter uses the constrained connector transport
    "x_timeline": 1,  # fixed, owner-approved paid-provider read adapter; no watcher or write surface
    "booking_quote": 1,
    "purchase_quote": 1,
    "official_letter": 2,  # UC-025: deterministic reading of official letters, renewals and form drafts
    "purchase_compare": 2,  # UC-023: deterministic purchase comparison and return/warranty windows
    "relay": 2,
    "orchestrator": 5,
    "claim_reconciler": 5,  # UC-L10: pure function imported by the orchestrator; no dependency on other layers
    "review": 5,
    "research_settings": 6,
    "chat_internet": 6,  # the owner's "Internet for answers" switch: saved durably; its lookup is the injected public-only search
    "chat_web_tool": 6,  # the chat's web_lookup loop: the model and the search are injected; the personal-data filter and switch come from chat_internet
    "chat_weather_tool": 6,  # the chat's weather_lookup tool loop: the model and the provider are injected; reads the owner's weather settings
    "browser": 5,
    "task_plan": 7,  # UC-061 / UC-062: the Core's checked planning call behind POST /v1/task-plan
    "browser_task": 6,  # UC-061: a natural-language browser task over the browser gate and the Action Gateway
    "web": 6,
    "wikipedia_workflow": 5,  # fixed public read and a query-free action receipt
    "watchers": 1,
    "location_triggers": 1,  # UC-037: owner-enabled place reminders after disclosure; notify only
    "capabilities": 1,
    "updater": 1,
    "health": 5,
    "health_entry": 5,
    "finance_entry": 5,
    "finance_review": 5,  # UC-017: exceptions, matches and scenarios by code over the Finance store and the owner's documents
    "bank_statement": 5,  # FIN-03: owner-chosen CSV/OFX bank statements into Finance records, exact and idempotent
    "devices": 2,
    "maintenance": 9,
    "sync": 5,
    "operations": 6,
    "answer": 5,
    "explain": 5,
    "changes": 5,
    "tasks": 5,
    "service": 6,
    "workspace": 6,  # owner workspace orchestration, not reachable directly from the API edge
    "consent": 6,
    "api": 7,
    "transport": 8,
    "app": 9,
    "host": 9,
    "serve": 9,
    "launcher": 9,
    "macos": 4,
    "browser_engine": 1,
    "browser_worker": 2,
}
SOURCE_TYPE_NAMES = {"documents", "mail", "mail_attachment", "finance", "health"}


def imports(module: str) -> set[str]:
    tree = ast.parse((SRC / f"{module}.py").read_text())
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            found |= {node.module.split(".")[0]} if node.module else {a.name if a.name in LAYER else "__init__" for a in node.names}
    return found


@pytest.mark.criterion(8)
def test_every_module_has_a_layer_and_imports_only_from_below_or_its_own_layer():
    assert {p.stem for p in SRC.glob("*.py")} == set(LAYER)
    for module, layer in LAYER.items():
        for target in imports(module):
            assert target in LAYER and LAYER[target] <= layer, f"{module} (layer {layer}) imports {target} (layer {LAYER.get(target)})"


@pytest.mark.criterion(8)
def test_there_are_no_import_cycles():
    graph = {m: imports(m) for m in LAYER}
    state: dict[str, int] = {}

    def visit(node: str, trail: tuple[str, ...]) -> None:
        assert state.get(node) != 1, f"cycle: {' -> '.join((*trail, node))}"
        if state.get(node) == 2:
            return
        state[node] = 1
        for nxt in graph[node]:
            visit(nxt, (*trail, node))
        state[node] = 2

    for module in graph:
        visit(module, ())


def test_emergency_reader_is_outside_the_core_dependency_graph():
    assert not imports("emergency_packet")
    assert all("emergency_packet" not in imports(module) for module in LAYER)


@pytest.mark.criterion(8)
def test_the_api_and_the_transport_cannot_reach_storage_retrieval_policy_or_a_model_directly():
    forbidden = {
        "tasks",
        "gate",
        "evidence",
        "policy",
        "answer",
        "designation",
        "access",
        "documents",
    }  # consent state is changed by the Core, never reached from the edge
    assert not (imports("api") & forbidden) and not (imports("transport") & (forbidden | {"service"}))
    assert imports("api") <= {
        "contracts",
        "errors",
        "events",
        "identity",
        "read_audit",
        "mail_safety",  # the Mail screen maps a held message to a refusal; mail_safety imports nothing of Atlas
        "reply_proof",
        "service",
        "__init__",
    }  # read_audit: the write-only read log


@pytest.mark.criterion(8)
def test_a_model_is_reachable_only_through_the_gate_and_a_context_is_built_only_there():
    for path in SRC.glob("*.py"):
        text = path.read_text()
        if path.stem not in ("gate", "service"):
            assert ".generate(" not in text, path.name
        if path.stem != "gate":
            assert (
                "ModelContext(" not in text and "_CONTEXT_MINT" not in text and "PermitToken(" not in text.replace("PermitToken(frozenset", "")
            ) or path.stem == "policy"
    assert len(re.findall(r"\.generate\(", (SRC / "service.py").read_text())) == 1
    assert "self._model.generate(token, context" in (SRC / "service.py").read_text()


@pytest.mark.criterion(8)
def test_there_is_one_policy_one_task_store_and_one_pipeline_no_second_copy():
    def classes_with(method: str) -> list[str]:
        out = []
        for path in SRC.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ClassDef) and any(isinstance(n, ast.FunctionDef) and n.name == method for n in node.body):
                    out.append(f"{path.stem}.{node.name}")
        return out

    assert classes_with("decide") == ["policy.PolicyEngine"]
    assert classes_with("transition") == ["tasks.TaskStore"]
    assert classes_with("submit") == ["service.TaskService"]


@pytest.mark.criterion(8)
def test_no_source_type_is_named_in_code_the_policy_is_data():
    for path in SRC.glob("*.py"):
        tree = ast.parse(path.read_text())
        docstrings = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                assert node.value not in SOURCE_TYPE_NAMES, f"{path.name}: the source type {node.value!r} is written in code, not in policy-rules.json"


def _criteria_in_tests() -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}
    for path in sorted(TESTS.glob("test_*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.FunctionDef):
                for deco in node.decorator_list:
                    if isinstance(deco, ast.Call) and getattr(deco.func, "attr", "") == "criterion":
                        found.setdefault(deco.args[0].value, []).append(f"tests/{path.name}::{node.name}")  # type: ignore[attr-defined]
    return found


@pytest.mark.criterion(12)
def test_every_acceptance_criterion_has_at_least_one_test_that_provides_evidence():
    assert sorted(_criteria_in_tests()) == list(range(1, 17))


@pytest.mark.criterion(12)
def test_the_traceability_matrix_names_every_criterion_and_only_tests_that_exist():
    doc = (ROOT / "docs" / "TRACEABILITY.md").read_text()
    existing = {t for tests in _criteria_in_tests().values() for t in tests}
    for number in range(1, 17):
        assert re.search(rf"^\| {number} \|", doc, re.MULTILINE), f"criterion {number} is missing from docs/TRACEABILITY.md"
    named = set(re.findall(r"tests/test_[a-z_]+\.py::test_[a-z0-9_]+", doc))
    assert named and named <= existing, sorted(named - existing)
    for gap in ("G-2", "G-3", "G-5", "G-9", "G-13"):
        assert gap in doc


# ---- canonical documents (docs/genesis): the owner's decisions are applied in place, the roadmap is single, the approval list is closed -------------------
GENESIS = ROOT.parent / "docs" / "genesis"
HISTORICAL = re.compile(
    r"(?i)\b(superseded|historical|as authorised at the time)\b"
)  # a line or a section heading carrying this is a labelled historical record
SUPERSEDED_RULES = {
    "finance-model-exclusion": re.compile(
        r"(?i)((no|never|not|cannot|must not)\b[^.|]{0,80}raw finance|raw finance[^.|]{0,100}(never|outside|excluded|inaccessible|cannot|not visible)|finance enclave)"
    ),
    "health-lock": re.compile(
        r"(?i)(health[^.|]{0,80}(locked by default|remains? locked|is locked|disabled/locked|excluded and locked)|no health access (by default|or unlock)|health (is |remains )?(excluded|locked))"
    ),
    "approval-beyond-the-closed-list": re.compile(
        r"(?i)(privacy-sensitive|confirm (every|each)|only under the consequential-action approval rule"
        r"|approval[^.|]{0,80}(security changes|consequential access|production systems|declarations|signing)"
        r"|(security changes|consequential access changes|production systems|declarations|signing)[^.|]{0,80}approval)"
    ),
}
# Violations the architect has been told about and has not yet corrected: (file, rule, start of the line). The test requires this list to equal what is found,
# so an entry must be deleted in the same change that fixes its line, and nothing new can slip in.
PENDING_DOC_FIXES: list[tuple[str, str, str]] = []
APPROVAL_CATEGORIES = {
    "send outside the Mac": re.compile(r"(?i)\b(send|sending|forward\w*|shar\w+|publish\w*|upload\w*)\b"),
    "spend money": re.compile(r"(?i)\b(spend\w*|pay\w*|purchas\w+|trad\w+|paid booking\w*)\b"),
    "delete without undo": re.compile(r"(?i)(delet\w+|overwrit\w+|destructive migration)"),
    "physical access or safety": re.compile(r"(?i)(unlock|disarm|safety/security|safety or security|physical access)"),
}


def genesis_files() -> list[Path]:
    # Historical evidence is intentionally immutable and may quote decisions that
    # were superseded later. These policy/roadmap assertions apply to canonical
    # current documents, not archived conversations or branch-history reports.
    historical_archives = set(GENESIS.glob("HISTORICAL_*.md"))
    historical_reports = {GENESIS / "BRANCH_HISTORY_RECONCILIATION.md"}
    return [
        *[p for p in sorted(GENESIS.glob("*.md")) if p not in historical_archives | historical_reports],
        ROOT.parent / "CLAUDE.md",
    ]


def stale_phrases() -> list[tuple[str, str, str]]:
    found = []
    for path in genesis_files():
        in_historical_section = False
        for line in path.read_text().splitlines():
            if line.startswith("#"):
                in_historical_section = bool(HISTORICAL.search(line))
            elif not in_historical_section and not HISTORICAL.search(line):
                found += [(path.name, rule, line.strip()[:70]) for rule, pattern in SUPERSEDED_RULES.items() if pattern.search(line)]
    return sorted(set(found))


def section_text(name: str, heading: str) -> str:
    """The text from the heading that matches `heading` to the next heading of the same or a higher level."""
    lines, out, level = (GENESIS / name).read_text().splitlines(), [], 0
    for line in lines:
        if out and line.startswith("#") and len(line) - len(line.lstrip("#")) <= level:
            break
        if not out and line.startswith("#") and re.search(heading, line):
            level = len(line) - len(line.lstrip("#"))
        if level:
            out.append(line)
    return "\n".join(out)


def categories_in(text: str) -> set[str]:
    return {name for name, pattern in APPROVAL_CATEGORIES.items() if pattern.search(text)}


def test_the_owner_decisions_are_applied_in_place_not_only_appended_as_supersession_notes():
    found, pending = stale_phrases(), sorted(PENDING_DOC_FIXES)
    assert found == pending, f"new: {sorted(set(found) - set(pending))}; fixed (delete from PENDING_DOC_FIXES): {sorted(set(pending) - set(found))}"


def test_there_is_exactly_one_delivery_roadmap_and_it_is_in_the_target_architecture():
    stage_tables = [
        (p.name, n) for p in genesis_files() for n, line in enumerate(p.read_text().splitlines(), 1) if re.match(r"^\|\s*Order\s*\|\s*Stage\b", line)
    ]
    assert [name for name, _ in stage_tables] == ["TARGET_ARCHITECTURE.md"], stage_tables
    competing = [
        (p.name, line.strip()[:60])
        for p in genesis_files()
        for line in p.read_text().splitlines()
        if re.search(r"(?i)(release prioritisation|milestone sequence|priority wave|\bwave [1-9]\b)", line) and not HISTORICAL.search(line)
    ]
    assert not competing, f"a second sequence is defined in: {competing}"


def test_every_document_that_states_the_approval_list_states_the_same_closed_list():
    stated = {
        "PRD.md §4.4": section_text("PRD.md", r"4\.4"),
        "DECISIONS.md G-022": next(line for line in (GENESIS / "DECISIONS.md").read_text().splitlines() if line.startswith("| G-022")),
        "USE_CASE_REGISTER.md §7": section_text("USE_CASE_REGISTER.md", r"^## 7\."),
        "INTERNET_AND_NETWORK_POLICY.md §6": section_text("INTERNET_AND_NETWORK_POLICY.md", r"^## 6\."),
    }
    wrong = {where: sorted(set(APPROVAL_CATEGORIES) ^ categories_in(text)) for where, text in stated.items() if categories_in(text) != set(APPROVAL_CATEGORIES)}
    assert not wrong, f"these differ from the four closed categories: {wrong}"


# The approval matrix. No Action Runtime exists yet, so this locks the specification: each row is an action, the effect it has, and whether the owner is asked. When the
# runtime is built, `requires_approval` is replaced by the real decision and the same table drives the real test. Only these effects ever prompt (PRD section 4.4).
PROMPTING_EFFECTS = {"external_send", "spend", "irreversible_delete", "destructive_migration", "physical_security"}
APPROVAL_MATRIX = [  # (action, effect, owner is asked)
    ("read, search, summarise, analyse, compute", "read", False),
    ("draft an email, a letter or a reply", "draft", False),
    ("create or move the owner's own calendar event", "local_change", False),
    ("send a calendar invitation or update", "external_send", True),
    ("create, edit, rename or organise files and notes with undo", "local_change", False),
    ("delete or overwrite with reliable undo", "local_change", False),
    ("delete or overwrite without reliable undo", "irreversible_delete", True),
    ("destructive migration or retiring a legacy store", "destructive_migration", True),
    ("send, forward, reply or post a message outside the Mac", "external_send", True),
    ("share or upload a file or contact data outside the Mac", "external_send", True),
    ("pay, transfer, trade, purchase or place a paid booking", "spend", True),
    ("complete, create or reprioritise a task or reminder", "local_change", False),
    ("ordinary device control (lights, heating, media)", "local_change", False),
    ("unlock an external door, disarm an alarm or disable a safety system", "physical_security", True),
    ("public web search or page fetch with a sanitised query", "read", False),
    ("connect a read-only source after first-run consent", "read", False),
    ("cancel a booking without any external message or payment", "local_change", False),
    ("run a rule the owner stated that only changes local data with undo", "local_change", False),
]


def requires_approval(effect: str) -> bool:
    return effect in PROMPTING_EFFECTS


def register_matrix_rows() -> dict[str, bool]:
    rows = section_text("USE_CASE_REGISTER.md", r"^## 7\.").splitlines()
    cells = [[c.strip() for c in row.strip("|").split("|")] for row in rows if row.startswith("| ") and not row.startswith("| Action") and "---" not in row]
    return {cell[0]: cell[1] == "Yes" for cell in cells if len(cell) >= 2 and cell[1] in ("Yes", "No")}


def test_routine_actions_never_prompt_and_only_the_closed_categories_do():
    wrong = [(action, effect) for action, effect, asked in APPROVAL_MATRIX if requires_approval(effect) != asked]
    assert not wrong, wrong
    assert {effect for _, effect, asked in APPROVAL_MATRIX if asked} == PROMPTING_EFFECTS  # every closed category has a case, and no case adds one
    assert all(effect in PROMPTING_EFFECTS or not asked for _, effect, asked in APPROVAL_MATRIX)


def test_the_prompt_table_in_the_use_case_register_agrees_with_the_matrix_on_every_row_it_has():
    table = register_matrix_rows()
    assert table, "the table in USE_CASE_REGISTER.md section 7 was not found"
    asked_in_register = {action for action, asked in table.items() if asked}
    never_asked_in_register = {action for action, asked in table.items() if not asked}
    for action in asked_in_register:
        assert categories_in(action), f"the register asks for approval on {action!r}, which is not in the closed list"
    for action in never_asked_in_register:
        assert not categories_in(action) or "with reliable undo" in action.lower(), f"{action!r} sounds like a prompting action but is marked No"
    assert any("Create/move own calendar event" in a for a in never_asked_in_register)  # the case the owner objected to is prompt-free


@pytest.mark.criterion(11)
def test_only_the_mlx_adapter_names_the_inference_library_and_no_model_module_can_reach_the_network_or_unpickle():
    forbidden = ("socket", "urllib", "http.client", "requests", "httpx", "aiohttp", "pickle", "marshal", "torch", "transformers", "huggingface_hub")
    for module in ("models", "intelligence", "mlx_runtime", "gguf_runtime", "coverage", "isolated", "worker", "sandbox"):
        tree = ast.parse((SRC / f"{module}.py").read_text())
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
            n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
        }
        assert not {x for x in names if x.split(".")[0] in {f.split(".")[0] for f in forbidden}}, module
    for path in SRC.glob("*.py"):
        text = path.read_text()
        assert 'trust_remote_code": True' not in text and "trust_remote_code=True" not in text, path.name
        if path.stem != "mlx_runtime":
            assert "mlx_lm" not in text and "import mlx" not in text, path.name
        if path.stem != "gguf_runtime":
            assert '_import("llama_cpp")' not in text and "import llama_cpp" not in text, path.name


@pytest.mark.criterion(11)
def test_only_the_egress_gateway_and_the_local_transport_can_open_a_network_connection():
    """Nothing but `egress` (public research, through its checks), `transport` (the local Unix socket server), `confinement` (which tries a connection only to be refused) and `connector_transport` (the owner's own
    connectors, to the address the owner typed) imports anything that can open a socket, speak HTTP or make a request; every other module, including every model module, cannot."""
    connectors = {"socket", "socketserver", "ssl", "http.client", "urllib.request", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "telnetlib"}
    found: set[str] = set()
    for path in SRC.glob("*.py"):
        tree = ast.parse(path.read_text())
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
            n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
        }
        if names & connectors or any(n.startswith(("http.client", "urllib.request")) for n in names):
            found.add(path.stem)
    scanner = (SRC / "mail_safety.py").read_text(encoding="utf-8")
    assert "AF_UNIX" in scanner and "AF_INET" not in scanner and "create_connection" not in scanner  # the scanner is reached on this computer only
    assert found == {"egress", "transport", "confinement", "connector_transport", "relay", "browser_engine", "provider_mail_loopback", "mail_safety"}, (
        found
    )  # connector_transport: owner-addressed connector traffic only; relay: the optional private-network channel for a paired phone (it refuses any address that is not private); browser_engine: the isolated browser worker, whose only connection is to the public address the Core already checked for an allowed host; mail_safety: the Unix socket of the clamd scanner on this computer, never a network address


def test_stage_zero_product_baseline_maps_to_recorded_decisions_without_waiving_later_gates():
    register = (GENESIS / "DECISIONS.md").read_text()
    scope = register.split("## 1A. Stage 0 baseline", 1)[1].split("## 2. Architecture recommendations", 1)[0]
    rows = [line for line in scope.splitlines() if line.startswith("| ") and not line.startswith(("| Baseline", "|---"))]
    assert len(rows) == 7
    baseline_ids = {match for line in rows for match in re.findall(r"\bG-(?:O)?\d{2,3}\b", line)}
    assert {"G-001", "G-003", "G-021", "G-022", "G-024", "G-025", "G-O09", "G-O17"} <= baseline_ids
    cases = {line.split("|")[1].strip(): line for line in register.splitlines() if re.match(r"^\| G-(?:O)?\d{2,3} \|", line)}
    assert baseline_ids <= cases.keys()
    for key in baseline_ids - {"G-023", "G-O09"}:
        assert re.search(r"DECIDED|ACCEPTED BY OWNER", cases[key]), key
    assert "Owner direction" in cases["G-023"] and "Owner answered" in cases["G-O09"]
    for path in re.findall(r"\]\(([A-Z_]+\.md)(?:#[^)]*)?\)", scope):
        assert (GENESIS / path).is_file()
    assert {"PRD.md", "TARGET_ARCHITECTURE.md", "USE_CASE_REGISTER.md", "INTERNET_AND_NETWORK_POLICY.md", "DELIVERY_PROTOCOL.md"} <= set(
        re.findall(r"\]\(([A-Z_]+\.md)(?:#[^)]*)?\)", scope)
    )
    assert "remain open at their specified gate" in scope and "not** authorized, answered, or waived" in scope
    assert "Owner explicitly deferred" in cases["G-O05"]
