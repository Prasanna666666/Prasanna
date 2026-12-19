"""Source-level guardrails for an inactive candidate; no Swift or macOS execution."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SWIFT = ROOT / "app/Sources/AtlasApp/DocumentReaderConnection.swift"
SERVICE = ROOT / "app/NativeCandidates/AtlasDocumentReaderService/main.swift"


def test_native_reader_requires_exact_peer_pin_before_binding_any_pipes():
    source = SWIFT.read_text()
    assert "NSXPCConnection(serviceName: serviceName)" in source
    assert source.index("connection.setCodeSigningRequirement(requirement)") < source.index("self.connection.resume()")
    assert source.index("self.connection.resume()") < source.index("peer.bindPrivateReader(")
    assert "cdhash.utf8.count == 40" in source and "cdhash.utf8.allSatisfy" in source
    assert "deadline: .now() + 5" in source


def test_native_control_channel_exchanges_handles_not_document_payloads():
    source = SWIFT.read_text()
    protocol = source.split("protocol AtlasDocumentReaderProtocol {", 1)[1].split("}", 1)[0]
    assert protocol.strip() == "func bindPrivateReader(_ input: FileHandle, output: FileHandle, withReply reply: @escaping (Bool) -> Void)"
    assert "requests.fileHandleForReading, output: self.results.fileHandleForWriting" in source
    assert "A successful XPC bind is not worker readiness" in source
    assert "connection.invalidate()" in source and "try? requests.fileHandleForWriting.close()" in source


def test_candidate_service_checks_the_client_before_accepting_messages():
    source = SERVICE.read_text()
    assert 'bundle.object(forInfoDictionaryKey: "AtlasDocumentReaderQualified") as? Bool == true' in source
    assert 'identifier "invalid.atlas.app" and certificate leaf[subject.OU]' in source
    assert source.index("connection.setCodeSigningRequirement(configuration.parentRequirement)") < source.index("connection.resume()")
    client_protocol = SWIFT.read_text().split("protocol AtlasDocumentReaderProtocol {", 1)[1].split("}", 1)[0]
    service_protocol = source.split("protocol AtlasDocumentReaderProtocol {", 1)[1].split("}", 1)[0]
    assert service_protocol.strip() == client_protocol.strip()


def test_candidate_service_requires_distinct_pipe_handles_and_pinned_worker():
    source = SERVICE.read_text()
    assert "mode_t(S_IFIFO)" in source
    assert "pipeInfo(input, access: O_RDONLY)" in source and "pipeInfo(output, access: O_WRONLY)" in source
    assert "inbound.st_dev != outbound.st_dev || inbound.st_ino != outbound.st_ino" in source
    assert "guard !self.used else" in source
    assert "SecStaticCodeCheckValidity" in source and source.index("self.configuration.workerMatchesPin()") < source.index("try process.run()")
    assert 'appendingPathComponent("Contents/Helpers/AtlasReaderWorker")' in source
    assert "The worker, not this bind acknowledgement, emits the ready marker" in source
    assert "AtlasDocumentReaderService" not in (ROOT / "app/Package.swift").read_text()
