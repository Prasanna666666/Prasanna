"""Document lookup scale at the design size, without creating an index. Synthetic data only."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from atlas_search import search as folder_search

DOCUMENTS = 1_400
CEILING_S = {"docs_cold": 30.0, "docs_warm": 30.0}
WORDS = ("invoice", "meeting", "holiday", "receipt", "contract", "garden", "school", "doctor", "flight", "insurance")


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    docs = tmp_path_factory.mktemp("scale") / "docs"
    docs.mkdir()
    for n in range(DOCUMENTS):
        (docs / f"doc-{n:04d}.txt").write_text(
            "\n".join(
                f"Line {i} of synthetic document {n} about {WORDS[(n + i) % 10]} reference D{n}-{i}."
                for i in range(40)
            ),
            encoding="utf-8",
        )
    return docs


def _timed(action):
    start = time.perf_counter()
    result = action()
    return result, time.perf_counter() - start


def test_document_lookups_cold_and_warm_at_1400_documents_with_no_index(corpus):
    cold, cold_s = _timed(lambda: folder_search(corpus, "D777-12"))
    warm, warm_s = _timed(lambda: folder_search(corpus, "D777-12"))
    print(f"\ndocuments {DOCUMENTS} files: cold {cold_s:.2f}s, warm {warm_s:.2f}s")
    assert cold.state == warm.state == "results" and {h.file for h in cold.hits} == {"doc-0777.txt"}
    assert not any(p.name.startswith(".atlas") for p in corpus.iterdir())
    assert cold_s < CEILING_S["docs_cold"] and warm_s < CEILING_S["docs_warm"]
