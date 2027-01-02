"""The local Gmail copy: full and incremental sync, what is left out, permission and disconnect purge, encrypted storage and exact evidence. Synthetic mail."""

from __future__ import annotations

import base64
import json
import threading
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from atlas_core import mail_safety
from atlas_core.app import Core
from atlas_core.contracts import validate
from atlas_core.evidence import resolve
from atlas_core.ledger import Ledger, MirrorSource
from atlas_core.mail_attachment_facts import stated_amount
from atlas_core.mail_mirror import MailMirror
from atlas_core.rules import load_rules

OWNER, KEY = "owner-1", "k" * 64
RULES = load_rules()
MAIL, FILES = RULES.mail_index_source, RULES.attachment_type


def raw(subject: str, body: str, *, date: str = "Mon, 01 Jun 2026 10:00:00 +0000", html: str = "", attached: tuple[str, str] | None = None) -> bytes:
    message = EmailMessage()
    message["From"], message["Subject"], message["Date"] = "Sample Sender <billing@example.test>", subject, date
    if html:
        message.set_content(html, subtype="html")
    else:
        message.set_content(body)
    if attached:
        message.add_attachment(attached[1].encode(), maintype="text", subtype="plain", filename=attached[0])
    return message.as_bytes()


class Gmail:
    """A synthetic mailbox behind the read-only REST calls the copy makes."""

    def __init__(self) -> None:
        self.messages: dict[str, tuple[bytes, list[str]]] = {}
        self.history: list[dict] = []
        self.fail: int | None = None
        self.requests: list[str] = []
        self.page = 2

    def __call__(self, method: str, url: str, headers: dict, body: object, **_: object) -> tuple[int, bytes]:
        assert method == "GET" and headers["Authorization"] == "Bearer token"
        parts = urlsplit(url)
        path, query = parts.path.split("/users/me/")[1], parse_qs(parts.query)
        self.requests.append(path)
        if self.fail:
            return self.fail, b"{}"
        if path == "profile":
            return 200, json.dumps({"emailAddress": "owner@example.test", "historyId": "1", "messagesTotal": len(self.messages)}).encode()
        if path == "messages":
            assert query["q"] == ["-category:promotions"]
            ids = [i for i, (_, labels) in self.messages.items() if not {"SPAM", "TRASH", "CATEGORY_PROMOTIONS"} & set(labels)]
            start = int(query.get("pageToken", ["0"])[0])
            following = {"nextPageToken": str(start + self.page)} if start + self.page < len(ids) else {}
            return 200, json.dumps({"messages": [{"id": i} for i in ids[start : start + self.page]], **following}).encode()
        if path == "history":
            found, self.history = self.history, []
            return 200, json.dumps({"history": found, "historyId": "2"}).encode()
        identity = path.split("/")[1]
        if identity not in self.messages:
            return 404, b"{}"
        content, labels = self.messages[identity]
        return 200, json.dumps({"raw": base64.urlsafe_b64encode(content).decode(), "labelIds": labels}).encode()


class World:
    """The permission, sign-in and clock the copy is given."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / "mail-mirror.db"
        self.gmail = Gmail()
        self.grants: dict[str, str] = {MAIL: "g1", FILES: "g2"}
        self.connected, self.now = True, 0.0
        self.mirror = self.open()

    def open(self) -> MailMirror:
        return MailMirror(self.path, KEY, clients=self, access=self, link=self, sessions=self, transport=self.gmail, clock=lambda: self.now)

    def active_owner(self) -> str:
        return OWNER

    def is_owner(self, owner: str) -> bool:
        return owner == OWNER

    def grant_id(self, source_type: str) -> str | None:
        return self.grants.get(source_type)

    def ensure(self, *_: object, **__: object) -> None:
        return None

    def link_stamp(self, *_: object) -> int | None:
        return 1 if self.connected else None

    def access(self, *_: object):
        return ("token", lambda: self.connected) if self.connected else None

    def sync(self, steps: int = 12) -> None:
        for _ in range(steps):
            self.mirror.step()


@pytest.fixture
def world(tmp_path: Path):
    value = World(tmp_path)
    yield value
    value.mirror.close()


def fill(world: World) -> None:
    world.gmail.messages = {
        "a": (raw("Water bill", "Your water invoice. Total due: EUR 1,234.56 by 2030-01-05."), ["INBOX", "CATEGORY_PERSONAL"]),
        "b": (
            raw("Garden", "", html="<html><style>p{}</style><body><p>The quince hedge was trimmed</p><p style='display:none'>secretword</p></body></html>"),
            ["INBOX"],
        ),
        "c": (raw("Insurance", "See the attached policy.", attached=("policy.txt", "Policy number sample\n\nAnnual premium total: EUR 410.00")), ["INBOX"]),
        "p": (raw("Sale", "Huge quince sale"), ["CATEGORY_PROMOTIONS"]),
        "s": (raw("Win", "quince prize"), ["SPAM"]),
    }


def test_first_copy_reads_everything_but_promotions_and_spam_with_exact_evidence(world: World) -> None:
    fill(world)
    world.sync()
    report = world.mirror.coverage(MAIL)
    assert (report["searched"], report["total"], report["pending"], report["complete"]) == (3, 3, 0, True)
    assert "Promotions" in report["excluded"]
    assert [p["text"] for p in world.mirror.search(MAIL, "quince") if "quince" in p["text"].lower()] == ["The quince hedge was trimmed"]
    assert not world.mirror.search(MAIL, "secretword")
    for source_type, question in ((MAIL, "water invoice"), (FILES, "annual premium")):
        passages = world.mirror.search(source_type, question)
        assert passages
        for passage in passages:
            evidence = passage["evidence"]
            validate("EvidenceRef", evidence)
            source = world.mirror.get(evidence["source_id"])
            assert source is not None and source.version_sha256 == evidence["version_sha256"]
            assert resolve(evidence, world.mirror) == passage["text"]
    useful = world.mirror.list_useful_mail()
    validate("MailUseful", useful, "1.1")
    assert [item["amount"] for item in useful["items"] if item["kind"] == "bill"] == ["1234.56"]
    assert useful["sync"]["copied"] == useful["sync"]["total"] == 3
    items = list(world.mirror.items(FILES))
    assert len(items) == 1 and "410.00" in items[0][2]
    assert world.mirror.flags(items[0][0]) == (("INBOX",), True)
    assert b"quince" not in world.path.read_bytes()


def test_copy_resumes_after_a_restart_newest_first_and_follows_history(world: World) -> None:
    fill(world)
    world.sync(2)  # one listing page each: interrupted before anything is copied
    assert world.mirror.coverage(MAIL)["pending"] > 0 and not world.mirror.coverage(MAIL)["complete"]
    world.mirror.close()
    world.mirror = world.open()
    world.sync()
    assert world.mirror.coverage(MAIL)["complete"]
    water = world.mirror.search(MAIL, "water invoice")[0]["evidence"]["source_id"]

    world.gmail.messages["d"] = (raw("Dentist", "Appointment with a marmot"), ["INBOX"])
    world.gmail.messages["b"] = (world.gmail.messages["b"][0], ["CATEGORY_PROMOTIONS"])
    del world.gmail.messages["a"]
    world.gmail.history = [
        {"messagesAdded": [{"message": {"id": "d", "labelIds": ["INBOX"]}}]},
        {"labelsAdded": [{"message": {"id": "b", "labelIds": ["CATEGORY_PROMOTIONS"]}, "labelIds": ["CATEGORY_PROMOTIONS"]}]},
        {"messagesDeleted": [{"message": {"id": "a"}}]},
    ]
    world.now = 1000.0
    world.sync(3)
    assert world.mirror.search(MAIL, "marmot")
    assert not world.mirror.search(MAIL, "hedge") and world.mirror.get(water) is None

    world.gmail.messages["b"] = (world.gmail.messages["b"][0], ["INBOX"])
    world.gmail.history = [{"labelsRemoved": [{"message": {"id": "b", "labelIds": ["INBOX"]}, "labelIds": ["CATEGORY_PROMOTIONS"]}]}]
    world.now = 2000.0
    world.sync(3)
    assert world.mirror.search(MAIL, "hedge")


def test_offline_and_busy_are_reported_and_the_copy_stays_readable(world: World) -> None:
    fill(world)
    world.sync()
    world.gmail.fail, world.now = 429, 1000.0
    assert world.mirror.step() >= 2.0
    report = world.mirror.coverage(MAIL)
    assert report["coverage_limited"] and not report["complete"] and report["searched"] == 3
    assert world.mirror.search(MAIL, "water invoice")


def test_withdrawn_grants_and_disconnect_delete_the_copy(world: World) -> None:
    fill(world)
    world.sync()
    del world.grants[FILES]
    assert not world.mirror.search(FILES, "premium") and world.mirror.list_mail_attachments()["state"] == "not_connected"
    world.sync(1)
    world.grants[FILES] = "g3"
    world.sync()
    assert world.mirror.search(FILES, "premium")
    del world.grants[MAIL]
    assert not world.mirror.search(MAIL, "water") and not world.path.exists()
    world.grants[MAIL] = "g4"
    world.sync()
    world.mirror.purge()  # what a disconnect calls
    assert not world.path.exists() and world.mirror.coverage(MAIL)["total"] == 0


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("Subtotal 100.00 VAT 19.00% Total due: EUR 119.00 on 2030.01.05", "119.00"),
        ("Total amount payable: -45,10 €", "-45.10"),
        ("Balance due Rs. 12,500", "12500.00"),
        ("Total: 1.234,56 EUR", "1234.56"),
        ("Date 12.03.2026 and 19.00 % tax", None),
        ("Total 10.00\nTotal 12.00", None),
    ],
)
def test_only_the_labelled_total_is_an_amount(text: str, amount: str | None) -> None:
    found = stated_amount(text)
    assert (None if found is None else found[0]) == amount


def _scan(data: bytes) -> str | None:
    return "Test.Signature" if b"marmot-virus" in data else None


def test_a_mail_that_fails_the_malware_check_is_held_back_everywhere(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mail_safety, "scan_now", _scan)
    world.gmail.messages = {
        "bad": (raw("Your invoice", "Total due: EUR 9.00 marmot-virus"), ["INBOX"]),
        "html": (raw("Offer", "", html="<p>quince</p><!-- marmot-virus -->"), ["INBOX"]),
        "file": (raw("Papers", "see file", attached=("notes.txt", "marmot-virus")), ["INBOX"]),
        "good": (raw("Water bill", "Total due: EUR 12.00"), ["INBOX"]),
    }
    world.sync()
    assert not world.mirror.search(MAIL, "quince") and not world.mirror.search(MAIL, "file")
    assert len(list(world.mirror.items(MAIL))) == 1 and not list(world.mirror.items(FILES))
    assert world.mirror.coverage(MAIL)["failed_reasons"] == {"blocked": 3}
    listed = world.mirror.screen_list("recent")
    validate("MailList", listed, "1.1")
    held = [m for m in listed["messages"] if "held" in m]
    assert len(held) == 3 and all(m["held"].startswith("Blocked: ") and not m["snippet"] and not m["attachments"] and m["needs"] is None for m in held)
    assert [m["subject"] for m in world.mirror.screen_list("needs_you")["messages"]] == ["Water bill"]
    for entry in held:
        opened = world.mirror.screen_open(entry["id"])
        validate("MailMessage", opened, "1.1")
        assert opened["text"] == ""
    assert b"marmot-virus" not in world.path.read_bytes()


def test_mail_waits_while_the_scanner_is_down_and_is_read_once_it_answers(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(_data: bytes) -> str | None:
        raise mail_safety.ScannerUnavailable("no_scanner")

    monkeypatch.setattr(mail_safety, "scan_now", down)
    world.gmail.messages = {"a": (raw("Water bill", "Total due: EUR 12.00"), ["INBOX"])}
    world.sync()
    listed = world.mirror.screen_list("recent")
    assert listed["scanner"] == "not_running" and listed["messages"][0]["held"] == "Not checked yet" and not world.mirror.search(MAIL, "total")
    monkeypatch.setattr(mail_safety, "scan_now", lambda _data: None)
    world.now = 1000.0
    world.sync()
    listed = world.mirror.screen_list("recent")
    assert listed["scanner"] == "running" and "held" not in listed["messages"][0] and world.mirror.search(MAIL, "total")


def test_the_mail_screen_lists_opens_and_hands_over_one_checked_file(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    fill(world)
    world.sync()
    listed = world.mirror.screen_list("recent", "insurance", 10)
    validate("MailList", listed, "1.1")
    (entry,) = listed["messages"]
    assert listed["status"] == "ready" and listed["synced"] == listed["total"] == 3
    (file,) = entry["attachments"]
    assert (file["name"], file["mime"]) == ("policy.txt", "text/plain") and file["size"] > 0
    got = world.mirror.screen_attachment(entry["id"], file["part"])
    validate("MailAttachment", got, "1.1")
    assert b"Annual premium" in base64.b64decode(got["data_base64"])
    assert world.mirror.screen_attachment(entry["id"], "99") is None
    monkeypatch.setattr(mail_safety, "scan_now", lambda _data: "Now.Known")
    mail_safety.forget_verdicts()
    with pytest.raises(mail_safety.MailHeld):
        world.mirror.screen_attachment(entry["id"], file["part"])
    world.grants.clear()  # disconnecting withdraws the grants
    assert world.mirror.screen_list("recent")["status"] == "off" and world.mirror.screen_open(entry["id"]) is None


def test_the_ledger_reads_every_copied_mail_and_file_and_forgets_them_with_the_copy(world: World, tmp_path: Path) -> None:
    fill(world)
    world.sync()
    access = type("Access", (), {"permitted": lambda self, source: source in world.grants})()
    ledger = Ledger(tmp_path / "ledger.db", KEY, {kind: MirrorSource(world.mirror, kind) for kind in (MAIL, FILES)}, access=access)
    windows: list[str] = []

    def reader(_source: str, window: str, _tier: str) -> str:
        windows.append(window)
        return json.dumps({"facts": [{"kind": "bill", "amount": "1,234.56", "due": "2030-01-05"}] if "1,234.56" in window else []})

    assert ledger.sync(MAIL) and ledger.sync(FILES)
    while ledger.step(reader, small=False):
        pass
    coverage = ledger.coverage({MAIL, FILES})
    assert (coverage[MAIL]["read"], coverage[FILES]["read"], coverage[MAIL]["waiting"]) == (3, 1, 0)
    assert any("410.00" in window for window in windows) and not any("quince sale" in window.lower() for window in windows)
    [row] = ledger.rows({MAIL, FILES})
    assert (row.amount, row.due) == ("1234.56", "2030-01-05")
    assert row.version_sha256 == world.mirror.get(row.source_id).version_sha256
    world.mirror.purge()
    ledger.purge(MAIL)
    ledger.purge(FILES)
    assert ledger.rows({MAIL, FILES}) == []
    ledger.close()


def test_a_waiting_message_is_offered_for_a_reply_once_and_a_put_aside_one_no_longer_waits(world: World) -> None:
    fill(world)
    world.gmail.messages["q"] = (raw("Saturday", "Could you let me know whether you can come on Saturday?"), ["INBOX", "CATEGORY_PERSONAL"])
    world.sync()
    found = world.mirror.next_to_answer()
    assert found is not None and "Subject: Saturday" in found[1] and "come on Saturday" in found[1]
    assert world.mirror.mark("prepared", found[0]) and world.mirror.next_to_answer() is None  # written once, never again
    waiting = [m["subject"] for m in world.mirror.screen_list("needs_you")["messages"]]
    assert "Saturday" in waiting
    assert world.mirror.mark("dismissed", found[0])
    assert "Saturday" not in [m["subject"] for m in world.mirror.screen_list("needs_you")["messages"]]
    with pytest.raises(ValueError):
        world.mirror.mark("msg", found[0])
    world.grants.clear()
    assert world.mirror.next_to_answer() is None and not world.mirror.mark("dismissed", found[0])


def test_the_core_writes_one_reply_ahead_and_waits_while_a_question_is_running() -> None:
    saved, marked = [], []
    waiting = [("src-1", "From: Sam\nSubject: Saturday\n\nCan you come?")]
    core = SimpleNamespace(
        mail_mirror=SimpleNamespace(next_to_answer=lambda: waiting.pop() if waiting else None, mark=lambda *a: marked.append(a)),
        mail_outbox=SimpleNamespace(save=saved.append),
        service=SimpleNamespace(write_reply=lambda mail: "Yes, I can."),
        _reply_again_at=0.0,
        _foreground_requested=lambda: True,
        _host_pressure="normal",
        _stop=threading.Event(),
    )
    Core._prepare_replies(core)
    assert not saved  # a question comes first
    core._foreground_requested = lambda: False
    Core._prepare_replies(core)
    Core._prepare_replies(core)
    assert saved == [{"reply_to": "src-1", "body": "Yes, I can."}] and marked == [("prepared", "src-1")]


def test_new_mail_is_looked_for_at_the_chosen_frequency_and_when_asked(tmp_path):
    looked = []
    held = [None]
    mirror = MailMirror(
        tmp_path / "m.db", "0" * 64, clients=None, access=None, link=None, sessions=None, transport=None, clock=lambda: 10.0, every=lambda: held[0]
    )
    mirror._link = type("L", (), {"link_stamp": lambda *_: 1})()
    mirror._checked_link, mirror._history_at = 1, 0.0
    mirror._state = lambda key: "done" if key == "listed" else "x"
    mirror._files_grant = mirror._recheck = lambda current: None
    mirror._copy_batch = lambda token, current: False
    mirror._history = lambda token, current: looked.append(1)
    for every, asked, expected in ((None, False, 0), (60.0, False, 0), (5.0, False, 1), (None, True, 2), (None, False, 2)):
        held[0] = every
        if asked:
            mirror.look_now()
        mirror._sync("owner", "grant", "token", lambda: True)
        assert len(looked) == expected
