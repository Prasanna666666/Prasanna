"""DEMO, synthetic data only. Builds a Core in a temporary folder with two documents and a scripted local model,
enables the documents source, asks a question and prints the answer with its citation.

It is NOT the product launcher: the model is a scripted stand-in and the Keychain, signing and Mac permissions are fakes.
Run from the repository root:  python3 core/tools/demo_ask.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT.parent / "kit" / "src"), str(ROOT / "client"), str(ROOT / "tests")]


def main() -> int:
    from test_app import World  # the synthetic composition root the test suite uses

    with tempfile.TemporaryDirectory() as tmp:
        world = World(Path(tmp))
        try:
            core = world.build()
            core.start()
            world.enable(core, "documents")
            world.wait_indexed(core)
            view = world.client().run_question(*world.question("en-total"))
            print("Question:", world.question("en-total")[0])
            print("Answer:  ", view["text"])
            for citation in view["citations"]:
                print("Cited:   ", citation["quote"], "(source:", citation.get("source_id", "?") + ")")
            print("Model:   ", view["model_line"])
        finally:
            world.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
