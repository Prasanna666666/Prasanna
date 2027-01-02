"""Portable tests of the replacement service's byte handoff, not Mac confinement."""

import hashlib
import io
import json
import sys

import pytest
from synthetic_files import docx

from atlas_core import document_service
from atlas_core.document_formats import EXTRACT_SECONDS, MAX_DOCUMENT_BYTES, ExtractionError
from atlas_core.document_service import (
    FramedDocumentService,
    ReadinessGatedPipe,
    ServiceReply,
    ServiceRequest,
    decode_service_frame,
    extract_via_service,
    run_service_stdio,
    serve_one,
)
from atlas_core.document_worker import _MAX_REPLY, ExtractionDeferred

_DOCUMENT = b"synthetic document"
_TEXT = "Test text."
_PAYLOAD = json.dumps({"text": _TEXT, "blocks": [[0, len(_TEXT)]], "pages": [], "review_pages": []}).encode()


class Service:
    mode = ""
    calls = 0

    def exchange(self, request, *, timeout, max_reply_bytes, yield_to):
        self.calls += 1
        assert vars(request) == {"request_id": request.request_id, "suffix": ".docx", "data": _DOCUMENT}
        assert "synthetic document" not in repr(request)
        assert (timeout, max_reply_bytes) == (EXTRACT_SECONDS, _MAX_REPLY)
        if self.mode == "timeout":
            raise TimeoutError("not a public error")
        if self.mode == "missing":
            raise OSError("not a public error")
        return ServiceReply(
            request_id=request.request_id if self.mode != "stale" else "different",
            original_sha256=hashlib.sha256(request.data).hexdigest() if self.mode != "wrong_file" else "0" * 64,
            payload=_PAYLOAD if self.mode != "over_budget" else b"x" * (_MAX_REPLY + 1),
        )


def test_service_passes_only_selected_bytes_and_preserves_exact_extraction():
    service = Service()
    result = extract_via_service(service, ".docx", _DOCUMENT)
    assert result.text == _TEXT and result.blocks == ((0, len(_TEXT)),)
    assert service.calls == 1


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("stale", "unreadable"),
        ("wrong_file", "unreadable"),
        ("over_budget", "unreadable"),
        ("missing", "unreadable"),
        ("timeout", "timeout"),
    ],
)
def test_service_rejects_mismatched_or_unavailable_reply(mode, reason):
    service = Service()
    service.mode = mode
    with pytest.raises(ExtractionError) as error:
        extract_via_service(service, ".docx", _DOCUMENT)
    assert error.value.reason == reason
    assert "not a public error" not in str(error.value)
    assert service.calls == 1


@pytest.mark.parametrize(
    ("suffix", "data", "reason"),
    [
        (".dmg", _DOCUMENT, "unsupported_format"),
        (".docx", b"", "unreadable"),
        (".docx", b"x" * (MAX_DOCUMENT_BYTES + 1), "oversized"),
    ],
)
def test_service_stops_invalid_input_before_transport(suffix, data, reason):
    service = Service()
    with pytest.raises(ExtractionError) as error:
        extract_via_service(service, suffix, data)
    assert error.value.reason == reason
    assert service.calls == 0


def test_service_never_delivers_when_cancelled_after_receipt():
    service = Service()
    with pytest.raises(ExtractionDeferred):
        extract_via_service(service, ".docx", _DOCUMENT, yield_to=lambda: service.calls == 1)
    assert service.calls == 1


def test_helper_refuses_to_parse_if_temp_write_denial_is_not_proven(monkeypatch):
    seen = []

    def unqualified():
        seen.append("qualify")
        raise document_service.confinement.ConfinementFailed("service_temp_write")

    def forbidden(*args):
        raise AssertionError("an unqualified helper cannot call a parser")

    monkeypatch.setattr(document_service, "_qualify_mac_worker", unqualified)
    monkeypatch.setattr(document_service, "_encoded_extraction", forbidden)
    with pytest.raises(ExtractionError, match=r"^unreadable$"):
        serve_one(ServiceRequest("a" * 32, ".docx", _DOCUMENT))
    assert seen == ["qualify"]


def test_helper_refuses_unrecognized_request_before_qualification(monkeypatch):
    def forbidden():
        raise AssertionError("invalid input must not reach startup or parsing")

    monkeypatch.setattr(document_service, "_qualify_mac_worker", forbidden)
    with pytest.raises(ExtractionError, match=r"^unreadable$"):
        serve_one(ServiceRequest("invalid request ID", ".docx", _DOCUMENT))


def test_qualified_service_contract_uses_real_document_decoder(monkeypatch):
    calls = []

    def qualify():
        calls.append("qualify")

    class LocalFixture:
        @staticmethod
        def exchange(request, **_):
            return serve_one(request)

    monkeypatch.setattr(document_service, "_qualify_mac_worker", qualify)
    result = extract_via_service(LocalFixture(), ".docx", docx(["The synthetic total is 42 euros."]))
    assert result.text == "The synthetic total is 42 euros."
    assert calls == ["qualify"]


def test_stream_receiver_does_not_read_input_before_qualification(monkeypatch):
    class NoRead(io.BytesIO):
        def readline(self, *args):
            raise AssertionError("an unqualified helper must never read the request")

    def unqualified():
        raise document_service.confinement.ConfinementFailed("service_temp_write")

    monkeypatch.setattr(document_service, "_qualify_mac_worker", unqualified)
    out = io.BytesIO()
    assert run_service_stdio(NoRead(), out) == 2 and not out.getvalue()


@pytest.mark.parametrize(
    "stage",
    [
        document_service._StartupStatus.OS_BOUNDARY,
        document_service._StartupStatus.TEMP_UNAVAILABLE,
        document_service._StartupStatus.TEMP_WRITE_NOT_DENIED,
        document_service._StartupStatus.RESOURCE_LIMITS,
    ],
)
def test_startup_status_does_not_read_input_or_publish_readiness(monkeypatch, stage):
    class NoRead(io.BytesIO):
        def readline(self, *args):
            raise AssertionError("startup failure must never read a document")

    def fail():
        raise document_service._WorkerNotReady(stage)

    monkeypatch.setattr(document_service, "_qualify_mac_worker", fail)
    out = io.BytesIO()
    assert run_service_stdio(NoRead(), out, announce_ready=True) == stage
    assert out.getvalue() == b""


def test_container_temp_is_checked_even_if_the_worker_temp_is_denied(tmp_path, monkeypatch):
    worker_temp = tmp_path / "worker"
    service_temp = tmp_path / "service"
    worker_temp.mkdir()
    service_temp.mkdir()
    attempts = []

    def try_write(path):
        attempts.append(path)
        if path == str(worker_temp):
            raise PermissionError

    monkeypatch.setattr(document_service.confinement, "_try_write", try_write)
    with pytest.raises(document_service._WorkerNotReady) as failure:
        document_service._verify_temp_writes_denied(worker_temp, str(service_temp))
    assert failure.value.status == document_service._StartupStatus.TEMP_WRITE_NOT_DENIED
    assert attempts == [str(worker_temp), str(service_temp)]


@pytest.mark.parametrize("service_temp", ["", "/", "relative", "/no/such/atlas/candidate/temp"])
def test_invalid_service_temp_cannot_qualify(tmp_path, service_temp):
    with pytest.raises(document_service._WorkerNotReady) as failure:
        document_service._verify_temp_writes_denied(tmp_path, service_temp)
    assert failure.value.status == document_service._StartupStatus.TEMP_UNAVAILABLE


def test_empty_stream_reports_readiness_only_after_qualification(monkeypatch):
    monkeypatch.setattr(document_service, "_qualify_mac_worker", lambda: None)
    out = io.BytesIO()
    assert run_service_stdio(io.BytesIO(), out, announce_ready=True) == document_service._StartupStatus.READY_WITHOUT_INPUT
    assert out.getvalue() == document_service._SERVICE_READY


def test_qualified_byte_frame_returns_the_real_document_and_identity(monkeypatch):
    monkeypatch.setattr(document_service, "_qualify_mac_worker", lambda: None)
    data = docx(["The synthetic total is 46 euros."])
    request_id = "a" * 32
    header = f"{request_id} .docx {len(data)}\n".encode()
    out = io.BytesIO()
    assert run_service_stdio(io.BytesIO(header + data), out) == 0
    reply = decode_service_frame(out.getvalue())
    assert reply.request_id == request_id
    assert reply.original_sha256 == hashlib.sha256(data).hexdigest()
    assert json.loads(reply.payload)["text"] == "The synthetic total is 46 euros."


def test_framed_service_round_trips_one_document_on_the_existing_decoder(monkeypatch):
    monkeypatch.setattr(document_service, "_qualify_mac_worker", lambda: None)

    class LocalPipe:
        @staticmethod
        def exchange(frame, *, timeout, max_reply_bytes, yield_to):
            assert timeout == EXTRACT_SECONDS and max_reply_bytes == _MAX_REPLY + 98
            assert yield_to is None
            out = io.BytesIO()
            assert run_service_stdio(io.BytesIO(frame), out) == 0
            return out.getvalue()

    data = docx(["The synthetic total is 47 euros."])
    result = extract_via_service(FramedDocumentService(LocalPipe()), ".docx", data)
    assert result.text == "The synthetic total is 47 euros."


def test_process_bridge_does_not_send_document_bytes_until_ready():
    program = """
import select
import sys
if select.select([sys.stdin.buffer], [], [], 0.1)[0]:
    raise SystemExit(2)
sys.stdout.buffer.write(b"atlas-document-service-ready-v1\\n")
sys.stdout.buffer.flush()
sys.stdout.buffer.write(sys.stdin.buffer.read())
"""
    pipe = ReadinessGatedPipe((sys.executable, "-c", program))
    assert pipe.exchange(_DOCUMENT, timeout=1.5, max_reply_bytes=128, yield_to=None) == _DOCUMENT


def test_process_bridge_never_transfers_bytes_after_a_wrong_ready_marker(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("document bytes must not enter an unqualified process")

    monkeypatch.setattr("atlas_core.document_worker._transfer", forbidden)
    pipe = ReadinessGatedPipe((sys.executable, "-c", "print('not-ready', flush=True)"))
    with pytest.raises(ExtractionError, match=r"^unreadable$"):
        pipe.exchange(_DOCUMENT, timeout=1.5, max_reply_bytes=128, yield_to=None)


def test_process_bridge_enforces_the_requested_output_cap():
    script = "print('atlas-document-service-ready-v1',flush=True); print('x' * 1024,flush=True)"
    pipe = ReadinessGatedPipe((sys.executable, "-c", script))
    with pytest.raises(ExtractionError, match=r"^oversized$"):
        pipe.exchange(_DOCUMENT, timeout=1.5, max_reply_bytes=128, yield_to=None)


@pytest.mark.parametrize(("size", "body"), [(3, b"ab"), (3, b"abcd"), (MAX_DOCUMENT_BYTES + 1, b""), (0, b"")])
def test_stream_receiver_rejects_nonexact_inputs_without_parsing(monkeypatch, size, body):
    monkeypatch.setattr(document_service, "_qualify_mac_worker", lambda: None)

    def forbidden(*args):
        raise AssertionError("a malformed frame must not reach the document parser")

    monkeypatch.setattr(document_service, "_encoded_extraction", forbidden)
    out = io.BytesIO()
    assert run_service_stdio(io.BytesIO(f"{'a' * 32} .docx {size}\n".encode() + body), out) == 2
    assert not out.getvalue()
