"""Run a binary document parser with a wall-clock and output budget, over private pipes.

The worker receives bytes only, never a source path or the Core's environment. It
uses the existing platform sandbox. On Linux the sandbox denies socket
creation and the worker has an address-space limit. On macOS the launcher profile
also denies writes and the usual private folders. The profiles do not constitute
a portable filesystem allowlist.
"""

from __future__ import annotations

import json
import os
import resource
import selectors
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from typing import Any

from . import sandbox
from .document_formats import EXTRACT_SECONDS, EXTRACTORS, MAX_BLOCKS, MAX_BYTES, MAX_PAGES, MAX_TEXT_CHARS, Extracted, ExtractionError

_CHUNK = 65536
_MAX_REPLY = 6 * MAX_TEXT_CHARS + 256_000  # JSON may use six bytes per control character, plus block and page offsets
_ERRORS = frozenset({"corrupt", "encrypted", "oversized", "timeout", "unreadable", "unsupported_format"})
_FORMATS = frozenset({".docx", ".pdf"})
_OFFSET_PAIR = 2


def _transfer(child: subprocess.Popen[bytes], data: bytes, deadline: float) -> bytes:
    assert child.stdin is not None and child.stdout is not None
    pending = memoryview(data)
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        for pipe in (child.stdin, child.stdout):
            os.set_blocking(pipe.fileno(), False)
        selector.register(child.stdout, selectors.EVENT_READ)
        selector.register(child.stdin, selectors.EVENT_WRITE)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            events = selector.select(remaining) if remaining > 0 else []
            if not events:
                raise ExtractionError("timeout")
            for key, event in events:
                if event == selectors.EVENT_READ:
                    chunk = os.read(key.fd, _CHUNK)
                    if not chunk:
                        selector.unregister(key.fd)
                    elif len(output) + len(chunk) > _MAX_REPLY:
                        raise ExtractionError("oversized")
                    else:
                        output.extend(chunk)
                else:
                    try:
                        written = os.write(key.fd, pending[:_CHUNK])
                    except BrokenPipeError:
                        written = len(pending)
                    pending = pending[written:]
                    if not pending:
                        selector.unregister(key.fd)
                        child.stdin.close()
    return bytes(output)


def _exchange(command: Sequence[str], data: bytes, *, timeout: float = EXTRACT_SECONDS) -> bytes:
    deadline = time.monotonic() + timeout
    env = {
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if p and os.path.isabs(p)),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    with subprocess.Popen(  # noqa: S603 - fixed parser entry point, no shell and no user filename
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd="/", close_fds=True, start_new_session=True
    ) as child:
        try:
            output = _transfer(child, data, deadline)
            if child.wait(timeout=max(0, deadline - time.monotonic())) != 0 or not output:
                raise ExtractionError("unreadable")
        except subprocess.TimeoutExpired:
            raise ExtractionError("timeout") from None
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
        return output


def _decode(reply: bytes) -> Extracted:
    try:
        result = json.loads(reply)
        if not isinstance(result, dict):
            raise ValueError
        error = result.get("error")
        if isinstance(error, str) and error in _ERRORS:
            raise ExtractionError(error)
        text, blocks, pages = result["text"], result["blocks"], result["pages"]
        if not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT_CHARS:
            raise ValueError
        text.encode("utf-8")  # JSON permits escaped lone surrogates; SQLite and evidence hashing do not
        if not isinstance(blocks, list) or not 0 < len(blocks) <= MAX_BLOCKS:
            raise ValueError
        checked: list[tuple[int, int]] = []
        end = 0
        for pair in blocks:
            if not isinstance(pair, list) or len(pair) != _OFFSET_PAIR:
                raise ValueError
            start, next_end = pair
            if type(start) is not int or type(next_end) is not int or not end <= start < next_end <= len(text):
                raise ValueError
            checked.append((start, next_end))
            end = next_end
        if not isinstance(pages, list) or len(pages) > MAX_PAGES:
            raise ValueError
        if any(type(p) is not int or not 0 <= p <= len(text) for p in pages) or pages != sorted(set(pages)) or (pages and pages[0] != 0):
            raise ValueError
        return Extracted(text, tuple(checked), pages=tuple(pages))
    except (KeyError, ValueError, RecursionError):
        raise ExtractionError("unreadable") from None


def extract_binary(suffix: str, data: bytes) -> Extracted:
    if suffix not in _FORMATS:
        raise ExtractionError("unsupported_format")
    if len(data) > MAX_BYTES:
        raise ExtractionError("oversized")
    try:
        command = [*sandbox.launch_prefix(), sys.executable, "-P", "-m", "atlas_core.document_worker", suffix]
        extracted = _decode(_exchange(command, data))
        if bool(extracted.pages) != (suffix == ".pdf"):
            raise ExtractionError("unreadable")
        return extracted
    except (sandbox.SandboxUnavailable, OSError):
        raise ExtractionError("unreadable") from None


def _limit(kind: int, cap: int) -> None:
    soft, hard = resource.getrlimit(kind)
    top = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
    resource.setrlimit(kind, (top if soft == resource.RLIM_INFINITY else min(top, soft), top))


def main(suffix: str) -> int:
    try:
        sandbox.install_network_deny(allow_unix=False)
        _limit(resource.RLIMIT_CORE, 0)
        _limit(resource.RLIMIT_FSIZE, 0)  # results use stdout only, and no crash dump is written
        _limit(resource.RLIMIT_CPU, int(EXTRACT_SECONDS) + 1)
        if sys.platform.startswith("linux"):
            _limit(resource.RLIMIT_AS, 768 * 1024 * 1024)
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
        if suffix not in _FORMATS or suffix not in EXTRACTORS:
            raise ExtractionError("unsupported_format")
        result = EXTRACTORS[suffix].extract(data)
        payload: dict[str, Any] = {"text": result.text, "blocks": result.blocks, "pages": result.pages}
    except ExtractionError as failure:
        payload = {"error": failure.reason}
    except MemoryError:
        payload = {"error": "oversized"}
    except (ValueError, OSError, sandbox.SandboxUnavailable):
        payload = {"error": "unreadable"}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
