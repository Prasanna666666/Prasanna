"""The term index (postings) behind document and mail search: the result must be EXACTLY what ranking every passage of every item gives, on random corpora and queries, and the
index must follow every change (edit, delete, purge, an older database) so it can never hide or resurrect content."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import pytest
from conftest import KEY
from test_documents import build as build_docs
from test_documents import make as make_docs

from atlas_core import documents as documents_module
from atlas_core.access import AllowAll
from atlas_core.documents import RESULT_LIMIT, DocumentIndex, _tokens, question_terms
from atlas_core.mail import InMemoryMailbox, MailIndex

VOCAB = [f"w{i}" for i in range(12)] + ["the", "is", "total", "due", "invoice", "δοκιμή", "сумма", "राशि"]


def sentence(rng: random.Random, n: int) -> str:
    return " ".join(rng.choice(VOCAB) for _ in range(n))


def check_best_first(index: DocumentIndex | MailIndex, held: dict[str, set[str]], query: str, found: list[dict]) -> None:
    """Against every item read in full: the first result belongs to an item that holds the most telling words of the question, each result holds or stands beside one of
    them, nothing comes twice, and nothing is returned only when nothing matches."""
    weights = index._weights(question_terms(query))
    worth = {source: sum(weights[word] for word in words & weights.keys()) for source, words in held.items()}
    best = max(worth.values(), default=0.0)
    assert bool(found) == (best > 0), query
    if found:
        assert worth[found[0]["evidence"]["source_id"]] == pytest.approx(best), query
    assert all(worth[p["evidence"]["source_id"]] > 0 for p in found) and len(found) <= RESULT_LIMIT, query
    places = [json.dumps(p["evidence"], sort_keys=True) for p in found]
    assert len(set(places)) == len(places), query
    for passage in found:
        source = index.get(passage["evidence"]["source_id"])
        span = passage["evidence"]["span"]
        assert source is not None and source.text[span["start"] : span["end"]] == passage["text"], query


def held_words(index: DocumentIndex | MailIndex, table: str) -> dict[str, set[str]]:
    ids = [row[0] for row in index._conn.execute(f"SELECT source_id FROM {table} WHERE status='indexed'")]
    return {ident: set(_tokens(index.get(ident).text)) for ident in ids}


def queries(rng: random.Random, count: int) -> list[str]:
    return [" ".join(rng.choice(VOCAB) for _ in range(rng.randint(1, 6))) for _ in range(count)]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_document_search_puts_the_best_document_first(tmp_path, seed):
    rng = random.Random(seed)
    files = {f"d{i:03d}.txt": "\n\n".join(sentence(rng, rng.randint(3, 12)) for _ in range(rng.randint(1, 5))) for i in range(60)}
    index = make_docs(
        tmp_path, files, times={name: 1_700_000_000 + rng.randint(0, 50) * 86_400 for name in files}
    )  # many equal mtimes: ties must resolve the same way
    build_docs(index)
    held = held_words(index, "docs")
    for q in queries(rng, 120):
        check_best_first(index, held, q, index.search("documents", q))


@pytest.mark.parametrize("seed", [4, 5])
def test_mail_search_puts_the_best_message_first(tmp_path, seed):
    rng = random.Random(seed)
    messages = [
        {
            "message_id": f"m{i:04d}@example.invalid",
            "sender": f"p{i % 7}@example.invalid",
            "date": f"2026-{1 + i % 12:02d}-{1 + i % 27:02d}T09:00:00+00:00",
            "subject": sentence(rng, 3),
            "body": "\n\n".join(sentence(rng, rng.randint(3, 10)) for _ in range(rng.randint(1, 4))),
        }
        for i in range(60)
    ]
    index = MailIndex(tmp_path / "m.db", KEY, InMemoryMailbox(messages), "mail", access=AllowAll())
    index.scan()
    while index.run(10)["pending"]:
        pass
    held = held_words(index, "msgs")
    for q in queries(rng, 100):
        check_best_first(index, held, q, index.search("mail", q))


def test_a_common_word_does_not_make_search_read_every_document(tmp_path):
    files = {f"d{i:03d}.txt": ("alpha beta the" if i % 7 == 0 else "the plain text") + f" number{i}" for i in range(210)}
    index = make_docs(tmp_path, files)
    build_docs(index)
    fetched: list[int] = []
    real = index._fetch
    index._fetch = lambda keys: (fetched.append(len(keys)), real(keys))[1]  # type: ignore[method-assign]
    found = index.search("documents", "alpha beta the")
    assert len(found) == 30 and all("alpha" in p["text"] for p in found)
    assert fetched == [30]  # only the thirty documents holding all three words were read; the 180 that hold just "the" never were


def test_the_index_follows_edits_deletes_and_purge(tmp_path):
    index = make_docs(tmp_path, {"a.txt": "alpha unique1", "b.txt": "beta unique2"})
    build_docs(index)
    posted = lambda: sorted(tuple(r) for r in index._conn.execute("SELECT term, key FROM postings"))  # noqa: E731
    assert ("unique1", "a.txt") in posted()
    path = tmp_path / "docs" / "a.txt"
    path.write_text("gamma unique3")
    os.utime(path, (1_800_000_000, 1_800_000_000))
    index.scan()
    assert not [p for p in posted() if p[1] == "a.txt"] and index.search("documents", "unique1") == []  # pending: no old words, no old text
    while index.run(5)["pending"]:
        pass
    assert ("unique3", "a.txt") in posted() and ("unique1", "a.txt") not in posted()
    path.unlink()
    index.scan()
    assert not [p for p in posted() if p[1] == "a.txt"]
    index.purge()
    assert posted() == [] and index.search("documents", "beta") == []


def test_an_index_written_before_the_term_table_existed_is_upgraded_in_place(tmp_path):
    index = make_docs(tmp_path, {"a.txt": "alpha unique1", "b.txt": "beta unique2"})
    build_docs(index)
    before = index.search("documents", "unique1")
    index._conn.execute("DROP TABLE postings")
    index._conn.execute("PRAGMA user_version = 1")
    index.close()
    reopened = DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=AllowAll())
    assert reopened.search("documents", "unique1") == before and before
    assert reopened._conn.execute("PRAGMA user_version").fetchone()[0] == documents_module.SCHEMA_VERSION


def test_a_newer_index_than_this_code_is_still_refused(tmp_path):
    index = make_docs(tmp_path, {"a.txt": "alpha"})
    index._conn.execute("PRAGMA user_version = 99")
    index.close()
    with pytest.raises(ValueError, match="newer"):
        DocumentIndex(tmp_path / "index.db", KEY, tmp_path / "docs", "documents", access=AllowAll())


def test_nothing_in_the_term_table_is_readable_without_the_key(tmp_path):
    index = make_docs(tmp_path, {"a.txt": "alpha secretword9"})
    build_docs(index)
    index.close()
    assert b"secretword9" not in Path(tmp_path / "index.db").read_bytes()


def test_one_common_mail_term_preserves_recency_ties_without_loading_every_body(tmp_path):
    messages = [
        {
            "message_id": f"m{i:04d}@example.invalid",
            "sender": "owner@example.invalid",
            "date": f"2026-{1 + i % 12:02d}-{1 + i % 27:02d}T12:00:00+00:00",
            "subject": "sharedtoken",
            "body": "sharedtoken",
        }
        for i in range(600)
    ]
    mailbox = InMemoryMailbox(messages)
    index = MailIndex(tmp_path / "m.db", KEY, mailbox, "mail", access=AllowAll())
    index.scan()
    while index.run(100)["pending"]:
        pass
    sizes = []
    real = index._fetch
    index._fetch = lambda keys: (sizes.append(len(keys)), real(keys))[1]  # type: ignore[method-assign]
    found = index.search("mail", "sharedtoken")
    order = [row[0] for row in index._conn.execute("SELECT source_id FROM msgs ORDER BY sort_ts DESC, message_id")]
    shown = list(dict.fromkeys(p["evidence"]["source_id"] for p in found))
    assert shown == order[: len(shown)] and len(found) == RESULT_LIMIT
    assert len(sizes) == 1 and sum(sizes) < len(messages) // 2


def test_search_hashes_each_document_once_not_once_per_passage(tmp_path, monkeypatch):
    """Every passage carries the version hash of its document. The document is hashed once per candidate, never once per paragraph."""
    files = {"long.txt": "\n\n".join(f"paragraph {i} invoice total due" for i in range(300))}
    index = make_docs(tmp_path, files)
    build_docs(index)
    calls: list[str] = []
    real = documents_module.sha256_text
    monkeypatch.setattr(documents_module, "sha256_text", lambda text: (calls.append(text), real(text))[1])
    found = index.search("documents", "invoice total")
    assert len(found) == documents_module.WINDOWS  # two stretches of the one document, not three hundred paragraphs
    assert len(calls) <= 2, f"the document was hashed {len(calls)} times for 300 paragraphs"
