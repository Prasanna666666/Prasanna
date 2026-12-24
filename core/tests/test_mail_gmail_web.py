"""Gmail search on the local website (MAIL-09 in docs/REQUIREMENTS.md). Synthetic mail and a fake Gmail transport only: no real account, no network."""

import base64
import json
import re
import sys
import threading
from email.message import EmailMessage
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atlas_chat_web
import atlas_core_link
import atlas_web
from atlas_mail_gmail_web import question_words, read_page, search_page
from test_app import World
from test_web_compare_and_filters import Website

from atlas_core.mail import InMemoryMailbox
from atlas_core.provider_mail_connect import ProviderMailConnect
from atlas_core.provider_mail_oauth import MailCredentials
from atlas_core.provider_mail_search import ProviderMailSearch
from atlas_core.provider_mail_session import ProviderMailSession

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
ALWAYS = lambda: True  # noqa: E731


def synthetic_raw(subject: str, body: str) -> str:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "sender@example.com"
    message["To"] = "owner@example.com"
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")


def make_connect(messages: dict[str, str], *, status: int = 200) -> ProviderMailConnect:
    """A connected fake Gmail: search returns the given ids; each id's raw message is served on fetch."""

    def transport(method, path, headers, body, *, require_public, before_send):
        if "/messages?" in path:
            return status, json.dumps({"messages": [{"id": i} for i in messages]}).encode()
        identity = path.split("/messages/")[1].split("?")[0]
        return status, json.dumps({"id": identity, "raw": messages[identity]}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(transport=transport))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    return ProviderMailConnect(sessions)


def test_a_search_lists_the_synthetic_messages_and_each_opens_as_text():
    connect = make_connect({"msg1": synthetic_raw("Synthetic subject", "Synthetic body text."), "msg2": synthetic_raw("Second", "Another line.")})
    page = search_page(connect, {"q": ["synthetic"]}).decode()
    assert "2 message(s) found" in page and "Message 1" in page and "Message 2" in page
    ticket = page.split("ticket=")[1].split("&amp;")[0]
    shown = read_page(connect, {"ticket": [ticket], "n": ["1"]}).decode()
    assert "Synthetic subject" in shown and "Synthetic body text." in shown


def test_a_message_the_owner_never_searched_for_is_refused():
    connect = make_connect({"msg1": synthetic_raw("A", "B")})
    search_page(connect, {"q": ["x"]})
    page = read_page(connect, {"ticket": ["nope"], "n": ["1"]}).decode()
    assert "Search again" in page


def test_no_connection_says_so_and_sends_nothing():
    sessions = ProviderMailSession(ProviderMailSearch(transport=lambda *a, **k: (200, b"{}")))
    page = search_page(ProviderMailConnect(sessions), {"q": ["synthetic"]}).decode()
    assert "Gmail is not connected on this computer" in page


def test_quotes_and_backslashes_are_refused_before_any_request():
    calls = []
    sessions = ProviderMailSession(ProviderMailSearch(transport=lambda *a, **k: calls.append(a) or (200, b"{}")))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    page = search_page(ProviderMailConnect(sessions), {"q": ['say "hi"']}).decode()
    assert "Use plain words" in page and calls == []


def test_a_provider_error_is_a_plain_message_not_a_body_dump():
    connect = make_connect({}, status=500)
    page = search_page(connect, {"q": ["synthetic"]}).decode()
    assert "Gmail could not complete that" in page and "syntheticToken" not in page


def test_an_empty_result_and_an_invalid_link_are_clear():
    connect = make_connect({})
    assert "No messages match" in search_page(connect, {"q": ["nothing"]}).decode()
    assert "not valid" in read_page(connect, {"ticket": [""], "n": ["1"]}).decode()
    assert "not valid" in read_page(connect, {"ticket": ["x"], "n": ["99"]}).decode()


def test_search_text_is_escaped_on_the_page():
    connect = make_connect({})
    page = search_page(connect, {"q": ["<b>x</b>"]}).decode()
    assert "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page


# ---- MAIL-01 / MAIL-02 / UC-047 / PRD-Q05: the connected mail on ordinary Home, through the real website handler -------------------------------


def original(sender: str, date: str, subject: str, body: str, *, attachment: bool = False) -> str:
    message = EmailMessage()
    message["From"], message["Date"], message["Subject"], message["To"] = sender, date, subject, "owner@example.invalid"
    message.set_content(body)
    if attachment:
        message.add_attachment(b"synthetic", maintype="application", subtype="octet-stream", filename="sheet.bin")
    return base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")


THREE = {
    "idA1": original("Zed <zed@example.invalid>", "Mon, 02 Mar 2026 09:00:00 +0000", "Boiler service", "The boiler service is booked."),
    "idB2": original(
        "Amy <amy@example.invalid>",
        "Wed, 01 Apr 2026 09:00:00 +0000",
        "Re: visit",
        "Service went well for the boiler.\n\nOn Tue, Zed wrote:\n> Pay the boiler deposit of EUR 40 today.",
        attachment=True,
    ),
    "idC3": original("Mia <mia@example.invalid>", "Fri, 01 May 2026 09:00:00 +0000", "Quote", "The boilers service list is attached."),
}


class Home:
    def __init__(self, docs: Path, connect: ProviderMailConnect) -> None:
        self.site = atlas_web.Site(docs)
        self.site.mail_connect = connect
        handler = type("MailHomeHandler", (atlas_web.Handler,), {"site": self.site})
        self.server = atlas_web.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, path: str, form: dict[str, str] | None = None) -> str:
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        headers = {"Cookie": f"{atlas_web.COOKIE}={self.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        connection.request("GET" if form is None else "POST", path, None if form is None else urlencode(form), headers)
        reply = connection.getresponse()
        body = reply.read().decode()
        connection.close()
        assert reply.status == 200, (reply.status, body)
        return body

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.site.close()


def three(tmp_path, paths: list[str] | None = None) -> Home:
    """A provider that returns all three messages whatever is asked, so every narrowing seen on the page is Atlas's own."""

    def transport(method, path, headers, body, *, require_public, before_send):
        if paths is not None:
            paths.append(path)
        if "/messages?" in path:
            return 200, json.dumps({"messages": [{"id": i} for i in THREE]}).encode()
        identity = path.split("/messages/")[1].split("?")[0]
        return 200, json.dumps({"id": identity, "raw": THREE[identity]}).encode()

    sessions = ProviderMailSession(ProviderMailSearch(transport=transport))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    return Home(docs, ProviderMailConnect(sessions))


def ids(page: str) -> list[str]:
    return re.findall(r"Gmail message ID (\w+)", page)


def test_home_searches_the_connected_mail_with_exact_words_sort_and_filters(tmp_path):
    paths: list[str] = []
    web = three(tmp_path, paths)
    try:
        assert "Search your connected Gmail" in web.call("/home") and paths == []  # opening Home reads no mail

        def search(query: str, **fields: str) -> tuple[list[str], str]:
            page = web.call("/chat", {"q": query, "mail_search": "1", **fields})
            return ids(page), page

        found, page = search("BOILER service")
        assert found == ["idB2", "idA1"] and "2 match(es) among 3 message(s) read" in page  # "boilers" is not the word
        assert "q=BOILER+service" in paths[0]
        assert search('"boiler service"')[0] == ["idA1"]
        assert search("service -deposit")[0] == ["idC3", "idA1"]
        assert search("service", mail_sort="sender", mail_order="asc")[0] == ["idB2", "idC3", "idA1"]
        assert search("service", mail_sort="subject", mail_order="asc")[0] == ["idA1", "idC3", "idB2"]
        assert search("service", mail_order="asc")[0] == ["idA1", "idB2", "idC3"]
        assert search("service", mail_sender="MIA@")[0] == ["idC3"]
        assert search("service", mail_since="2026-03-15", mail_until="2026-04-15")[0] == ["idB2"]
        found, page = search("service", mail_attachments="1")
        assert found == ["idB2"] and "1 match(es) among 3 message(s) read" in page
        assert "not a valid day" in search("service", mail_since="2026-13-40")[1]
        assert "only exclusions" in search("-deposit")[1]
    finally:
        web.close()


def test_a_result_keeps_the_stored_sender_apart_from_quoted_earlier_text(tmp_path):
    web = three(tmp_path)
    try:
        page = web.call("/chat", {"q": "deposit", "mail_search": "1"})
        assert ids(page) == ["idB2"] and "Stored sender (From header): Amy &lt;amy@example.invalid&gt;" in page
        quoted = page.split("Quoted or forwarded earlier email (Atlas does not say who wrote it)</small><br>")[1].split("</p>")[0]
        assert "Pay the boiler deposit of EUR 40 today." in quoted and "Amy" not in quoted
        assert "Zed &lt;" not in page  # no author is inferred for the quoted words
    finally:
        web.close()


def test_an_ask_with_nothing_indexed_looks_up_mail_and_documents_and_indexes_nothing(tmp_path):
    paths: list[str] = []
    web = three(tmp_path, paths)
    (web.site.docs / "boiler.txt").write_text("The deposit for the boiler was EUR 40.\n", encoding="utf-8")
    try:
        page = web.call("/chat", {"q": "What was the boiler deposit?", "also_gmail": "1"})
        assert question_words("What was the boiler deposit?") == ["boiler", "deposit"]
        assert "Sent to Gmail: boiler OR deposit" in page and ids(page) == ["idC3", "idB2", "idA1"][1:]
        assert "Pay the boiler deposit of EUR 40 today." in page and "The boiler service is booked." in page
        assert "<strong>boiler.txt</strong><small> line 1</small>" in page and "The deposit for the boiler was EUR 40." in page
        assert len([p for p in paths if "/messages?" in p]) == 1 and len(paths) == 4  # one search and only the returned messages
        assert sorted(p.name for p in web.site.docs.iterdir()) == ["boiler.txt"]
    finally:
        web.close()


def test_an_unticked_ask_sends_nothing_to_gmail(tmp_path):
    paths: list[str] = []
    web = three(tmp_path, paths)
    try:
        home = web.call("/home")
        box = re.search(r"<input[^>]*name='also_gmail'[^>]*>", home)
        assert box and "checked" not in box[0] and "Also look in my Gmail" in home and "words of your question are sent to Gmail" in home
        connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=30)
        headers = {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        connection.request("POST", "/chat", urlencode({"q": "What was the boiler deposit?"}), headers)
        reply = connection.getresponse()
        reply.read()
        connection.close()
        assert reply.status == 303 and paths == []  # the ordinary Ask, with no call to Gmail
        web.site.mail_connect.disconnect("owner", "gmail")
        assert "also_gmail" not in web.call("/home")
    finally:
        web.close()


def test_a_slow_provider_lookup_does_not_hold_up_another_local_ask(tmp_path):
    entered, release, answers = threading.Event(), threading.Event(), []

    def transport(method, path, headers, body, *, require_public, before_send):
        entered.set()
        assert release.wait(30)
        return 200, b"{}"

    sessions = ProviderMailSession(ProviderMailSearch(transport=transport))
    sessions.install("owner", MailCredentials("gmail", SCOPE, 10**12, "syntheticToken", None), owner_current=ALWAYS)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "lease.txt").write_text("The synthetic rent is EUR 425.\n", encoding="utf-8")
    web = Home(docs, ProviderMailConnect(sessions))
    waiting = threading.Thread(target=lambda: answers.append(web.call("/chat", {"q": "boiler deposit", "also_gmail": "1"})), daemon=True)
    try:
        waiting.start()
        assert entered.wait(10)
        page = web.call("/chat", {"q": "rent", "search_only": "1"})
        assert "The synthetic rent is EUR 425." in page and waiting.is_alive() and answers == []
    finally:
        release.set()
        waiting.join(30)
        web.close()
    assert "No message Gmail returned holds these words." in answers[0]


def test_disconnecting_while_messages_are_read_shows_none_of_them(tmp_path):
    web = three(tmp_path)
    connect = web.site.mail_connect
    real = connect.original

    def then_disconnect(*args, **kwargs):
        result = real(*args, **kwargs)
        if args[3] == 3:
            connect.disconnect("owner", "gmail")
        return result

    connect.original = then_disconnect
    try:
        page = web.call("/chat", {"q": "service", "mail_search": "1"})
        assert "Gmail is not connected on this computer" in page and ids(page) == [] and "boiler" not in page.split("<form")[0]
    finally:
        web.close()


def test_the_mail_page_says_gmail_is_connected(tmp_path):
    web = three(tmp_path)
    try:
        assert "Gmail is connected on this computer" in web.call("/mail")
    finally:
        web.close()


def test_the_indexed_home_answer_shows_the_stored_sender_apart_from_quoted_earlier_text(tmp_path):
    """UC-047 on the ordinary indexed Home answer and its source page: the stored From header, and no author for quoted earlier words."""
    quoted = "Pay the synthetic boiler deposit of EUR 40 today"
    message = {
        "message_id": "quoted-1",
        "sender": "Amy Synthetic <amy@example.invalid>",
        "date": "2026-03-14T09:30:00+00:00",
        "subject": "Synthetic boiler",
        "body": f"Please see below.\n\nOn Tuesday Zed wrote:\n{quoted}.\n",
    }
    world = World(tmp_path, mail=True)
    world.clients.register("client-mac-0001", world.key.public_key(), owner=True)
    world.mailbox = InMemoryMailbox([message])
    world.runtime.current = "boiler"
    world.runtime.scripts["boiler"] = {"mode": "honest", "answer": quoted + ".", "quote": quoted, "lang": "en"}
    core = world.build()
    core.start()
    web = None
    try:
        world.enable(core, "mail")
        world.wait_indexed(core, "mail")
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        task_id = atlas_chat_web.start(link, "synthetic boiler deposit?")
        for _ in range(600):
            if link.task(task_id, "")["state"] in atlas_chat_web.TERMINAL:
                break
            threading.Event().wait(0.05)
        page = web.call("GET", "/home?task=" + task_id)
        assert "Stored sender (From header): Amy Synthetic &lt;amy@example.invalid&gt;" in page
        assert "Quoted or forwarded earlier email (Atlas does not say who wrote it)" in page and "Zed &lt;" not in page
        passages = [link.citation(task_id, n) for n in range(len(link.task(task_id, "answer")["citations"]))]
        index = next(n for n, p in enumerate(passages) if quoted in p["text"])
        assert passages[index]["location"] == {"kind": "earlier_message"} and "Amy" not in passages[index]["text"]
        source = web.call("GET", f"/source?task={task_id}&n={index}")
        sender = source.split("Stored sender (From header):</strong> ")[1].split("</p>")[0]
        assert sender == "Amy Synthetic &lt;amy@example.invalid&gt;"
        assert "Quoted or forwarded earlier email (Atlas does not say who wrote it)" in source
        assert "Stored sender (From header of this message)" not in source  # shown once, on its own line, not inside the Why text
    finally:
        if web:
            web.close()
        world.close()
