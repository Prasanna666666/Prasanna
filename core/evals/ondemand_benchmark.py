"""PRD-Q14: on-demand lookups over 26,000 synthetic emails and 1,400 synthetic documents, with no index made beforehand.

Run from core/: PYTHONPATH="$PWD/src:$PWD/../kit/src:$PWD/client" python evals/ondemand_benchmark.py

It drives the code a Home Ask uses when nothing is indexed, and the website's direct document search, and reports how much was actually
looked at beside each time. Mail goes to a stand-in provider in this process: its matching time is taken out, and no network or real
provider time is measured. Data is generated in a temporary folder and deleted. "Cold" is the first lookup after asking the system to drop
the documents from its file cache (where it can); it is not a freshly started machine."""

from __future__ import annotations

import base64
import email.message
import email.utils
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from atlas_chat_web import (  # noqa: E402
    SHORTLIST_BYTES,
    SHORTLIST_ENTRIES,
    SHORTLIST_FILES,
    SHORTLIST_MAX_BYTES,
    SHORTLIST_MAX_FILES,
    SHORTLIST_SECONDS,
)
from atlas_search import search  # noqa: E402

from atlas_core.provider_mail_oauth import MailCredentials  # noqa: E402
from atlas_core.provider_mail_search import ProviderMailSearch  # noqa: E402
from atlas_core.provider_mail_session import ProviderMailSession  # noqa: E402

MAILS, DOCUMENTS = 26_000, 1_400
TOPICS = ("invoice", "meeting", "holiday", "receipt", "contract", "garden", "school", "doctor", "flight", "insurance")


FIRST_SENT = 1_700_000_000  # message n was sent n minutes later


def _body(n: int) -> str:
    return f"Synthetic message {n} about the {TOPICS[n % 10]} with reference Q{n}."


class StandInProvider:
    """Holds MAILS synthetic messages, made when asked. Returns one page of matches, newest first, and says there are more, as a provider does.
    It reads the query forms Atlas sends here: all words, `a OR b`, and a final `before:` time."""

    def __init__(self) -> None:
        self.seconds = 0.0  # time spent here, not by Atlas
        self.matched = 0

    def __call__(self, method: str, url: str, headers: dict[str, str], payload: Any, *, require_public: bool, before_send: Any) -> tuple[int, bytes]:
        started = time.perf_counter()
        target = urlsplit(url)
        if target.path.endswith("/messages"):
            query = parse_qs(target.query)
            text = query["q"][0].lower()
            older = re.search(r" before:([0-9]+)$", text)
            if older:
                text = text[: older.start()]
            either = " or " in text
            words = text.strip("()").split(" or ") if either else text.split()
            found = any if either else all
            top = MAILS if not older else max(0, min(MAILS, -(-(int(older[1]) - FIRST_SENT) // 60)))
            matches = [n for n in range(top - 1, -1, -1) if found(w in _body(n).lower().rstrip(".").split() for w in words)]  # newest first
            self.matched = len(matches)
            page = int(query["maxResults"][0])
            reply: dict[str, Any] = {"messages": [{"id": f"m{n}"} for n in matches[:page]]}
            if len(matches) > page:
                reply["nextPageToken"] = "more"
        else:
            identity = target.path.rsplit("/", 1)[1]
            n = int(identity[1:])
            message = email.message.EmailMessage()
            message["From"], message["Subject"] = f"sender{n % 300}@example.invalid", f"Synthetic {n}"
            message["Date"] = email.utils.formatdate(FIRST_SENT + n * 60)
            message.set_content(_body(n))
            reply = {"id": identity, "raw": base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")}
        content = json.dumps(reply).encode()
        self.seconds += time.perf_counter() - started
        return 200, content


def mail_lookups() -> list[dict[str, Any]]:
    transport = StandInProvider()
    sessions = ProviderMailSession(ProviderMailSearch(transport))
    scope = "https://www.googleapis.com/auth/gmail.readonly"
    owner = "synthetic-owner"
    def current() -> bool:
        return True
    sessions.install(
        owner,
        MailCredentials("gmail", scope, time.monotonic() + 3600, "syntheticReadToken", None),
        owner_current=current,
    )
    rows = []
    for phrase, wanted in (("Q25999", 25999), ("invoice", 25800), ("Q10", 10)):
        for run in ("cold", "warm"):
            transport.seconds = 0.0
            started = time.perf_counter()
            ticket, count, partial = sessions.search(owner, "gmail", phrase, owner_current=current)
            messages = []
            for position in range(1, count + 1):
                message, still_current = sessions.open(
                    owner, ticket, position, provider="gmail", owner_current=current
                )
                if not still_current():
                    break
                messages.append(message)
            elapsed = time.perf_counter() - started
            rows.append(
                {
                    "query": phrase,
                    "run": run,
                    "mailbox": MAILS,
                    "wanted": f"m{wanted}",
                    "searches": 1,
                    "read": len(messages),
                    "unread": 0,
                    "partial": partial,
                    "target_found": any(message.message_id == f"m{wanted}" for message in messages),
                    "atlas_seconds": elapsed - transport.seconds,
                }
            )
    return rows


def write_documents(folder: Path) -> None:
    for n in range(DOCUMENTS):
        text = "\n".join(f"Line {i} of synthetic document {n} about {TOPICS[(n + i) % 10]} reference D{n}-{i}." for i in range(40))
        path = folder / f"doc-{n:04d}.txt"
        path.write_text(text, encoding="utf-8")
        os.utime(path, (1_700_000_000 + n, 1_700_000_000 + n))  # a higher number is a newer file


def _drop_cache(folder: Path) -> bool:
    if not hasattr(os, "posix_fadvise"):
        return False
    os.sync()
    for path in folder.iterdir():
        with path.open("rb") as handle:
            os.posix_fadvise(handle.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return True


def document_lookups(folder: Path) -> list[dict[str, Any]]:
    bounds = {
        "max_files": SHORTLIST_MAX_FILES,
        "max_bytes": SHORTLIST_MAX_BYTES,
        "max_entries": SHORTLIST_ENTRIES,
        "max_seconds": SHORTLIST_SECONDS,
        "first": (SHORTLIST_FILES, SHORTLIST_BYTES),
    }
    cases = (
        ("ask", "D1399-12", True),  # a line in one of the newest files
        ("ask", "D7-12", True),  # a line in an old file whose name does not say so
        ("ask", "doc-0007.txt D7-12", True),  # the same, with the file's name in the question
        ("search only", "D7-12", False),
    )
    rows = []
    for path_name, query, bounded in cases:
        words = query.casefold().split()
        for run in ("cold", "warm"):
            dropped = run == "cold" and _drop_cache(folder)
            started = time.perf_counter()
            result = search(folder, " OR ".join(words), prefer=words, **bounds) if bounded else search(folder, query)
            rows.append(
                {
                    "path": path_name,
                    "query": query,
                    "run": run,
                    "cache_dropped": dropped,
                    "documents": DOCUMENTS,
                    "read": result.read,
                    "not_read": result.over_bound,
                    "state": result.state,
                    "target_found": any(hit.excerpt.endswith(f"reference {words[-1].upper()}.") for hit in result.hits),
                    "seconds": time.perf_counter() - started,
                }
            )
    return rows


def run() -> dict[str, list[dict[str, Any]]]:
    with tempfile.TemporaryDirectory(prefix="atlas-bench-") as temporary:
        folder = Path(temporary)
        write_documents(folder)
        documents = document_lookups(folder)
        if sorted(p.name for p in folder.iterdir()) != [f"doc-{n:04d}.txt" for n in range(DOCUMENTS)]:
            raise RuntimeError("a lookup left a file behind: that would be an index")
    return {"mail": mail_lookups(), "documents": documents}


def main() -> None:
    for name, rows in run().items():
        print(name)
        for row in rows:
            print("  " + "  ".join(f"{key}={value:.3f}" if isinstance(value, float) else f"{key}={value}" for key, value in row.items()))


if __name__ == "__main__":
    main()
