"""PRD-Q14: designed for about 26,000 mail items and 1,400 documents; on-demand lookups are benchmarked cold and warm with no up-front scan.

SYNTHETIC data generated here (no real mail or files). Times are measured on this machine and printed; the bounds asserted are generous
ceilings that catch a design regression (for example an accidental quadratic step), not the PRD-Q01 latency targets for the owner's machine."""

from __future__ import annotations

import email.message
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from atlas_search import search as folder_search  # noqa: E402

from atlas_core import mail_search as ms  # noqa: E402

MAIL_ITEMS, DOCUMENTS, WITH_ATTACHMENT = 26_000, 1_400, 1_000
CEILING_S = {"mail_cold": 60.0, "mail_warm": 20.0, "docs_cold": 30.0, "docs_warm": 30.0}
KEY = bytes(range(32))
WORDS = ("invoice", "meeting", "holiday", "receipt", "contract", "garden", "school", "doctor", "flight", "insurance")


def _raw(n: int) -> bytes:
    msg = email.message.EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = f"sender{n}@example.invalid", "owner@example.invalid", f"Synthetic {n}"
    msg.set_content(f"Body {n}")
    msg.add_attachment(f"Synthetic attachment {n} mentions {WORDS[n % 10]} reference R{n}.".encode(), maintype="text", subtype="plain", filename=f"a{n}.txt")
    return msg.as_bytes()


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("scale")
    messages = []
    for n in range(MAIL_ITEMS):
        message = {
            "id": f"m{n}",
            "sender": f"sender{n % 300}@example.invalid",
            "date": f"2026-{1 + n % 12:02d}-{1 + n % 28:02d}T09:00:00+00:00",
            "subject": f"Synthetic {WORDS[n % 10]} {n}",
            "body": f"Synthetic message {n} about the {WORDS[(n * 7) % 10]} and reference Q{n}.",
        }
        if n < WITH_ATTACHMENT:
            message |= {"raw": _raw(n), "content_sha": f"version-{n}"}  # kept only for a message whose version is known
        messages.append(message)
    docs = root / "docs"
    docs.mkdir()
    for n in range(DOCUMENTS):
        (docs / f"doc-{n:04d}.txt").write_text(
            "\n".join(f"Line {i} of synthetic document {n} about {WORDS[(n + i) % 10]} reference D{n}-{i}." for i in range(40)), encoding="utf-8"
        )
    return messages, docs, root / "attachment-index"


def _timed(action):
    start = time.perf_counter()
    result = action()
    return result, time.perf_counter() - start


def test_mail_lookups_cold_and_warm_at_26000_items_with_no_up_front_scan(corpus):
    messages, _, index_root = corpus
    assert not index_root.exists()  # nothing was scanned or indexed before the first lookup
    index = ms.AttachmentIndex(index_root, KEY)
    cold, cold_s = _timed(lambda: ms.run(messages, "reference R999", index))
    warm, warm_s = _timed(lambda: ms.run(messages, "reference R999", index))
    print(f"\nmail {MAIL_ITEMS} items ({WITH_ATTACHMENT} with attachments): cold {cold_s:.2f}s, warm {warm_s:.2f}s")
    assert cold["total"] == warm["total"] == 1 and cold["hits"][0]["id"] == "m999" and cold["hits"][0]["matched_in"] == ["attachment"]
    assert len(list(index_root.glob("*.idx"))) == WITH_ATTACHMENT  # the first lookup indexed attachments on demand, once
    assert cold_s < CEILING_S["mail_cold"] and warm_s < CEILING_S["mail_warm"]


def test_a_common_word_over_all_mail_is_counted_and_capped_honestly(corpus):
    messages, _, index_root = corpus
    result, seconds = _timed(lambda: ms.run(messages, "invoice", ms.AttachmentIndex(index_root, KEY)))
    print(f"\nmail common word: {result['total']} hits in {seconds:.2f}s")
    assert result["total"] >= MAIL_ITEMS // 10 and result["truncated"] is (result["total"] > ms.MAX_HITS) and len(result["hits"]) <= ms.MAX_HITS


def test_document_lookups_cold_and_warm_at_1400_documents_with_no_index(corpus):
    _, docs, _ = corpus
    cold, cold_s = _timed(lambda: folder_search(docs, "D777-12"))
    warm, warm_s = _timed(lambda: folder_search(docs, "D777-12"))
    print(f"\ndocuments {DOCUMENTS} files: cold {cold_s:.2f}s, warm {warm_s:.2f}s")
    assert cold.state == warm.state == "results" and {h.file for h in cold.hits} == {"doc-0777.txt"}
    assert not any(p.name.startswith(".atlas") for p in docs.iterdir())  # the document search keeps no index
    assert cold_s < CEILING_S["docs_cold"] and warm_s < CEILING_S["docs_warm"]
