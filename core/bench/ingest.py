"""Ingestion and search benchmark over SYNTHETIC data at the owner's stated scale (about 26,000 mail messages and 1,400 documents), WP3.6.

Usage (from core/):  python bench/ingest.py [--mail N] [--docs N] [--queries N] [--json]

What the numbers are: wall-clock times of the Python reference Core's indexes on the machine named in the report (printed with it). They are NOT target-Mac numbers: the Mac mini
with a real Mail store, a real disk and FileVault is a different machine, and no claim about it follows from a run on Linux. They are also not quality figures. The data is
generated (invented words, no real text); the mailbox is in memory, so the reading cost of a real Mail store is not included.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import resource
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from conftest import KEY

from atlas_core import mail_safety
from atlas_core.access import AllowAll
from atlas_core.documents import DocumentIndex
from atlas_core.mail import InMemoryMailbox, MailIndex

OWNER_MAIL, OWNER_DOCS = 26_000, 1_400
FOREGROUND_MIN_PENDING = 2
MAX_FOREGROUND_ROUNDS = 16
WORDS = (
    "invoice",
    "meeting",
    "budget",
    "report",
    "contract",
    "payment",
    "schedule",
    "review",
    "travel",
    "support",
    "project",
    "delivery",
    "quote",
    "renewal",
    "agenda",
    "notes",
)


def sentence(rng: random.Random, n: int) -> str:
    return " ".join(rng.choice(WORDS) + str(rng.randrange(1000)) for _ in range(n))


def make_mail(rng: random.Random, count: int) -> list[dict]:
    return [
        {
            "message_id": f"m{i:07d}@example.invalid",
            "sender": f"person{i % 300}@example.invalid",
            "date": f"{2015 + i % 11}-{1 + i % 12:02d}-{1 + i % 27:02d}T09:00:00+00:00",
            "subject": sentence(rng, 4),
            "body": "\n\n".join(sentence(rng, 25) for _ in range(3)),
        }
        for i in range(count)
    ]


def make_docs(rng: random.Random, folder: Path, count: int) -> None:
    for i in range(count):
        sub = folder / f"d{i % 40:02d}"
        sub.mkdir(exist_ok=True)
        (sub / f"doc{i:05d}.txt").write_text("\n\n".join(sentence(rng, 40) for _ in range(6)), encoding="utf-8")


def drain(index, step: int = 200, *, scan: bool = True) -> int:
    if scan:
        index.scan()
    slices = 0
    while index.run(step)["pending"]:
        slices += 1
    return slices + 1


def probe_foreground(index, source_type: str, query: str, boundary: str) -> dict:
    """Measure one queued search with a background slice already at a real item boundary."""
    at_item, queued = threading.Event(), threading.Event()
    previous = index.hook

    def at_boundary(event: str) -> None:
        if event == boundary and not at_item.is_set():
            at_item.set()
            if not queued.wait(10):
                raise RuntimeError("foreground_probe_did_not_queue")

    before = index.coverage()
    if before["pending"] < FOREGROUND_MIN_PENDING:
        return {"state": "not_enough_pending_items", "background_slices": 0}
    index.hook = at_boundary
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(index.run, 200, yield_to=queued.is_set)
            if not at_item.wait(10):
                queued.set()
                worker.result()
                raise RuntimeError("foreground_probe_did_not_reach_item")
            began = time.perf_counter()
            queued.set()
            hits = list(index.search(source_type, query))
            elapsed = round((time.perf_counter() - began) * 1000, 2)
            result = worker.result(timeout=30)
    finally:
        index.hook = previous
    return {
        "state": "measured_local_index_only",
        "background_slices": 1,
        "indexed_before_request": before["searched"],
        "search_ms": elapsed,
        "matches": len(hits),
        "pending_after_foreground_request": result["pending"],
        "yielded_with_index_work_remaining": result["pending"] > 0,
    }


def measure_foreground_rounds(index, source_type: str, boundary: str, rounds: int) -> dict:
    index.scan()
    count = index.coverage()["total"]
    index.run(1)
    slices = 1
    samples: list[dict] = []
    for sample in range(rounds):
        target = count * sample // rounds
        # Run bounded batches between milestones, never publishing an incomplete probe as a success.
        while (remaining := target - index.coverage()["searched"]) > 0:
            progress = index.run(min(remaining, 200))
            slices += 1
            if not progress["indexed_now"]:
                break
        result = probe_foreground(index, source_type, "foregroundprobesentinel", boundary)
        slices += result["background_slices"]
        if result["state"] != "measured_local_index_only":
            break
        samples.append(result)
    if not samples:
        return {"state": "not_enough_pending_items", "background_slices": slices, "rounds_requested": rounds, "rounds_measured": 0}
    timings = [sample["search_ms"] for sample in samples]
    return samples[0] | {
        "background_slices": slices,
        "rounds_requested": rounds,
        "rounds_measured": len(samples),
        "rounds_complete": len(samples) == rounds,
        "samples": samples,
        "p95_search_ms": percentile(timings, 0.95),
        "all_found_indexed_data": all(sample["matches"] > 0 for sample in samples),
        "all_yielded_with_work_remaining": all(sample["yielded_with_index_work_remaining"] for sample in samples),
    }


def percentile(values: list[float], q: float) -> float:
    return sorted(values)[min(len(values) - 1, int(q * len(values)))]


def queries(index, source_type: str, rng: random.Random, count: int) -> dict:
    samples = []
    for _ in range(count):
        q = " ".join(rng.choice(WORDS) + str(rng.randrange(1000)) for _ in range(3)) + " " + rng.choice(WORDS)
        began = time.perf_counter()
        list(index.search(source_type, q))
        samples.append((time.perf_counter() - began) * 1000)
    return {"queries": count, "p50_ms": round(statistics.median(samples), 2), "p95_ms": round(percentile(samples, 0.95), 2), "max_ms": round(max(samples), 2)}


def measure(mail: int, docs: int, query_count: int, seed: int = 1, *, foreground_probe: bool = False, foreground_rounds: int = 1) -> dict:
    if not 1 <= foreground_rounds <= MAX_FOREGROUND_ROUNDS:
        raise ValueError("invalid_foreground_rounds")
    rng = random.Random(seed)
    out: dict = {
        "label": {
            "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}, {os.cpu_count()} CPUs",
            "data": "synthetic, generated; in-memory mailbox; local temp disk",
            "meaning": "developer-machine wall-clock of the Python reference Core. NOT target-Mac evidence (Mail store, disk and FileVault differ) and NOT a quality measure.",
            "scale": {"mail": mail, "docs": docs, "owner_scale": {"mail": OWNER_MAIL, "docs": OWNER_DOCS}},
            "includes_foreground_probe": foreground_probe,
        }
    }
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        began = time.perf_counter()
        messages = make_mail(rng, mail)
        if foreground_probe:
            for message in messages:
                message["subject"] += " foregroundprobesentinel"
        index = MailIndex(root / "mail.db", KEY, InMemoryMailbox(messages), "mail", access=AllowAll())
        mail_probe = measure_foreground_rounds(index, "mail", "msg:before", foreground_rounds) if foreground_probe else None
        slices = drain(index, scan=not foreground_probe)
        if mail_probe is not None:
            slices += mail_probe["background_slices"]
        out["mail"] = {
            "index_seconds": round(time.perf_counter() - began, 2),
            "slices": slices,
            "coverage": {k: v for k, v in index.coverage().items() if k in ("total", "searched", "pending", "failed", "complete")},
        }
        out["mail"]["search"] = queries(index, "mail", rng, query_count)
        if mail_probe is not None:
            out["mail"]["foreground_probe"] = mail_probe
        index.close()
        folder = root / "docs"
        folder.mkdir()
        make_docs(rng, folder, docs)
        if foreground_probe:
            for doc in folder.glob("*/*.txt"):
                with doc.open("a", encoding="utf-8") as handle:
                    handle.write("\n\nforegroundprobesentinel")
        began = time.perf_counter()
        dindex = DocumentIndex(root / "docs.db", KEY, folder, "documents", access=AllowAll())
        doc_probe = measure_foreground_rounds(dindex, "documents", "doc:before", foreground_rounds) if foreground_probe else None
        slices = drain(dindex, scan=not foreground_probe)
        if doc_probe is not None:
            slices += doc_probe["background_slices"]
        out["documents"] = {
            "index_seconds": round(time.perf_counter() - began, 2),
            "slices": slices,
            "coverage": {k: v for k, v in dindex.coverage().items() if k in ("total", "searched", "pending", "failed", "complete")},
        }
        out["documents"]["search"] = queries(dindex, "documents", rng, query_count)
        if doc_probe is not None:
            out["documents"]["foreground_probe"] = doc_probe
        dindex.close()
        out["db_bytes"] = {p.name: p.stat().st_size for p in sorted(root.glob("*.db"))}
    out["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    return out


def main() -> None:
    mail_safety.scan_now = lambda _data: None  # synthetic mail: reading speed is measured here, not the virus scanner
    parser = argparse.ArgumentParser()
    parser.add_argument("--mail", type=int, default=OWNER_MAIL)
    parser.add_argument("--docs", type=int, default=OWNER_DOCS)
    parser.add_argument("--queries", type=int, default=50)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--foreground-probe", action="store_true", help="measure synthetic searches queued during each index build")
    parser.add_argument(
        "--foreground-rounds",
        type=int,
        default=1,
        choices=range(1, MAX_FOREGROUND_ROUNDS + 1),
        help="spread repeated foreground probes across successive stages of each index build",
    )
    args = parser.parse_args()
    report = measure(args.mail, args.docs, args.queries, foreground_probe=args.foreground_probe, foreground_rounds=args.foreground_rounds)
    print(json.dumps(report, indent=None if args.json else 2))


if __name__ == "__main__":
    main()
