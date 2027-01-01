"""After scripts/setup_mac.sh on a test Mac: the installed Atlas reads one made-up PDF and answers one question from it.

Only for a test machine: it puts a made-up file in the chosen documents folder. Prints each result; exit 0 only when all hold.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for part in ("core/tests", "scripts", "core/src", "kit/src"):
    sys.path.insert(0, str(ROOT / part))

from owner_setup import DATA, client  # noqa: E402
from synthetic_files import pdf  # noqa: E402

LINES = [
    "Boiler service agreement",
    "The boiler service at Fernhill costs 148.50 euro.",
    "The next service is on 14 March 2027.",
]


def until(what: str, look: Any, seconds: float) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if (found := look()) is not None:
                return found
        except Exception as error:  # noqa: BLE001 - the Core may still be starting
            last = type(error).__name__
            if time.monotonic() + 1 >= end:
                print(what, "last error:", last)
        time.sleep(1)
    print("FAILED:", what, flush=True)
    return None


def reader() -> bool:
    from atlas_core import sandbox
    from atlas_core.document_worker import _runtime_paths, extract_binary

    try:
        text = extract_binary(".pdf", pdf([LINES])).text
        print("PDF read in its closed worker:", "148.50" in text, flush=True)
        return "148.50" in text
    except Exception as error:  # noqa: BLE001 - shown for the test machine
        print("PDF not read:", repr(error))
        roots, files, _ = _runtime_paths()
        profile = sandbox.mac_document_strict_profile(roots, files, sys.executable)
        done = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                profile,
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                sandbox._DOCUMENT_PROOF,
                "/etc/hosts",
            ],
            capture_output=True,
            text=True,
            cwd="/",
            check=False,
        )
        print(done.returncode, done.stdout[-600:], done.stderr[-1200:])
        return False


def pictures() -> bool:
    """Apple's own recognition reads a scan and a photo, as they come attached to a mail or lie in the documents folder."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    from atlas_core.picture_text import read_pictures

    sheet = Image.new("RGB", (1200, 400), "white")
    ImageDraw.Draw(sheet).text((60, 150), "Total due 148.50 euro", fill="black", font=ImageFont.load_default(size=64))
    for suffix, kind in ((".pdf", "PDF"), (".jpg", "JPEG")):
        held = io.BytesIO()
        sheet.save(held, kind)
        seen = read_pictures(held.getvalue(), suffix)
        print(f"read from a {suffix} picture:", repr(seen), flush=True)
        if "148.50" not in seen:
            return False
    return True


def answer(core: Any) -> bool:
    folder = Path((Path.home() / ".atlas_docs_folder").read_text().strip())
    (folder / "boiler-service.pdf").write_bytes(pdf([LINES]))
    print("allowed:", [g["source_type"] for g in core.enable(["documents"])["grants"]])
    core.set_watcher("documents", update_now=True)
    question = "What does the boiler service at Fernhill cost?"
    for attempt in range(3):
        time.sleep(20)
        print("documents:", str(core.get("/v1/watchers"))[:700], flush=True)
        task = core.ask(
            question, ["documents"], budget={"max_seconds": 600, "max_retries": 1}
        )

        def ended(task: str = task) -> Any:
            state = core.get(f"/v1/tasks/{task}")
            return (
                state
                if state["state"] in ("completed", "failed", "cancelled", "partially_completed")
                else None
            )

        state = until("the task ends", ended, 240)
        try:
            reply = core.get(f"/v1/tasks/{task}/answer")
        except Exception as error:  # noqa: BLE001
            reply = {"text": f"no answer: {error}"}
        print("try", attempt + 1, state and state["state"], "->", reply, flush=True)
        if "148.50" in str(reply.get("text", reply)):
            return True
    return False


def outside(core: Any) -> bool:
    """Weather for a made-up owner's city, and one public search with the default search address."""
    weather = core.get("/v1/weather")
    print("weather:", weather.get("status"), flush=True)
    template = (DATA / "search-service").read_text().strip()
    core.post_json(
        "/v1/settings/public-research", {"template": template, "chat_internet": True}
    )
    found = core.public_only_search("Utrecht Dom Tower")
    print("search:", str(found)[:400], flush=True)
    return weather.get("status") == "ok"


def main() -> int:
    (DATA / "weather.json").write_text('{"location": "Utrecht"}')
    ok = all([reader(), pictures()])
    log = (DATA / "smoke.log").open("wb")
    core_process = subprocess.Popen(
        [
            sys.executable,
            "apps/host/run_core.py",
            "--data-dir",
            str(DATA),
            "--wait-seconds",
            "0",
        ],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
    )
    try:
        core = client(DATA)
        up = until("the Core answers", lambda: core.get("/v1/consent"), 90)
        print("Core started:", up is not None, flush=True)
        if up is None:
            print((DATA / "smoke.log").read_text()[-2000:])
            return 1
        choice = core.get("/v1/model-choice")
        print("model:", choice, flush=True)
        try:
            ok = outside(core) and ok
        except Exception as error:  # noqa: BLE001 - reported, and the question is still asked
            print("weather or search failed:", repr(error), flush=True)
            ok = False
        ok = answer(core) and ok
    finally:
        core_process.terminate()
        core_process.wait(30)
    if not ok:
        print((DATA / "smoke.log").read_text(errors="replace")[-6000:])
    print("RESULT:", "works" if ok else "does not work yet")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
