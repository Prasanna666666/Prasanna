"""UC-L07, UC-L24, UC-044 and PRD-Q05 as ordinary website workflows: the real handler on a real socket over a real Core, synthetic data only.
No test reaches the Internet: the public network is a switchable fake."""

from __future__ import annotations

import re
import sys
import threading
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_chat_web
import atlas_core_link
import atlas_mail_web
import atlas_web
from test_app import World, atlas_client
from test_internet_unavailable import PUBLIC, Network
from test_memory import MemoryWorld
from test_web_compare_and_filters import Website, _indexed

from atlas_core import contracts
from atlas_core.egress import EgressGateway
from atlas_core.storage import GIB

PROVIDER = "https://search.example.invalid/?q={query}"
QUESTION = "synthetic boiler service cost?"
CITED = "The synthetic boiler service costs EUR 80"


class Disk:
    def __init__(self) -> None:
        self.free = 900 * GIB

    def __call__(self, _path: Path) -> tuple[int, int, int]:
        return 1000 * GIB, 1000 * GIB - self.free, self.free


def _world(tmp_path, *, manual: bool = False, **extra):
    """A running Core with one permitted, indexed synthetic document. `manual`: the test drives the Core's rounds with `tick`."""
    world = MemoryWorld(tmp_path, **extra)
    (world.docs / "boiler.txt").write_text(CITED + ".\n", encoding="utf-8")
    world.runtime.current = "boiler"
    world.runtime.scripts["boiler"] = {"mode": "honest", "answer": CITED + ".", "quote": CITED, "lang": "en"}
    core = _start(world, manual=manual)
    world.enable(core, "documents")
    _indexed(core, "documents")
    link = atlas_core_link.CoreLink(world.client())
    return world, core, link, Website(world.docs, link)


def _start(world, *, manual: bool):
    core = world.build()
    if manual:  # no background rounds: nothing runs until the test calls tick
        core._work = lambda: None
        core._maintenance_loop = lambda: None
    core.start()
    return core


def _ask(web: Website, question: str = QUESTION, **extra: str) -> str:
    """The Home form as the browser posts it; returns the task id from the redirect."""
    connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=30)
    headers = {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
    connection.request("POST", "/chat", urlencode({"q": question, **extra}), headers)
    reply = connection.getresponse()
    reply.read()
    location = reply.getheader("Location") or ""
    connection.close()
    assert reply.status == 303
    return parse_qs(urlsplit(location).query)["task"][0]


def _finished_page(web: Website, link, task_id: str) -> str:
    waited = threading.Event()
    for _ in range(600):
        if link.task(task_id, "")["state"] in atlas_chat_web.TERMINAL:
            return web.call("GET", "/home?task=" + task_id)
        waited.wait(0.05)
    raise AssertionError("the question did not finish")


# ---- UC-L07: the local answer stays; the optional public lookup is marked unavailable -------------------------------------------------------


def test_home_keeps_the_local_citation_while_the_explicit_public_lookup_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(atlas_web, "INTERNET_SEARCH_TEMPLATE", PROVIDER)
    world, core, link, web = _world(tmp_path)
    network = Network()
    core.public_research._make = lambda endpoint: EgressGateway(network.transport, search_url=endpoint, resolve=network.resolve, clock=world.clock)
    try:
        assert "action='/lookup'" not in web.call("GET", "/home")  # offered only after the owner turns public lookups on
        connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=30)
        connection.request("POST", "/internet/connect", "", {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Length": "0"})
        assert connection.getresponse().status == 303
        connection.close()
        task_id = _ask(web)
        local = _finished_page(web, link, task_id)
        assert CITED in local and "class='citations'" in local and "action='/lookup'" in local
        assert network.lookups == 0 and network.transport.calls == []  # an ordinary question looks nothing up

        network.drop()
        page = web.call("POST", "/lookup", {"task": task_id, "lookup": "museum opening hours"})
        assert "Public lookup: unavailable" in page and "cannot reach the Internet" in page
        assert "class='citations'" in page and CITED in page and "Public lookup result" not in page
        assert network.lookups == 1 and network.transport.calls == []

        network.up, network.transport.fail = True, False
        found = web.call("POST", "/lookup", {"task": task_id, "lookup": "museum opening hours"})
        assert "Public lookup result" in found and "museum opens at nine" in found and "not part of your answer" in found
        assert CITED in found and network.transport.calls == [PROVIDER.replace("{query}", "museum%20opening%20hours")]  # only the typed words
        assert network.resolve("search.example.invalid") == [PUBLIC]

        long = web.call("POST", "/lookup", {"task": task_id, "lookup": "x" * 257})
        assert "Nothing was looked up" in long and len(network.transport.calls) == 1
    finally:
        web.close()
        world.close()


# ---- UC-L24: host pressure and recovery -------------------------------------------------------------------------------------------------------


def test_under_host_pressure_a_question_goes_first_pending_work_is_shown_and_it_resumes(tmp_path):
    disk = Disk()
    world, core, link, web = _world(tmp_path, manual=True, disk_usage=disk)
    owner = world.client()

    def pressure(level: str) -> None:
        assert owner.post_json("/v1/app/host-pressure", {"pressure": level}) == {"pressure": level}

    try:
        index = core.indexes["documents"]
        for number in range(3):
            (world.docs / f"later{number}.txt").write_text(f"Synthetic later note {number}.\n", encoding="utf-8")
        index.scan()  # listed, not yet taken in
        background = core.service.highlights()["task_id"]
        pressure("critical")
        task_id = _ask(web)
        waiting = web.call("GET", "/home?task=" + task_id)
        assert "Thinking. The answer appears here" in waiting and "Waiting: 3." in web.call("GET", "/home")

        core.tick()
        page = web.call("GET", "/home?task=" + task_id)
        assert CITED in page and "class='citations'" in page
        assert core.tasks.record(background)["state"] == "queued"  # held, though it was asked for first
        assert "Taking in new items is paused: the computer is low on memory." in page and "disk is nearly full" not in page
        assert "Waiting: 3." in page and link.fetch("/v1/index/status")["paused"] == "memory_pressure"

        pressure("normal")
        disk.free = 1 * GIB
        core.tick()
        full = web.call("GET", "/home")
        assert "Taking in new items is paused: the disk is nearly full." in full and "low on memory" not in full

        disk.free = 900 * GIB
        for _ in range(10):
            core.tick()
            if index.coverage()["pending"] == 0 and core.tasks.record(background)["state"] != "queued":
                break
        recovered = web.call("GET", "/home")
        assert "Waiting: 0." in recovered and "is paused" not in recovered
        assert core.tasks.record(background)["state"] in atlas_chat_web.TERMINAL
    finally:
        web.close()
        world.close()


# ---- UC-044: the storage card on Settings -----------------------------------------------------------------------------------------------------


def test_settings_shows_cache_size_and_a_queued_rebuild_that_recovers_after_a_restart(tmp_path):
    disk = Disk()
    world, core, _link, web = _world(tmp_path, manual=True, disk_usage=disk)
    original = world.docs / "boiler.txt"
    before = original.read_bytes()
    try:
        card = web.call("GET", "/settings")
        assert re.search(r"Documents search index: [0-9.]+ (KiB|MiB), no rebuild asked for\.", card)
        assert "Search indexes:" in card and "Atlas does not count their size here" in card

        disk.free = 1 * GIB
        queued = world.client().post_json("/v1/storage/rebuild-index", {"source_type": "documents"})
        assert queued == {"source_type": "documents", "state": "queued"}
        core.tick()
        card = web.call("GET", "/settings")
        assert "critically low on space" in card and "rebuild queued; it starts when there is enough free disk space" in card
        assert "action='/storage" not in card and list(core.indexes["documents"].search("documents", "boiler"))

        web.close()
        assert core.close()
        core = _start(world, manual=True)
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        assert "rebuild queued" in web.call("GET", "/settings")

        disk.free = 900 * GIB
        for _ in range(10):
            core.tick()
            if core.indexes["documents"].rebuild_state() == "finished":
                break
        card = web.call("GET", "/settings")
        assert "rebuild finished" in card and "There is enough free space" in card
        assert list(core.indexes["documents"].search("documents", "boiler")) and original.read_bytes() == before
    finally:
        web.close()
        world.close()


def test_the_owner_asks_for_a_cache_rebuild_on_settings_and_it_finishes_after_low_space_and_a_restart(tmp_path):
    disk = Disk()
    world, core, _link, web = _world(tmp_path, manual=True, disk_usage=disk)

    def originals() -> dict[str, bytes]:
        return {str(p.relative_to(world.docs)): p.read_bytes() for p in sorted(world.docs.rglob("*")) if p.is_file()}

    def press(source: str) -> str:
        """The storage card's form as the browser posts it; returns the notice carried by the redirect."""
        connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=30)
        headers = {"Cookie": f"{atlas_web.COOKIE}={web.site.token}", "Content-Type": "application/x-www-form-urlencoded"}
        connection.request("POST", "/settings/rebuild-cache", urlencode({"source_type": source}), headers)
        reply = connection.getresponse()
        reply.read()
        location = reply.getheader("Location") or ""
        connection.close()
        assert reply.status == 303
        return parse_qs(urlsplit(location).query)["notice"][0]

    before = originals()
    try:
        card = web.call("GET", "/settings")
        assert "action='/settings/rebuild-cache'" in card and "Rebuild documents search cache" in card
        listed = core.indexes["documents"].coverage()["total"]
        assert f"Items indexed: {listed} of {listed} listed. Size of the originals: not measured." in card

        disk.free = 1 * GIB
        for source in ("finance", "../documents", "unknown"):  # not a rebuildable source: the Core refuses
            assert "did not queue" in press(source)
        connection = HTTPConnection("127.0.0.1", web.server.server_port, timeout=30)
        connection.request("POST", "/settings/rebuild-cache", "source_type=documents", {"Content-Type": "application/x-www-form-urlencoded"})
        assert connection.getresponse().status == 403  # without the owner's sign-in cookie
        connection.close()
        assert core.indexes["documents"].rebuild_state() == "idle"

        assert "Rebuild requested." in press("documents")
        core.tick()
        card = web.call("GET", "/settings")
        assert "rebuild queued" in card and "action='/settings/rebuild-cache'" not in card
        assert core.indexes["documents"].rebuild_state() == "queued" and originals() == before

        web.close()
        assert core.close()
        core = _start(world, manual=True)
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        assert "rebuild queued" in web.call("GET", "/settings")

        disk.free = 900 * GIB
        for _ in range(10):
            core.tick()
            if core.indexes["documents"].rebuild_state() == "finished":
                break
        card = web.call("GET", "/settings")
        assert "rebuild finished" in card and "Rebuild documents search cache" in card
        assert list(core.indexes["documents"].search("documents", "boiler")) and originals() == before
    finally:
        web.close()
        world.close()


def test_settings_offers_no_cache_rebuild_until_the_source_is_chosen_for_indexing(tmp_path):
    world = MemoryWorld(tmp_path)
    (world.docs / "boiler.txt").write_text(CITED + ".\n", encoding="utf-8")
    core = _start(world, manual=True)
    world.enable(core, "documents", index=False)  # allowed, never asked to be indexed
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    try:
        card = web.call("GET", "/settings")
        core.tick()
        assert "Documents search index:" in card and "action='/settings/rebuild-cache'" not in card
        assert "Rebuild is not offered: a rebuild cannot start until this source is chosen for indexing." in card
        assert core.indexes["documents"].coverage()["total"] == 0 and not core.indexing.chosen("documents")  # opening Settings scanned nothing

        core.consent.request_index_run()  # the owner's Index now
        card = web.call("GET", "/settings")
        assert "action='/settings/rebuild-cache'" in card and "Rebuild is not offered" not in card
    finally:
        web.close()
        world.close()


# ---- PRD-Q05: ready without a scan; a slow provider does not hold up a local question ----------------------------------------------------------


def test_opening_home_starts_no_scan_and_reads_no_provider(tmp_path, monkeypatch):
    world, _core, link, web = _world(tmp_path, manual=True)
    posted, searched, mail_reads = [], [], []
    real_post = link.post
    monkeypatch.setattr(web.site, "core_post", lambda path, body: posted.append(path) or real_post(path, body))
    monkeypatch.setattr(link, "post", web.site.core_post)
    monkeypatch.setattr(atlas_chat_web, "direct_search", lambda *args: searched.append(args))
    web.site.mail = atlas_mail_web.MailSite(messages=lambda: mail_reads.append(1) or [], index=None, drafts=None, gateway=None)
    try:
        page = web.call("GET", "/home")
        assert "aria-label='Ask a question'" in page  # Home is the chat only; the no-scan promise is kept in the Core and its tests
        assert "Index now" not in page  # Home is the chat only; indexing is on the Settings page
        assert posted == searched == mail_reads == []
    finally:
        web.close()
        world.close()


def test_a_slow_mail_provider_does_not_hold_up_an_ordinary_local_question(tmp_path):
    world, _core, link, web = _world(tmp_path)
    entered, release = threading.Event(), threading.Event()
    slow: list[str] = []

    def messages():
        entered.set()
        assert release.wait(30)
        return []

    web.site.mail = atlas_mail_web.MailSite(messages=messages, index=None, drafts=None, gateway=None)
    search = threading.Thread(target=lambda: slow.append(web.call("GET", "/mail?q=boiler")))
    try:
        search.start()
        assert entered.wait(10)
        page = _finished_page(web, link, _ask(web))
        assert CITED in page and "class='citations'" in page
        assert search.is_alive() and not slow  # the provider is still waiting
    finally:
        release.set()
        search.join(30)
        web.close()
        world.close()
    assert slow and "No messages match." in slow[0]


def test_allowing_a_source_indexes_nothing_until_the_owner_asks(tmp_path):
    world = World(tmp_path, mail=True)
    world.extra["disk_usage"] = Disk()  # a healthy disk: the rounds below must not depend on how full this machine is
    core = _start(world, manual=True)
    looked: list[str] = []
    try:
        docs, mail = core.indexes["documents"], core.indexes["mail"]
        docs.detect_arrivals = _recorded(looked, "documents", docs.detect_arrivals)
        mail.scan = _recorded(looked, "mail", mail.scan)
        world.enable(core, "documents", "mail", index=False)
        for _ in range(3):
            core.tick()
        assert looked == [] and world.mailbox.reads == 0
        assert docs.coverage()["total"] == mail.coverage()["total"] == 0 and not docs.coverage()["complete"]
        status = core.consent.index_status()
        contracts.validate("IndexStatus", status, "1.1")
        assert status["state"] == "idle" and [(row["state"], row["indexing_off"]) for row in status["sources"]] == [("idle", True)] * 2
        assert "documents: not indexed automatically" in atlas_web.index_panel(status, None)

        core.consent.request_index_run()  # the owner's "Index now"
        for _ in range(3):
            core.tick()
        assert docs.coverage()["complete"] and mail.coverage()["complete"] and set(looked) == {"documents", "mail"}
        assert all("indexing_off" not in row for row in core.consent.index_status()["sources"])

        for name in ("documents", "mail"):  # a withdrawn source that is allowed again waits for a new choice
            core.designation.withdraw(name, f"withdraw-{name}-opt-in")
        world.enable(core, "documents", "mail", index=False)
        looked.clear()
        core.tick()
        assert looked == [] and docs.coverage()["total"] == mail.coverage()["total"] == 0

        core.source_watch.configure({"watcher_id": "documents", "paused": True})
        core.tick()
        assert looked == []  # pausing asks for nothing
        core.source_watch.configure({"watcher_id": "mail", "cadence_minutes": 30})  # saving a running watcher is an explicit request
        core.tick()
        assert looked == ["mail"] and mail.coverage()["total"] > 0 and docs.coverage()["total"] == 0

        core.close()  # the choice is kept across a restart, and only for what was chosen
        again = _start(world, manual=True)
        assert again.indexing.chosen("mail") and not again.indexing.chosen("documents")
        (world.tmp / "core" / "indexing.json").write_text("damaged", encoding="utf-8")
        again.close()
        assert not _start(world, manual=True).indexing.chosen("mail")  # damaged state is not a choice
    finally:
        world.close()


def _recorded(calls: list[str], name: str, real):
    def wrapped(*args, **kwargs):
        calls.append(name)
        return real(*args, **kwargs)

    return wrapped


class _SlowProvider:
    """A synthetic provider mail port whose search does not return until the test releases it."""

    def __init__(self) -> None:
        self.waiting, self.release = threading.Event(), threading.Event()

    def request(self, client, provider, operation, body, current):
        self.waiting.set()
        assert self.release.wait(60)
        raise OSError("mail_provider_unavailable")


def test_without_an_index_one_chosen_file_is_answered_exactly_while_a_provider_search_waits(tmp_path):
    world = MemoryWorld(tmp_path)
    (world.docs / "boiler.txt").write_text("Synthetic service sheet.\n" + CITED + ".\n", encoding="utf-8")
    world.runtime.current = "boiler"
    world.runtime.scripts["boiler"] = {"mode": "honest", "answer": CITED + ".", "quote": CITED, "lang": "en"}
    core = world.build()
    provider = _SlowProvider()
    core.api._direct_mail = provider
    core.start()
    web, searching, failed = None, None, []
    try:
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        form = {"file": "boiler.txt", "question": QUESTION}
        home = web.call("GET", "/home")
        assert "action='/chat'" in home  # Home is the chat only; the one-file control is no longer on Home
        assert "Documents are not allowed, so no file was read." in web.call("POST", "/file/ask", form)
        world.enable(core, "documents", index=False)

        def search() -> None:
            try:
                world.client().post_json("/v1/provider-mail/outlook/search", {"query": "boiler service"})
            except atlas_client.ClientError as error:
                failed.append(error.code)

        searching = threading.Thread(target=search, daemon=True)
        searching.start()
        assert provider.waiting.wait(10)
        page = web.call("POST", "/file/ask", form)
        assert searching.is_alive() and failed == []  # the local answer did not wait for the provider
        assert f">{CITED}</span> <small>line 2</small>" in page and "From boiler.txt" in page
        assert core.indexes["documents"].coverage()["total"] == 0 and not core.tasks.ids_in(("queued", "running", "completed", "failed"))
        world.runtime.scripts["boiler"] = {"mode": "honest", "answer": "It costs EUR 99.", "quote": "EUR 99", "lang": "en"}
        assert "could not verify an exact quote" in web.call("POST", "/file/ask", form)
    finally:
        provider.release.set()
        if searching is not None:
            searching.join(10)
        if web is not None:
            web.close()
        world.close()
    assert failed == ["network_unavailable"]


def test_an_ask_with_a_core_looks_up_only_while_no_file_or_mail_is_indexed(tmp_path, monkeypatch):
    world = MemoryWorld(tmp_path)
    (world.docs / "boiler.txt").write_text(CITED + ".\n", encoding="utf-8")
    core = _start(world, manual=True)
    looked: list[list[str]] = []
    monkeypatch.setattr(atlas_web.mail_gmail_web, "connected", lambda connect: True)  # the provider itself is tested in test_mail_gmail_web.py
    monkeypatch.setattr(atlas_web.mail_gmail_web, "on_demand", lambda connect, words: looked.append(words) or "<h3>looked up</h3>")
    web = None
    try:
        world.enable(core, "documents", index=False)
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        assert _ask(web) and looked == []  # not ticked: the ordinary task, and no word goes to the provider
        for task_id in core.tasks.ids_in(("queued",)):
            link.post(f"/v1/tasks/{task_id}/cancel", {})
        page = web.call("POST", "/chat", {"q": QUESTION, "also_gmail": "1"})
        assert "No file or mail is indexed" in page and "looked up" in page and f"{CITED}." in page
        assert looked == [["synthetic", "boiler", "service", "cost"]]
        assert core.indexes["documents"].coverage()["total"] == 0 and not core.tasks.ids_in(("queued", "running", "completed", "failed"))

        _indexed(core, "documents")
        assert _ask(web, also_gmail="1")  # indexed: the ordinary task, and nothing is looked up
        assert len(looked) == 1
    finally:
        if web:
            web.close()
        world.close()


# ---- PRD-Q05: an ordinary, unticked Ask with nothing indexed reads the documents folder and cites exactly -----------------------------------------


def test_an_unticked_ask_with_nothing_indexed_gives_a_cited_local_answer_and_indexes_nothing(tmp_path, monkeypatch):
    world = MemoryWorld(tmp_path)
    (world.docs / "boiler.txt").write_text("Synthetic heading.\n" + CITED + ".\n", encoding="utf-8")
    (world.docs / "figures.xlsx").write_bytes(b"synthetic, not supported")
    world.runtime.current = "boiler"
    world.runtime.scripts["boiler"] = {"mode": "honest", "answer": CITED + ".", "quote": CITED, "lang": "en"}
    core = _start(world, manual=True)
    looked: list[list[str]] = []
    monkeypatch.setattr(atlas_web.mail_gmail_web, "on_demand", lambda connect, words: looked.append(words) or "")
    web = None
    try:
        world.enable(core, "documents", index=False)
        link = atlas_core_link.CoreLink(world.client())
        web = Website(world.docs, link)
        task_id = _ask(web)
        page = web.call("GET", "/home?task=" + task_id)
        assert "Cited by your local model" in page and f">{CITED}</span> <small>boiler.txt, line 2</small>" in page
        assert "No file or mail is indexed" in page and "reads at most 200 files and 40 MB" in page and "1 file(s) in other formats" in page
        assert looked == [] and core.indexes["documents"].coverage()["total"] == 0
        assert sorted(p.name for p in world.docs.iterdir() if p.name in ("boiler.txt", "figures.xlsx")) == ["boiler.txt", "figures.xlsx"]

        world.runtime.scripts["boiler"] = {"mode": "honest", "answer": "It costs EUR 99.", "quote": "EUR 99", "lang": "en"}
        refused = web.call("GET", "/home?task=" + _ask(web))
        assert "Cited by your local model" not in refused and "could not verify an exact quote" in refused and CITED in refused

        assert link.withdraw("documents")
        after = web.call("GET", "/home?task=" + task_id)
        assert "boiler.txt, line 2" not in after and "Looked up just now" not in after
    finally:
        if web:
            web.close()
        world.close()


def test_a_look_past_its_file_or_byte_limit_says_what_was_not_read(tmp_path):
    (tmp_path / "boiler-note.txt").write_text("synthetic boiler\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("synthetic boiler too\n", encoding="utf-8")
    result = atlas_chat_web.direct_search(tmp_path, "boiler", prefer=["boiler"], max_files=1)
    assert [hit.file for hit in result.hits] == ["boiler-note.txt"] and result.over_bound == 1 and result.state == "partial"
    assert "1 file(s) were not read" in result.notice
    assert atlas_chat_web.direct_search(tmp_path, "boiler", prefer=["boiler"], max_bytes=20).over_bound == 1


def test_a_bounded_look_stops_listing_the_folder_at_its_entry_limit_and_says_so(tmp_path, monkeypatch):
    """PRD-Q05: the listing itself is bounded, in one walk, and a cut listing is never reported as a complete search."""
    import os

    import atlas_search

    (tmp_path / "sub").mkdir()
    for n in range(6):
        (tmp_path / "sub" / f"boiler{n}.txt").write_text("boiler service", encoding="utf-8")
    (tmp_path / "picture.bin").write_bytes(b"x")
    (tmp_path / ".hidden.txt").write_text("boiler", encoding="utf-8")
    listed: list[str] = []
    real = os.scandir

    def scandir(path):
        listed.append(str(path))
        return real(path)

    monkeypatch.setattr(atlas_search.os, "scandir", scandir)
    whole = atlas_search.search(tmp_path, "boiler", max_entries=9)  # exactly the number of entries: nothing is left out
    assert (whole.state, len(whole.hits), whole.listing_limit, whole.unsupported) == ("results", 6, 0, 1)
    assert listed == [str(tmp_path), str(tmp_path / "sub")]  # one walk: each folder is listed once
    cut = atlas_search.search(tmp_path, "boiler", max_entries=5)
    assert (cut.state, cut.listing_limit) == ("partial", 5) and len(cut.hits) == 2  # three entries at the top, then two of the six below
    assert "listing of the folder stopped after 5 files and folders" in cut.notice and "partial" in cut.notice
    none = atlas_search.search(tmp_path, "absentword", max_entries=5)
    assert none.state == "partial_no_results"


def test_a_folder_that_cannot_be_listed_makes_the_search_partial(tmp_path, monkeypatch):
    """PRD-Q05: a directory listing failure is never reported as a complete search."""
    import os

    import atlas_search

    (tmp_path / "locked").mkdir()
    (tmp_path / "boiler.txt").write_text("boiler service", encoding="utf-8")
    real = os.scandir

    def scandir(path):
        if str(path).endswith("locked"):
            raise PermissionError("synthetic")
        return real(path)

    monkeypatch.setattr(atlas_search.os, "scandir", scandir)
    found = atlas_search.search(tmp_path, "boiler")
    assert found.state == "partial" and found.unlisted == ["locked"] and "could not be listed" in found.notice
    assert atlas_search.search(tmp_path, "absentword").state == "partial_no_results"


def test_a_look_reads_its_first_batch_whatever_the_time_and_further_files_only_within_it(tmp_path):
    """PRD-Q05: the time budget stops further batches, and the files left are counted."""
    for n in range(5):
        (tmp_path / f"boiler{n}.txt").write_text("boiler service", encoding="utf-8")
    spent = atlas_chat_web.direct_search(tmp_path, "boiler", max_seconds=-1.0, first=(2, 10**6))
    assert (spent.read, spent.over_bound, spent.state) == (2, 3, "partial")
    ample = atlas_chat_web.direct_search(tmp_path, "boiler", max_seconds=60.0, first=(2, 10**6))
    assert (ample.read, ample.over_bound, ample.state) == (5, 0, "results")


def test_the_unticked_ask_page_says_when_the_listing_stopped_early(tmp_path, monkeypatch):
    for n in range(3):
        (tmp_path / f"boiler{n}.txt").write_text("boiler service", encoding="utf-8")
    site = SimpleNamespace(docs=tmp_path, folder_unchanged=lambda: True)
    whole = atlas_chat_web.on_demand_documents(None, site, ["boiler"], "boiler?")
    assert "lists at most 10000 files and folders" in whole and "these results are partial" not in whole and "among those listed" not in whole
    monkeypatch.setattr(atlas_chat_web, "SHORTLIST_ENTRIES", 2)
    cut = atlas_chat_web.on_demand_documents(None, site, ["boiler"], "boiler?")
    assert "stopped after 2 files and folders" in cut and "these results are partial" in cut and "among those listed" in cut
