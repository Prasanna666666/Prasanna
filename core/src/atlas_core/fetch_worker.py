"""The public fetch, run in its own process: the internet-facing boundary (docs/genesis/ADR-HYBRID-ISOLATION.md, PRD-4-17).

The Core's egress gateway still decides everything (allowed host, taint check, resolved and checked public address, redirects, budgets). The worker
gets only one URL, that numeric address, a byte limit and a time limit over a pipe, with a scrubbed environment and working folder "/". On Linux it
confines itself before connecting: file access is the interpreter, system certificates and this package only (no store, key or owner file; nothing
writable), TCP may connect to port 443 only and may not listen, and only IPv4/IPv6 sockets can be opened (no local socket to the Core). The Core
refuses a reply that does not report that. On macOS the worker is only a separate process until the candidate profile is qualified on a Mac.
A failure is a refusal: the Core never fetches the page in its own process instead.

Protocol: request JSON line in; "READY" line out once TLS is up; "GO" line in (the Core has re-checked that the request is still allowed); one JSON
header line and the body out.
"""

from __future__ import annotations

import json
import os
import selectors
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from typing import IO, Any

from . import sandbox
from .egress import Response, UrllibTransport

PORTS: tuple[int, ...] = (443,)
CONFINED = "landlock+landlock_tcp+seccomp_inet"
_HEADER_LIMIT = 16_384
_STARTUP_SECONDS = 10.0  # interpreter start is not network time; the network deadline is enforced inside the worker and here


def _expected_confinement() -> str:
    return CONFINED if sys.platform.startswith("linux") else "process_only"


class IsolatedTransport(UrllibTransport):
    """`UrllibTransport` performed by a fresh confined worker for every request."""

    command: tuple[str, ...] = (sys.executable, "-P", "-B", "-m", "atlas_core.fetch_worker")

    def get(self, url: str, max_bytes: int, *, address: str, deadline: float, still_allowed: Callable[[], None] | None = None) -> Response:
        """Fetch a URL through the confined worker with a byte limit and deadline, stopping if still not allowed."""
        seconds = deadline - monotonic()
        if seconds <= 0:
            raise OSError("deadline")
        env = {
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        request = {"url": url, "max_bytes": max_bytes, "address": address, "seconds": seconds}
        with subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argument list, no shell; the request travels on the pipe
            list(self.command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd="/", close_fds=True, bufsize=0
        ) as child:
            try:
                if child.stdin is None or child.stdout is None:
                    raise OSError("no pipe")
                limit = deadline + _STARTUP_SECONDS
                child.stdin.write(json.dumps(request).encode() + b"\n")
                if _read(child.stdout, len(b"READY\n"), limit) != b"READY\n":
                    raise OSError("fetch worker failed")
                if still_allowed is not None:
                    still_allowed()  # the owner may have withdrawn permission while the connection was set up
                child.stdin.write(b"GO\n")
                raw = _read(child.stdout, _HEADER_LIMIT + max_bytes + 1, limit)
            finally:
                if child.poll() is None:
                    child.kill()
        return _response(raw, max_bytes)


def _read(stream: IO[bytes], limit: int, deadline: float) -> bytes:
    """Up to `limit` bytes, ending early at end of stream (or at the first full READY line when that is what was asked)."""
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while len(data) < limit:
            remaining = deadline - monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise OSError("fetch worker timed out")
            chunk = os.read(stream.fileno(), min(65_536, limit - len(data)))
            if not chunk:
                break
            data.extend(chunk)
    return bytes(data)


def _response(raw: bytes, max_bytes: int) -> Response:
    head, separator, body = raw.partition(b"\n")
    if not separator or len(head) > _HEADER_LIMIT:
        raise OSError("malformed fetch reply")
    reply: Any = json.loads(head)
    if not isinstance(reply, dict) or set(reply) != {"confined", "status", "content_type", "location", "length"}:
        raise OSError("malformed fetch reply")
    if reply["confined"] != _expected_confinement():
        raise OSError("unconfined fetch worker")
    status, kind, location = reply["status"], reply["content_type"], reply["location"]
    if type(status) is not int or not isinstance(kind, str) or not (location is None or isinstance(location, str)):
        raise OSError("malformed fetch reply")
    if reply["length"] != len(body) or len(body) > max_bytes + 1:
        raise OSError("malformed fetch reply")
    return Response(status, kind, body, location)


# -- the worker's side -----------------------------------------------------------------------------------------------------------------------------


def confine() -> str:
    """Irreversible, and applied before the request is read."""
    if not sys.platform.startswith("linux"):
        return "process_only"
    parts = [
        sandbox.install_filesystem_deny(module_roots=[str(Path(__file__).resolve().parents[1])]),
        sandbox.restrict_outbound_tcp(PORTS),
        sandbox.install_internet_only_sockets(),
    ]
    sandbox.install_resource_bounds()
    return "+".join(parts)


def _gate() -> None:
    sys.stdout.buffer.write(b"READY\n")
    sys.stdout.buffer.flush()
    if sys.stdin.buffer.readline() != b"GO\n":
        raise OSError("not allowed")


def main() -> int:
    """Run the fetch worker: confine it, read a request from standard input and write the reply."""
    confined = confine()
    request = json.loads(sys.stdin.buffer.readline())
    response = UrllibTransport().get(
        request["url"], request["max_bytes"], address=request["address"], deadline=monotonic() + request["seconds"], still_allowed=_gate
    )
    head = {
        "confined": confined,
        "status": response.status,
        "content_type": response.content_type,
        "location": response.location,
        "length": len(response.body),
    }
    sys.stdout.buffer.write(json.dumps(head).encode() + b"\n" + response.body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
