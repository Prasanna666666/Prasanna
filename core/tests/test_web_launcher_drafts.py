"""MAIL-05 through the website as `atlas_web.main` launches it: a real process on 127.0.0.1, with a stand-in for the macOS `security` tool
on PATH (items kept in a temporary file). SYNTHETIC text only; no mail is read and nothing is sent."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import pytest

CORE = Path(__file__).resolve().parents[1]
BODY = "SYNTHETIC draft about the zanzibar boiler"

SECURITY = """#!{python}
import json, shlex, sys
from pathlib import Path

store = Path({store!r})
items = json.loads(store.read_text()) if store.exists() else {{}}
argv = sys.argv[1:]
if argv[0] == "find-generic-password":
    value = items.get(argv[argv.index("-s") + 1])
    if value is None:
        sys.exit(44)
    print(value)
elif argv[0] == "-i":
    parts = shlex.split(sys.stdin.read())
    items.setdefault(parts[parts.index("-s") + 1], parts[parts.index("-w") + 1])
    store.write_text(json.dumps(items))
"""

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the stand-in `security` tool is a POSIX script")


@contextmanager
def launched(tmp_path: Path, security: str, setup: str = "", options: tuple[str, ...] = ()):
    """The real `main()`; only the port differs. Yields (request function, documents folder)."""
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    (tools / "security").write_text(security, encoding="utf-8")
    (tools / "security").chmod(0o755)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    runner = f"import sys\nsys.path.insert(0, {str(CORE / 'tools')!r})\nimport atlas_web\natlas_web.PORT = {port}\n{setup}raise SystemExit(atlas_web.main())\n"
    env = os.environ | {
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": os.pathsep.join(str(p) for p in (CORE / "src", CORE.parent / "kit" / "src", CORE / "client")),
        "PYTHONUNBUFFERED": "1",
    }
    docs, log = tmp_path / "docs", tmp_path / "web.log"
    with log.open("w", encoding="utf-8") as sink:
        process = subprocess.Popen([sys.executable, "-c", runner, "--docs", str(docs), *options], stdout=sink, stderr=subprocess.STDOUT, env=env)

    def request(method: str, path: str, cookie: str = "", form: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
        connection = HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"Cookie": cookie} if cookie else {}
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection.request(method, path, None if form is None else urlencode(form), headers)
        reply = connection.getresponse()
        answer = reply.status, dict(reply.getheaders()), reply.read().decode()
        connection.close()
        return answer

    try:
        deadline = time.monotonic() + 60
        while not (found := re.search(r"Open this link once:\s+(\S+)", log.read_text(encoding="utf-8"))):
            assert process.poll() is None and time.monotonic() < deadline, log.read_text(encoding="utf-8")
            time.sleep(0.1)
        link = urlsplit(found.group(1))
        cookie = request("GET", f"{link.path}?{link.query}")[1]["Set-Cookie"].split(";")[0]

        def call(method: str, path: str, form: dict[str, str] | None = None) -> tuple[int, str]:
            status, headers, page = request(method, path, cookie, form)
            return status, headers.get("Location", "") if status == 303 else page

        yield call, docs
    finally:
        process.terminate()
        process.wait(timeout=30)


def test_mail_05_the_launched_website_keeps_drafts_encrypted_and_cannot_send_them(tmp_path):
    security = SECURITY.format(python=sys.executable, store=str(tmp_path / "keychain.json"))
    with launched(tmp_path, security) as (call, docs):
        status, page = call("POST", "/mail/draft", {"id": "", "to": "dana@example.invalid", "subject": "Boiler visit", "body": BODY})
        assert status == 200 and "Draft saved." in page and "Boiler visit" in page
        assert "cannot send from this website" in page and "action='/mail/propose'" not in page
        stored = [p.read_bytes() for p in (docs / ".atlas-drafts").iterdir()]
        assert stored and not any(word in blob for blob in stored for word in (b"zanzibar", b"Boiler", b"dana@"))

    with launched(tmp_path, security) as (call, docs):  # a restart reads the same key, so the draft is still there
        draft_id = re.search(r"/mail/drafts\?id=(d[0-9a-f]+)", call("GET", "/mail/drafts")[1]).group(1)
        assert BODY in call("GET", f"/mail/drafts?id={draft_id}")[1]
        assert "Not sent." in call("POST", "/mail/propose", {"draft": draft_id})[1]
        assert "Not sent." in call("POST", "/mail/approve", {"approval": "forged"})[1]
        status, page = call("GET", "/mail?q=boiler")
        assert status == 200 and "Mail is not connected on this computer" in page  # drafts are not a mail source
        assert "Mail is not connected" in call("POST", "/mail/purge", {})[1]
        docs.rename(tmp_path / "moved")
        docs.mkdir()
        assert call("POST", "/mail/draft/delete", {"id": draft_id})[0] == 409 and list(docs.iterdir()) == []
        docs.rmdir()
        (tmp_path / "moved").rename(docs)
        assert "Draft deleted." in call("POST", "/mail/draft/delete", {"id": draft_id})[1]
        assert "None yet." in call("GET", "/mail/drafts")[1]


def test_mail_05_without_a_keychain_key_drafts_stay_off_and_nothing_is_written(tmp_path):
    with launched(tmp_path, f"#!{sys.executable}\nimport sys\nsys.exit(1)\n") as (call, docs):
        status, page = call("POST", "/mail/draft", {"id": "", "to": "dana@example.invalid", "subject": "x", "body": BODY})
        assert status == 200 and "Mail is not connected on this computer" in page
        assert not (docs / ".atlas-drafts").exists()


FAKE_SENDER = """from pathlib import Path
import atlas_mail_web
def send(to, subject, body):
    with Path({sent!r}).open("a") as out:
        out.write(repr((to, subject, body)) + chr(10))
    return {{"done": True}}
atlas_mail_web.SENDER = send
"""


def test_mail_06_the_launched_website_sends_the_exact_approved_message_once(tmp_path):
    """A FAKE sender stands in for a send permission that does not exist; nothing leaves the computer."""
    security = SECURITY.format(python=sys.executable, store=str(tmp_path / "keychain.json"))
    sent = tmp_path / "sent.txt"
    setup = FAKE_SENDER.format(sent=str(sent))
    draft = {"id": "", "to": "dana@example.invalid", "subject": "Boiler visit", "body": BODY}

    def review(call, draft_id):
        page = call("POST", "/mail/propose", {"draft": draft_id})[1]
        return page, re.search(r"name='approval' value='([^']+)'", page).group(1)

    with launched(tmp_path, security, setup) as (call, _docs):
        call("POST", "/mail/draft", draft)
        draft_id = re.search(r"/mail/drafts\?id=(d[0-9a-f]+)", call("GET", "/mail/drafts")[1]).group(1)
        page, stale = review(call, draft_id)
        assert "dana@example.invalid" in page and "Boiler visit" in page and BODY in page and not sent.exists()
        call("POST", "/mail/draft", draft | {"id": draft_id, "body": BODY + " changed"})
        assert "not waiting" in call("POST", "/mail/approve", {"approval": stale})[1] and not sent.exists()
        _, approval = review(call, draft_id)
        assert "Sent." in call("POST", "/mail/approve", {"approval": approval})[1]
        assert "not waiting" in call("POST", "/mail/approve", {"approval": approval})[1]

    with launched(tmp_path, security, setup) as (call, _docs):  # a restart does not send it again
        assert "Not ready to send" in call("POST", "/mail/propose", {"draft": draft_id})[1]
    assert sent.read_text().splitlines() == [repr((["dana@example.invalid"], "Boiler visit", BODY + " changed"))]
