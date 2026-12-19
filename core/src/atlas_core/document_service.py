"""Transport-neutral client contract for a separately confined document service.

The current platform launcher is not replaced until the service is qualified.
The eventual adapter must authenticate its peer and enforce the byte/deadline
limits during receipt, not after buffering an unbounded reply.
"""

from __future__ import annotations

import hashlib
import os
import re
import resource
import secrets
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

from . import confinement, sandbox
from .document_formats import EXTRACT_SECONDS, MAX_BYTES, Extracted, ExtractionError
from .document_worker import _MAX_REPLY, BINARY_FORMATS, _check_yield, _decode, _encoded_extraction, _exchange, _limit


@dataclass(frozen=True, repr=False)
class ServiceRequest:
    request_id: str
    suffix: str
    data: bytes


@dataclass(frozen=True, repr=False)
class ServiceReply:
    request_id: str
    original_sha256: str
    payload: bytes


class DocumentService(Protocol):
    def exchange(self, request: ServiceRequest, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> ServiceReply: ...


class PrivatePipe(Protocol):
    def exchange(self, frame: bytes, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> bytes: ...


@dataclass(frozen=True)
class ReadinessGatedPipe:
    """Wait for OS qualification before sending bytes on a trusted command.

    Only release wiring that authenticates its helper may supply this command.
    The ready marker is a sequencing check, not peer authentication.
    """

    trusted_command: Sequence[str]

    def exchange(self, frame: bytes, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> bytes:
        if not 1 <= max_reply_bytes <= _MAX_REPLY + _FRAME_REPLY_HEADER or not 1 <= len(frame) <= MAX_BYTES + _FRAME_REQUEST_MAX:
            raise ExtractionError("unreadable")
        return _exchange(
            self.trusted_command,
            frame,
            timeout=min(timeout, EXTRACT_SECONDS),
            import_paths=(),
            yield_to=yield_to,
            require_ready=_SERVICE_READY,
            max_output=max_reply_bytes,
        )


@dataclass(frozen=True)
class FramedDocumentService:
    """Adapter for a caller-supplied, authenticated and bounded local pipe."""

    pipe: PrivatePipe

    def exchange(self, request: ServiceRequest, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> ServiceReply:
        _validate_request(request)
        frame = f"{request.request_id} {request.suffix} {len(request.data)}\n".encode("ascii") + request.data
        limit = min(_MAX_REPLY, max_reply_bytes) + _FRAME_REPLY_HEADER
        result = self.pipe.exchange(frame, timeout=timeout, max_reply_bytes=limit, yield_to=yield_to)
        if type(result) is not bytes or len(result) > limit:
            raise ExtractionError("unreadable")
        return decode_service_frame(result)


_FRAME_REQUEST = re.compile(rb"([a-f0-9]{32}) (\.[a-z]{3,4}) ([1-9][0-9]{0,6})\n")
_FRAME_REPLY = re.compile(rb"([a-f0-9]{32}) ([a-f0-9]{64})\n")
_FRAME_REQUEST_MAX = 48
_FRAME_REPLY_HEADER = 98
_SERVICE_READY = b"atlas-document-service-ready-v1\n"


def _qualify_mac_worker() -> None:
    if sys.platform != "darwin" or sandbox.verify_launcher_sandbox() != "launcher":
        raise ExtractionError("unreadable")
    # Test the service's OS-assigned temp directory too: denying /private/tmp
    # alone does not establish that the service cannot write to its own temp.
    raw_temp = os.environ.get("TMPDIR")
    if not raw_temp:
        raise ExtractionError("unreadable")
    temp = Path(raw_temp).resolve(strict=True)
    if temp.name != "T" or not temp.is_dir() or not temp.is_relative_to("/private/var/folders"):
        raise ExtractionError("unreadable")
    confinement.verify({"service_temp_write": lambda: confinement._try_write(str(temp))})
    _limit(resource.RLIMIT_CORE, 0)
    _limit(resource.RLIMIT_FSIZE, 0)
    _limit(resource.RLIMIT_CPU, int(EXTRACT_SECONDS) + 1)


def _validate_request(request: ServiceRequest) -> None:
    if (
        type(request) is not ServiceRequest
        or not isinstance(request.request_id, str)
        or re.fullmatch(r"[a-f0-9]{32}", request.request_id) is None
        or not isinstance(request.suffix, str)
        or request.suffix not in BINARY_FORMATS
        or type(request.data) is not bytes
        or not 1 <= len(request.data) <= MAX_BYTES
    ):
        raise ExtractionError("unreadable")


def _serve_qualified(request: ServiceRequest) -> ServiceReply:
    reply = _encoded_extraction(request.suffix, request.data)
    if not 1 <= len(reply) <= _MAX_REPLY:
        raise ExtractionError("oversized")
    return ServiceReply(request.request_id, hashlib.sha256(request.data).hexdigest(), reply)


def serve_one(request: ServiceRequest) -> ServiceReply:
    """One request in a disposable Mac helper; never call this in the Core."""
    _validate_request(request)
    try:
        _qualify_mac_worker()
    except (OSError, ValueError, confinement.ConfinementFailed, sandbox.SandboxUnavailable):
        raise ExtractionError("unreadable") from None
    return _serve_qualified(request)


def decode_service_frame(frame: bytes) -> ServiceReply:
    """Decode a reply already capped by the authenticated transport."""
    if not _FRAME_REPLY_HEADER < len(frame) <= _FRAME_REPLY_HEADER + _MAX_REPLY:
        raise ExtractionError("unreadable")
    match = _FRAME_REPLY.fullmatch(frame[:_FRAME_REPLY_HEADER])
    if match is None:
        raise ExtractionError("unreadable")
    return ServiceReply(match[1].decode("ascii"), match[2].decode("ascii"), frame[_FRAME_REPLY_HEADER:])


def run_service_stdio(source: BinaryIO, sink: BinaryIO, *, announce_ready: bool = False) -> int:
    """Accept exactly one bounded frame on private pipes of a qualified helper."""
    try:
        _qualify_mac_worker()
        if announce_ready:
            sink.write(_SERVICE_READY)
            sink.flush()
        header = _FRAME_REQUEST.fullmatch(source.readline(_FRAME_REQUEST_MAX + 1))
        if header is None:
            return 2
        suffix, size = header[2].decode("ascii"), int(header[3])
        if suffix not in BINARY_FORMATS or not 1 <= size <= MAX_BYTES:
            return 2
        data = source.read(size)
        if len(data) != size or source.read(1):
            return 2
        reply = _serve_qualified(ServiceRequest(header[1].decode("ascii"), suffix, data))
        sink.write(f"{reply.request_id} {reply.original_sha256}\n".encode("ascii") + reply.payload)
        return 0
    except (OSError, ValueError, MemoryError, ExtractionError, confinement.ConfinementFailed, sandbox.SandboxUnavailable):
        return 2


def extract_via_service(service: DocumentService, suffix: str, data: bytes, *, yield_to: Callable[[], bool] | None = None) -> Extracted:
    """Send only selected bytes, accept only the matching bounded response."""
    if suffix not in BINARY_FORMATS:
        raise ExtractionError("unsupported_format")
    if not isinstance(data, bytes) or not data:
        raise ExtractionError("unreadable")
    if len(data) > MAX_BYTES:
        raise ExtractionError("oversized")
    _check_yield(yield_to)
    request = ServiceRequest(secrets.token_hex(16), suffix, data)
    expected_digest = hashlib.sha256(data).hexdigest()
    try:
        reply = service.exchange(request, timeout=EXTRACT_SECONDS, max_reply_bytes=_MAX_REPLY, yield_to=yield_to)
    except TimeoutError:
        raise ExtractionError("timeout") from None
    except OSError:
        raise ExtractionError("unreadable") from None
    _check_yield(yield_to)
    if (
        not isinstance(reply, ServiceReply)
        or reply.request_id != request.request_id
        or reply.original_sha256 != expected_digest
        or not isinstance(reply.payload, bytes)
        or not 1 <= len(reply.payload) <= _MAX_REPLY
    ):
        raise ExtractionError("unreadable")
    extracted = _decode(reply.payload)
    if bool(extracted.pages) != (suffix == ".pdf"):
        raise ExtractionError("unreadable")
    return extracted


if __name__ == "__main__":
    sys.exit(2 if sys.argv[1:] else run_service_stdio(sys.stdin.buffer, sys.stdout.buffer, announce_ready=True))
