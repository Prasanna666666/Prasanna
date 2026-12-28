"""PRD-Q14: end-to-end cold and warm Home Asks over a frozen held-out set of paraphrased questions, each with the line it must cite.

The corpus is the design size (1,400 documents, the answers in the oldest files so they are past the first batch) and the set is
`q14_heldout_v1.json`. The same runner measures the computer it runs on with its installed local model:

    python evals/q14_heldout.py --write ~/q14-docs          # then choose that folder in Atlas
    python evals/q14_heldout.py --url http://127.0.0.1:8765 --token <token from the link Atlas printed>

Against a running Atlas only the document cases run (the mail cases need the stand-in mailbox of the test). Synthetic data only. "Cold" means
the documents were first asked to leave the file cache, where the system can do that; it is not a freshly started machine."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
from collections.abc import Callable
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

SET = Path(__file__).with_name("q14_heldout_v1.json")
DOCUMENTS = 1_400
OK = 200
_CHIP = re.compile(
    r"<summary data-kind='documents'>(.*?)</summary><blockquote><span class='quote'[^>]*>(.*?)</span>", re.S
)  # a Core answer: the source's name, then its words
_QUOTE = re.compile(r"<span class='quote'[^>]*>(.*?)</span>\s*<small>(.*?)</small>", re.S)

Call = Callable[[str, "dict[str, str] | None"], "tuple[int, str]"]


def cases() -> list[dict[str, str]]:
    return json.loads(SET.read_text(encoding="utf-8"))["cases"]


def write_corpus(folder: Path) -> None:
    """1,400 files: filler of 40 lines each, and the set's answers as the oldest files."""
    folder.mkdir(parents=True, exist_ok=True)
    topics = ("invoice", "meeting", "holiday", "receipt", "contract", "garden", "school", "doctor", "flight", "insurance")
    answers = [case for case in cases() if case["source"] == "documents"]
    for n in range(DOCUMENTS - len(answers)):
        path = folder / f"doc-{n:04d}.txt"
        path.write_text("\n".join(f"Line {i} of synthetic document {n} about {topics[(n + i) % 10]} reference D{n}-{i}." for i in range(40)), encoding="utf-8")
        os.utime(path, (1_700_000_000 + n, 1_700_000_000 + n))
    for n, case in enumerate(answers):
        path = folder / case["file"]
        path.write_text(case["expect"], encoding="utf-8")
        os.utime(path, (1_600_000_000 + n, 1_600_000_000 + n))


def drop_cache(folder: Path) -> bool:
    if not hasattr(os, "posix_fadvise"):
        return False
    os.sync()
    for path in folder.iterdir():
        with path.open("rb") as handle:
            os.posix_fadvise(handle.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return True


def cited(page: str) -> list[tuple[str, str]]:
    """(quoted text, the source shown beside it) for every verified quote on the page."""
    found = _QUOTE.findall(page) + [(quote, name) for name, quote in _CHIP.findall(page)]
    return [(html.unescape(quote), html.unescape(where)) for quote, where in found]


def run(call: Call, chosen: list[dict[str, str]], before_cold: Callable[[], bool] = lambda: False) -> list[dict[str, Any]]:
    rows = []
    for case in chosen:
        for state in ("cold", "warm"):
            dropped = state == "cold" and before_cold()
            form = {"q": case["question"]} | ({"also_gmail": "1"} if case["source"] == "mail" else {})
            started = time.perf_counter()
            status, page = call("/chat", form)
            seconds = time.perf_counter() - started
            found = status == OK and any(
                quote in case["expect"] and (case["file"] in where or Path(case["file"]).stem == where) for quote, where in cited(page)
            )
            rows.append({"id": case["id"], "run": state, "cache_dropped": dropped, "status": status, "cited": found, "seconds": seconds})
    return rows


def live(url: str, token: str) -> Call:
    target = urlsplit(url)
    host, port = target.hostname or "127.0.0.1", target.port or 8765
    if host not in ("127.0.0.1", "localhost"):
        raise SystemExit("Only the local website is measured.")

    def request(method: str, path: str, body: str | None, headers: dict[str, str]) -> tuple[int, str, str, str]:
        connection = HTTPConnection(host, port, timeout=600)
        connection.request(method, path, body, headers)
        reply = connection.getresponse()
        text, cookie, where = reply.read().decode(), reply.getheader("Set-Cookie", ""), reply.getheader("Location", "")
        connection.close()
        return reply.status, text, cookie, where

    cookie = request("GET", "/?" + urlencode({"token": token}), None, {})[2].split(";")[0]
    headers = {"Cookie": cookie, "Content-Type": "application/x-www-form-urlencoded", "Origin": f"http://{host}:{port}"}

    def call(path: str, form: dict[str, str] | None) -> tuple[int, str]:
        """Post, then read the conversation page the website answers with until its answer is complete."""
        status, text, _, where = request("POST", path, urlencode(form or {}), headers)
        limit = time.monotonic() + 600
        while where and time.monotonic() < limit:
            status, text, _, _ = request("GET", where, None, headers)
            if "id='answer-live'" not in text:
                break
            time.sleep(0.02)
        return status, text

    return call


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", type=Path, help="write the synthetic corpus to this folder and stop")
    parser.add_argument("--url")
    parser.add_argument("--token")
    args = parser.parse_args()
    if args.write:
        write_corpus(args.write.expanduser())
        return
    if not args.url or not args.token:
        parser.error("give --write, or --url and --token")
    for row in run(live(args.url, args.token), [case for case in cases() if case["source"] == "documents"]):
        print("  ".join(f"{key}={value:.3f}" if isinstance(value, float) else f"{key}={value}" for key, value in row.items()))


if __name__ == "__main__":
    main()
