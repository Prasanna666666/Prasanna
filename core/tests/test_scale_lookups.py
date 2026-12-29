"""PRD-Q14: document lookup scaling at the designed size; live mail is benchmarked separately without an index."""

from __future__ import annotations

import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from atlas_search import search as folder_search  # noqa: E402

DOCUMENTS = 1_400
CEILING_S = {"docs_cold": 30.0, "docs_warm": 30.0}
WORDS = ("invoice", "meeting", "holiday", "receipt", "contract", "garden", "school", "doctor", "flight", "insurance")


def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("scale")
    docs = root / "docs"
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


def test_document_lookups_cold_and_warm_at_1400_documents_with_no_index(tmp_path_factory):
    docs = corpus(tmp_path_factory)
    cold, cold_s = _timed(lambda: folder_search(docs, "D777-12"))
    warm, warm_s = _timed(lambda: folder_search(docs, "D777-12"))
    print(f"\ndocuments {DOCUMENTS} files: cold {cold_s:.2f}s, warm {warm_s:.2f}s")
    assert cold.state == warm.state == "results" and {h.file for h in cold.hits} == {"doc-0777.txt"}
    assert not any(p.name.startswith(".atlas") for p in docs.iterdir())
    assert cold_s < CEILING_S["docs_cold"] and warm_s < CEILING_S["docs_warm"]
