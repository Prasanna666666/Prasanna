"""The public-content parser runs in its own process: the normal workflow works, the worker gets no environment, path or secret of the Core's, and nothing is parsed in the Core when it fails."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atlas_core import document_worker, public_parser
from atlas_core.egress import Denied, EgressGateway, Response, TaintSet
from atlas_core.public_parser import ParserUnavailable, parse_feed, parse_page

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
PAGE = (
    b'<html><head><meta property="article:published_time" content="2026-12-01T10:00:00Z"><script>var x = 1</script></head>'
    b'<body><p>Public rates</p><form><input type="email" required></form></body></html>'
)
FEED = "<rss><channel><item><title>Rates held</title><link>https://example.org/a</link><pubDate>Wed, 23 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"
CANARY = "atlas-canary-secret-7f3a"


@pytest.fixture
def spawned(monkeypatch):
    calls: list[tuple[list[str], dict[str, object]]] = []
    real = subprocess.Popen

    def record(command, **options):
        calls.append((list(command), options))
        return real(command, **options)

    monkeypatch.setattr(document_worker.subprocess, "Popen", record)
    return calls


def test_a_feed_reply_whose_rejected_counts_do_not_account_for_every_entry_is_refused(monkeypatch):
    from atlas_core import public_parser

    reply = {"entry_count": 3, "accepted": 1, "rejected": {"invalid": 1, "outside_window": 0, "duplicate": 0, "conflict": 0}, "headlines": [], "omitted": 0}
    monkeypatch.setattr(public_parser, "_ask", lambda header, body: reply)
    with pytest.raises(public_parser.ParserUnavailable):
        parse_feed(FEED, NOW)
    reply["rejected"]["conflict"] = 1
    assert parse_feed(FEED, NOW)["rejected"]["conflict"] == 1  # the same reply, now accounted for


def test_a_page_and_a_feed_are_parsed_in_another_process(spawned):
    text, publication, forms = parse_page(PAGE, NOW, outline=True)
    assert (text, publication) == ("Public rates", "2026-12-01T10:00:00+00:00")
    assert forms == {"forms": [{"fields": [{"kind": "email", "required": True}], "partial": False}], "partial": False}
    preview = parse_feed(FEED, NOW)
    assert [row["title"] for row in preview["headlines"]] == ["Rates held"]
    assert len(spawned) == 2
    with pytest.raises(ValueError, match="invalid content"):
        parse_feed("<!DOCTYPE x><rss/>", NOW)


def test_the_worker_receives_no_environment_path_or_secret_of_the_core(spawned, monkeypatch, tmp_path):
    private = tmp_path / "private-atlas-data"
    for name in ("HOME", "ATLAS_DATA_DIR", "ATLAS_TOKEN", "AWS_SECRET_ACCESS_KEY", "TMPDIR"):
        monkeypatch.setenv(name, f"{private}/{CANARY}")
    monkeypatch.syspath_prepend(str(private))
    sent: list[bytes] = []
    real = document_worker._transfer
    monkeypatch.setattr(document_worker, "_transfer", lambda child, data, *a, **k: sent.append(data) or real(child, data, *a, **k))
    parse_page(PAGE, NOW)
    ((command, options),) = spawned
    assert set(options["env"]) == {"PYTHONPATH", "PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE"}
    assert options["cwd"] == "/" and options["close_fds"] is True and "pass_fds" not in options
    everything = json.dumps([command, options["env"]]) + sent[0].decode()
    assert CANARY not in everything and str(private) not in everything and str(tmp_path) not in everything
    header, body = sent[0].split(b"\n", 1)
    assert set(json.loads(header)) == {"op", "at", "outline"} and body == PAGE
    # What a process started with exactly these options can actually see.
    seen = subprocess.run(
        [command[0], "-P", "-c", "import json, os; print(json.dumps(dict(os.environ)))"], env=options["env"], cwd="/", capture_output=True, check=True
    )
    assert CANARY not in seen.stdout.decode() and not set(json.loads(seen.stdout)) & {"HOME", "ATLAS_DATA_DIR", "ATLAS_TOKEN", "AWS_SECRET_ACCESS_KEY"}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="seccomp is the Linux mechanism")
def test_the_worker_denies_itself_network_sockets():
    probe = "from atlas_core import public_parser as p; import socket\nprint(p._confine())\ntry:\n socket.socket()\nexcept PermissionError:\n print('denied')"
    env = {"PYTHONPATH": os.pathsep.join(public_parser._import_paths())}
    done = subprocess.run([sys.executable, "-P", "-c", probe], env=env, cwd="/", capture_output=True, check=True)
    assert done.stdout.decode().split() == ["seccomp+landlock", "denied"]


def _reply(value):
    return lambda *a, **k: json.dumps(value).encode()


@pytest.mark.parametrize(
    "reply",
    [
        {"confined": "none", "result": {"text": "x", "publication": None, "forms": None}},
        {"confined": "seccomp+landlock", "result": {"text": "x", "publication": None, "forms": None, "path": "/etc/passwd"}},
        {"confined": "seccomp+landlock", "result": {"text": "x" * 10_000, "publication": None, "forms": None}},
        {"confined": "seccomp+landlock", "result": {"text": "x", "publication": None, "forms": {"forms": [], "partial": "no"}}},
    ],
)
def test_a_reply_outside_the_typed_shape_is_refused(monkeypatch, reply):
    monkeypatch.setattr(public_parser, "_exchange", _reply(reply))
    with pytest.raises(ParserUnavailable):
        parse_page(PAGE, NOW, outline=True)


class _Web:
    def get(self, url, max_bytes, *, address, deadline):
        return Response(200, "text/html", PAGE, None)


def test_the_gateway_uses_the_worker_and_never_falls_back_to_the_core(spawned, monkeypatch):
    gateway = EgressGateway(_Web(), resolve=lambda host: ["93.184.216.34"])
    assert gateway.fetch("https://example.org/a", TaintSet()).text == "Public rates" and len(spawned) == 1

    def broken(*args, **kwargs):
        raise OSError("no worker")

    monkeypatch.setattr(public_parser, "_exchange", broken)
    monkeypatch.setattr(public_parser, "_page", lambda *a: pytest.fail("parsed in the Core"))
    with pytest.raises(Denied, match="parser_unavailable"):
        gateway.fetch("https://example.org/b", TaintSet())


def test_the_core_modules_that_receive_public_content_do_not_parse_it_themselves():
    src = Path(public_parser.__file__).parent
    for name in ("egress", "web", "service"):
        text = (src / f"{name}.py").read_text()
        assert "HTMLParser" not in text and "imported_feed(" not in text and "form_outline(" not in text, name


def test_the_public_request_to_the_worker_is_only_the_typed_header_and_the_fetched_bytes(monkeypatch):
    """A public query is a typed minimal request: the worker receives a fixed header and the response bytes, never the URL, query or private context."""
    import inspect

    assert list(inspect.signature(parse_page).parameters) == ["body", "fetched", "outline"]
    assert list(inspect.signature(parse_feed).parameters) == ["text", "now"]
    sent: list[bytes] = []
    real = public_parser._exchange

    def capture(command, data, **options):
        sent.append(data)
        return real(command, data, **options)

    monkeypatch.setattr(public_parser, "_exchange", capture)
    parse_page(PAGE, NOW, outline=True)
    header, _, body = sent[0].partition(b"\n")
    assert json.loads(header) == {"op": "page", "at": NOW.isoformat(), "outline": True}
    assert body == PAGE
    assert CANARY.encode() not in sent[0]
