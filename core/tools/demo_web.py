"""DEMO website, synthetic data only, bound to 127.0.0.1 only. Serves one page that lists the scripted questions;
choosing one asks the synthetic Core and shows the cited answer. The model is a scripted stand-in: only the listed
questions have answers. Run from the repository root:  python3 core/tools/demo_web.py   then open http://127.0.0.1:8765
"""

from __future__ import annotations

import html
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT.parent / "kit" / "src"), str(ROOT / "client"), str(ROOT / "tests")]
HOST, PORT = "127.0.0.1", 8765


def build_world(tmp: Path):
    from test_app import World
    from test_client import harness

    world = World(tmp)
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    cases = [(c["id"], c["question"]) for c in json.loads(harness.SET_FILE.read_text(encoding="utf-8"))["cases"]]
    return world, dict(cases)


def ask(world, case_id: str) -> dict:
    question, scope = world.question(case_id)  # also selects the scripted answer for this case
    view = world.client().run_question(question, scope)
    return {
        "question": question,
        "answer": view["text"],
        "citations": [c["quote"] for c in view["citations"]],
        "model": "Model: scripted stand-in for this demo (no real model is used).",
    }


def page(cases: dict[str, str], result: dict | None) -> bytes:
    items = "".join(f'<li><a href="/?case={html.escape(k)}">{html.escape(v)}</a></li>' for k, v in cases.items())
    shown = ""
    if result:
        cites = "".join(f"<li>{html.escape(c)}</li>" for c in result["citations"]) or "<li>none</li>"
        shown = (
            f"<section><h2>{html.escape(result['question'])}</h2><p><strong>Answer:</strong> {html.escape(result['answer'])}</p>"
            f"<p><strong>Cited:</strong></p><ul>{cites}</ul><p><small>{html.escape(result['model'])}</small></p></section>"
        )
    return (
        "<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas demo</title><style>body{font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem;line-height:1.5}"
        "a{color:#0b5cad}</style></head><body><h1>Atlas demo</h1>"
        "<p><em>Synthetic data and a scripted model. Not the product: the model is a stand-in, and only these questions have answers.</em></p>"
        f"<h2>Questions</h2><ul>{items}</ul>{shown}</body></html>"
    ).encode("utf-8")


def make_handler(world, cases):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet; nothing from answers is logged
            return

        def do_GET(self):
            query = parse_qs(urlsplit(self.path).query)
            case = query.get("case", [""])[0]
            if urlsplit(self.path).path not in ("/", ""):
                self.send_error(404)
                return
            result = None
            if case:
                if case not in cases:
                    self.send_error(400, "unknown question")
                    return
                with lock:
                    result = ask(world, case)
            body = page(cases, result)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    world, cases = build_world(Path(tmp.name))
    server = ThreadingHTTPServer((HOST, PORT), make_handler(world, cases))
    print(f"Atlas demo at http://{HOST}:{PORT}  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        world.close()
        tmp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
