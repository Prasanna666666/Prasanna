"""The untrusted public-content parser, run in its own process (docs/genesis/ADR_HYBRID_ISOLATION.md).

HTML pages and RSS/Atom feeds are attacker-controlled. The Core sends one request (a fixed JSON header line and the bytes) over a private pipe
to a fresh worker and accepts only a reply of the exact shape checked here. The worker gets no environment of the Core's, no path, credential,
store or grant; its working folder is "/". On Linux it also denies itself network sockets (seccomp), confines file access to the interpreter and this
package (Landlock) and caps memory, CPU and file writes before reading; the Core refuses a Linux reply that does not report that. On macOS the
worker is only a separate process: the deny-by-default candidate (`sandbox.mac_worker_candidate_profile`) is not yet qualified on a Mac. A failure is a refusal: the Core never falls back to parsing in its own process.
"""

from __future__ import annotations

import json
import resource
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
from datetime import datetime
from functools import lru_cache
from html.parser import HTMLParser
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from . import sandbox
from .document_formats import ExtractionError
from .document_worker import _exchange, _limit
from .news_file import MAX_DISPLAY, PUBLIC_BYTES, REJECTION_REASONS, imported_feed
from .web_forms import MAX_FIELDS, MAX_FORMS, form_outline

MAX_INPUT = 2_000_000
PARSE_SECONDS = 15.0
_MEMORY = 768 * 1024 * 1024
_HEADLINE_REQUIRED = frozenset({"id", "title", "published", "reported_date_kind", "source_url"})
_HEADLINE_OPTIONAL = frozenset({"publisher_category", "publisher_excerpt", "reported_updated_at"})
_FIELD_KINDS = frozenset({"text", "email", "phone", "website", "number", "checkbox", "choice", "date", "password", "upload"})


class ParserUnavailable(RuntimeError):
    """The isolated worker did not return a valid reply; nothing was parsed in the Core."""


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self.publication: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Start an HTML tag and count it as skipped when it is script, style, template or noscript."""
        self._skip += tag in ("script", "style", "template", "noscript")
        if not self._skip and tag == "meta":
            values = dict(attrs)
            stamp = values.get("content")
            if values.get("property") == "article:published_time" and stamp is not None and len(stamp) <= 40:  # noqa: PLR2004
                self.publication.add(stamp)

    def handle_endtag(self, tag: str) -> None:
        """End an HTML tag and stop skipping text once a hidden element closes."""
        self._skip -= tag in ("script", "style", "template", "noscript") and self._skip > 0

    def handle_data(self, data: str) -> None:
        """Collect text data unless it lies inside a skipped element."""
        if not self._skip:
            self.parts.append(data)


def _publication(stamp: str, fetched: datetime) -> str | None:
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if parsed.utcoffset() is not None and parsed <= fetched:
            return parsed.isoformat()
    except (ValueError, OverflowError):
        pass
    return None


def _page(body: bytes, fetched: datetime, outline: bool) -> dict[str, Any]:
    extractor = _Text()
    extractor.feed(body.decode("utf-8", "replace"))
    stamp = next(iter(extractor.publication)) if len(extractor.publication) == 1 else None
    return {
        "text": " ".join("".join(extractor.parts).split()),
        "publication": None if stamp is None else _publication(stamp, fetched),
        "forms": form_outline(body) if outline else None,
    }


# -- the Core's side -------------------------------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _import_paths() -> tuple[str, ...]:
    """Only where this package and its one parsing dependency live; never the caller's PYTHONPATH."""
    paths = [str(Path(__file__).resolve().parents[1])]
    spec = find_spec("defusedxml")
    if spec is not None and spec.origin is not None:
        paths.append(str(Path(spec.origin).resolve().parents[1]))
    return tuple(dict.fromkeys(paths))


def _ask(header: dict[str, object], body: bytes) -> dict[str, Any]:
    if len(body) > MAX_INPUT:
        raise ParserUnavailable("oversized")
    command = [sys.executable, "-P", "-B", "-m", "atlas_core.public_parser"]
    try:
        raw = _exchange(command, json.dumps(header).encode() + b"\n" + body, timeout=PARSE_SECONDS, import_paths=_import_paths())
        reply = json.loads(raw)
        expected = "seccomp+landlock" if sys.platform.startswith("linux") else "process_only"
        if not isinstance(reply, dict) or set(reply) != {"confined", "result"} or reply["confined"] != expected:
            raise ParserUnavailable("unconfined_or_malformed")
        result = reply["result"]
        if result is not None and not isinstance(result, dict):
            raise ParserUnavailable("malformed")
    except (ExtractionError, OSError, subprocess.SubprocessError, ValueError, RecursionError):
        raise ParserUnavailable("worker_failed") from None
    if result is None:
        raise ValueError("invalid content")  # the worker refused the content itself
    return result


def _valid_field(field: object) -> bool:
    return isinstance(field, dict) and set(field) == {"kind", "required"} and field["kind"] in _FIELD_KINDS and type(field["required"]) is bool


def _valid_form(form: object) -> bool:
    return (
        isinstance(form, dict)
        and set(form) == {"fields", "partial"}
        and type(form["partial"]) is bool
        and isinstance(form["fields"], list)
        and len(form["fields"]) <= MAX_FIELDS
        and all(_valid_field(f) for f in form["fields"])
    )


def _valid_forms(forms: object) -> bool:
    if forms is None:
        return True
    if not isinstance(forms, dict) or set(forms) != {"forms", "partial"} or type(forms["partial"]) is not bool:
        return False
    listed = forms["forms"]
    if not isinstance(listed, list) or len(listed) > MAX_FORMS:
        return False
    return all(_valid_form(form) for form in listed)


def parse_page(body: bytes, fetched: datetime, *, outline: bool = False) -> tuple[str, str | None, dict[str, object] | None]:
    """(visible text, checked publication time, form outline) of one HTML response."""
    result = _ask({"op": "page", "at": fetched.isoformat(), "outline": outline}, body)
    if set(result) != {"text", "publication", "forms"}:
        raise ParserUnavailable("malformed")
    text, stamp, forms = result["text"], result["publication"], result["forms"]
    if not isinstance(text, str) or len(text) > len(body) or not (stamp is None or isinstance(stamp, str)):
        raise ParserUnavailable("malformed")
    if not _valid_forms(forms) or (forms is not None and not outline):
        raise ParserUnavailable("malformed")
    return text, None if stamp is None else _publication(stamp, fetched), forms


def _check_counts(result: dict[str, Any]) -> None:
    if any(type(result[k]) is not int or result[k] < 0 for k in ("entry_count", "accepted", "omitted")):
        raise ParserUnavailable("malformed")
    if "rejected" in result:  # UC-053: every entry is accepted or counted under one closed reason
        counts = result["rejected"]
        if not isinstance(counts, dict) or set(counts) != set(REJECTION_REASONS) or any(type(v) is not int or v < 0 for v in counts.values()):
            raise ParserUnavailable("malformed")
        if result["accepted"] + sum(counts.values()) != result["entry_count"]:
            raise ParserUnavailable("malformed")


def _check_headlines(rows: Any) -> None:
    if not isinstance(rows, list) or len(rows) > MAX_DISPLAY:
        raise ParserUnavailable("malformed")
    for row in rows:
        if (
            not isinstance(row, dict)
            or not _HEADLINE_REQUIRED <= set(row) <= _HEADLINE_REQUIRED | _HEADLINE_OPTIONAL
            or not all(isinstance(value, str) for value in row.values())
            or not row["source_url"].startswith("https://")
        ):
            raise ParserUnavailable("malformed")


def parse_feed(text: str, now: datetime) -> dict[str, Any]:
    """`news_file.imported_feed` in the worker; ValueError for a feed it refuses."""
    result = _ask({"op": "feed", "at": now.isoformat()}, text.encode("utf-8"))
    if set(result) not in ({"entry_count", "accepted", "headlines", "omitted"}, {"entry_count", "accepted", "rejected", "headlines", "omitted"}):
        raise ParserUnavailable("malformed")
    rows = result["headlines"]
    _check_counts(result)
    _check_headlines(rows)
    return result


def _feed(text: str, now: datetime) -> dict[str, Any]:
    """The headlines and the counts. Entries that contradict each other are counted as rejected and not passed on."""
    found = imported_feed(text, now, limit=PUBLIC_BYTES)
    return {name: value for name, value in found.items() if name not in ("conflicts", "conflicts_omitted")}


# -- the worker's side -----------------------------------------------------------------------------------------------------------------------------


def _confine() -> str:
    _limit(resource.RLIMIT_CORE, 0)
    _limit(resource.RLIMIT_FSIZE, 0)
    _limit(resource.RLIMIT_CPU, int(PARSE_SECONDS) + 1)
    if not sys.platform.startswith("linux"):
        return "process_only"  # macOS: no verified profile yet; the ADR records this
    _limit(resource.RLIMIT_AS, _MEMORY)
    # The interpreter, system libraries and this package only: the Core's stores, keys and the owner's files are unreadable, and nothing is writable.
    sandbox.install_filesystem_deny(module_roots=_import_paths())
    return sandbox.install_network_deny(allow_unix=False) + "+landlock"


def main() -> int:
    """Parse a public page from standard input in a confined process and print the result; return an exit code."""
    confined = _confine()  # before any untrusted byte is read; a failure ends the process without a reply
    header = json.loads(sys.stdin.buffer.readline())
    body = sys.stdin.buffer.read(MAX_INPUT + 1)
    at = datetime.fromisoformat(header["at"])
    result: dict[str, Any] | None
    try:
        result = _page(body, at, header["outline"]) if header["op"] == "page" else _feed(body.decode("utf-8"), at)
    except ValueError:
        result = None
    sys.stdout.write(json.dumps({"confined": confined, "result": result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
