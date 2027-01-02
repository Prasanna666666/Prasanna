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
from enum import IntEnum
from pathlib import Path
from typing import BinaryIO, Protocol

from . import confinement, sandbox
from .document_formats import EXTRACT_SECONDS, MAX_DOCUMENT_BYTES, Extracted, ExtractionError, max_bytes
from .document_worker import _MAX_REPLY, BINARY_FORMATS, _check_yield, _decode, _encoded_extraction, _exchange, _limit


@dataclass(frozen=True, repr=False)
class ServiceRequest:
    """A request to the document service: its request ID, file suffix and data."""

    request_id: str
    suffix: str
    data: bytes


@dataclass(frozen=True, repr=False)
class ServiceReply:
    """A reply from the document service: its request ID and the digest of the original data."""

    request_id: str
    original_sha256: str
    payload: bytes


class DocumentService(Protocol):
    """Service that sends a document to a private worker and returns its extracted reply."""

    def exchange(self, request: ServiceRequest, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> ServiceReply:
        """Send a document request to the service and return its reply within the time limit."""
        ...


class PrivatePipe(Protocol):
    """Private channel that sends a frame to the document worker and returns the raw reply."""

    def exchange(self, frame: bytes, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> bytes:
        """Send a frame to the private channel and return the raw reply within the time limit."""
        ...


@dataclass(frozen=True)
class ReadinessGatedPipe:
    """Wait for OS qualification before sending bytes on a trusted command.

    Only release wiring that authenticates its helper may supply this command.
    The ready marker is a sequencing check, not peer authentication.
    """

    trusted_command: Sequence[str]

    def exchange(self, frame: bytes, *, timeout: float, max_reply_bytes: int, yield_to: Callable[[], bool] | None) -> bytes:
        """Send a frame over the private pipe and return the raw reply, checking the size limits first."""
        if not 1 <= max_reply_bytes <= _MAX_REPLY + _FRAME_REPLY_HEADER or not 1 <= len(frame) <= MAX_DOCUMENT_BYTES + _FRAME_REQUEST_MAX:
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
        """Send a document request through the private pipe and return the parsed reply."""
        _validate_request(request)
        frame = f"{request.request_id} {request.suffix} {len(request.data)}\n".encode("ascii") + request.data
        limit = min(_MAX_REPLY, max_reply_bytes) + _FRAME_REPLY_HEADER
        result = self.pipe.exchange(frame, timeout=timeout, max_reply_bytes=limit, yield_to=yield_to)
        if type(result) is not bytes or len(result) > limit:
            raise ExtractionError("unreadable")
        return decode_service_frame(result)


_FRAME_REQUEST = re.compile(rb"([a-f0-9]{32}) (\.[a-z]{3,4}) ([1-9][0-9]{0,7})\n")
_FRAME_REPLY = re.compile(rb"([a-f0-9]{32}) ([a-f0-9]{64})\n")
_FRAME_REQUEST_MAX = 48
_FRAME_REPLY_HEADER = 98
_SERVICE_READY = b"atlas-document-service-ready-v1\n"


class _StartupStatus(IntEnum):
    OS_BOUNDARY = 41
    TEMP_UNAVAILABLE = 42
    TEMP_WRITE_NOT_DENIED = 43
    RESOURCE_LIMITS = 44
    READY_WITHOUT_INPUT = 45


class _WorkerNotReady(ExtractionError):
    def __init__(self, status: _StartupStatus) -> None:
        super().__init__("unreadable")
        self.status = status


def _verify_temp_writes_denied(worker_temp: Path, service_temp: str | None) -> None:
    checks: dict[str, Callable[[], object]] = {
        "worker_temp_write": lambda: confinement._try_write(str(worker_temp)),
    }
    # A native helper, when one is configured, sets this second path itself. It is not a request
    # input, and is absent for the deliberately standalone synthetic worker.
    if service_temp is not None:
        try:
            candidate = Path(service_temp)
            if not candidate.is_absolute() or candidate == Path("/"):
                raise _WorkerNotReady(_StartupStatus.TEMP_UNAVAILABLE)
            canonical = candidate.resolve(strict=True)
            if canonical == Path("/") or not canonical.is_dir():
                raise _WorkerNotReady(_StartupStatus.TEMP_UNAVAILABLE)
        except (OSError, RuntimeError, ValueError):
            raise _WorkerNotReady(_StartupStatus.TEMP_UNAVAILABLE) from None
        if canonical != worker_temp:
            checks["service_temp_write"] = lambda: confinement._try_write(str(canonical))
    try:
        confinement.verify(checks)
    except confinement.ConfinementFailed:
        raise _WorkerNotReady(_StartupStatus.TEMP_WRITE_NOT_DENIED) from None


def _qualify_mac_worker() -> None:
    try:
        if sys.platform != "darwin" or sandbox.verify_launcher_sandbox() != "launcher":
            raise _WorkerNotReady(_StartupStatus.OS_BOUNDARY)
    except sandbox.SandboxUnavailable:
        raise _WorkerNotReady(_StartupStatus.OS_BOUNDARY) from None
    # The native bootstrap supplies its own OS-assigned directory, not the parent's
    # environment. A writable service temp directory still fails closed.
    try:
        raw_temp = os.environ.get("TMPDIR")
        if not raw_temp:
            raise _WorkerNotReady(_StartupStatus.TEMP_UNAVAILABLE)
        temp = Path(raw_temp).resolve(strict=True)
        if temp.name != "T" or not temp.is_dir() or not temp.is_relative_to("/private/var/folders"):
            raise _WorkerNotReady(_StartupStatus.TEMP_UNAVAILABLE)
    except (OSError, RuntimeError, ValueError):
        raise _WorkerNotReady(_StartupStatus.TEMP_UNAVAILABLE) from None
    _verify_temp_writes_denied(temp, os.environ.get("ATLAS_READER_SERVICE_TEMP"))
    try:
        _limit(resource.RLIMIT_CORE, 0)
        _limit(resource.RLIMIT_FSIZE, 0)
        _limit(resource.RLIMIT_CPU, int(EXTRACT_SECONDS) + 1)
    except (OSError, ValueError):
        raise _WorkerNotReady(_StartupStatus.RESOURCE_LIMITS) from None


def _validate_request(request: ServiceRequest) -> None:
    if (
        type(request) is not ServiceRequest
        or not isinstance(request.request_id, str)
        or re.fullmatch(r"[a-f0-9]{32}", request.request_id) is None
        or not isinstance(request.suffix, str)
        or request.suffix not in BINARY_FORMATS
        or type(request.data) is not bytes
        or not 1 <= len(request.data) <= max_bytes(request.suffix)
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


def _read_service_request(source: BinaryIO, raw_header: bytes) -> ServiceReply:
    header = _FRAME_REQUEST.fullmatch(raw_header)
    if header is None:
        raise ExtractionError("unreadable")
    suffix, size = header[2].decode("ascii"), int(header[3])
    if suffix not in BINARY_FORMATS or not 1 <= size <= max_bytes(suffix):
        raise ExtractionError("unreadable")
    data = source.read(size)
    if len(data) != size or source.read(1):
        raise ExtractionError("unreadable")
    return _serve_qualified(ServiceRequest(header[1].decode("ascii"), suffix, data))


def run_service_stdio(source: BinaryIO, sink: BinaryIO, *, announce_ready: bool = False) -> int:
    """Accept exactly one bounded frame on private pipes of a qualified helper."""
    try:
        _qualify_mac_worker()
        if announce_ready:
            sink.write(_SERVICE_READY)
            sink.flush()
        raw_header = source.readline(_FRAME_REQUEST_MAX + 1)
        if announce_ready and raw_header == b"":
            return _StartupStatus.READY_WITHOUT_INPUT
        reply = _read_service_request(source, raw_header)
        sink.write(f"{reply.request_id} {reply.original_sha256}\n".encode("ascii") + reply.payload)
        return 0
    except _WorkerNotReady as failure:
        return failure.status if announce_ready else 2
    except (OSError, ValueError, MemoryError, ExtractionError, confinement.ConfinementFailed, sandbox.SandboxUnavailable):
        return 2


def extract_via_service(service: DocumentService, suffix: str, data: bytes, *, yield_to: Callable[[], bool] | None = None) -> Extracted:
    """Send only selected bytes, accept only the matching bounded response."""
    if suffix not in BINARY_FORMATS:
        raise ExtractionError("unsupported_format")
    if not isinstance(data, bytes) or not data:
        raise ExtractionError("unreadable")
    if len(data) > max_bytes(suffix):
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
