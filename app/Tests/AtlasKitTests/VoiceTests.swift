import XCTest
@testable import AtlasKit

final class FakeVoice: VoiceInput {
    var availability: VoiceAvailability = .available
    var access: VoiceAccess = .granted
    var deferPermission = false
    var permissionReply: ((VoiceAccess) -> Void)?
    var partialHandler: ((String) -> Void)?
    var finishedHandler: ((Result<VoiceTranscript, VoiceFailure>) -> Void)?
    var started = 0, stopped = 0

    func requestAccess(_ done: @escaping (VoiceAccess) -> Void) {
        if deferPermission { permissionReply = done } else { done(access) }
    }
    func start(partial: @escaping (String) -> Void, finished: @escaping (Result<VoiceTranscript, VoiceFailure>) -> Void) { started += 1; partialHandler = partial; finishedHandler = finished }
    func stop() { stopped += 1 }
}

final class VoiceTests: XCTestCase {
    private func session(_ voice: FakeVoice, draft: String = "") -> (VoiceSession, () -> String) {
        var text = draft
        return (VoiceSession(input: voice, draft: { text }, setDraft: { text = $0 }), { text })
    }

    func testSpokenWordsAreAddedAfterWhatWasTypedAndShownAsTheyArrive() {
        let voice = FakeVoice()
        let (s, draft) = session(voice, draft: "What is the rent")
        s.toggle()
        XCTAssertEqual(s.state, .listening(""))
        voice.partialHandler?("in October")
        XCTAssertEqual(draft(), "What is the rent in October")
        XCTAssertEqual(s.state, .listening("in October"))
        voice.finishedHandler?(.success(VoiceTranscript("in October please")))
        XCTAssertEqual(draft(), "What is the rent in October please")
        XCTAssertEqual(s.state, .idle)
    }

    func testAFailureOrSilencePutsTheTypedTextBackExactly() {
        let voice = FakeVoice()
        let (s, draft) = session(voice, draft: "typed text")
        s.toggle()
        voice.partialHandler?("half heard")
        voice.finishedHandler?(.failure(.noSpeech))
        XCTAssertEqual(draft(), "typed text")
        XCTAssertEqual(s.state, .failed(VoiceMessages.noSpeech))
        s.toggle()
        voice.finishedHandler?(.failure(.interrupted))
        XCTAssertEqual(s.state, .failed(VoiceMessages.interrupted))
        XCTAssertEqual(draft(), "typed text")
    }

    func testDeniedPermissionAndMissingOnDeviceSpeechExplainThemselvesAndNeverStartListening() {
        let denied = FakeVoice()
        denied.access = .denied
        let (a, _) = session(denied)
        a.toggle()
        XCTAssertEqual(a.state, .failed(VoiceMessages.denied))
        XCTAssertEqual(denied.started, 0)
        let offDevice = FakeVoice()
        offDevice.availability = .unavailable(VoiceMessages.unavailableOnDevice)
        let (b, _) = session(offDevice)
        b.toggle()
        XCTAssertEqual(b.state, .failed(VoiceMessages.unavailableOnDevice))
        XCTAssertEqual(offDevice.started, 0)  // speech is never sent anywhere to make it work
        XCTAssertFalse(b.availability.isAvailable)
    }

    func testTheStateIsReportedAsItChangesSoTheButtonFollowsAlong() {
        let voice = FakeVoice()
        let (s, _) = session(voice)
        var seen: [VoiceState] = []
        s.onChange = { seen.append($0) }
        s.toggle()
        voice.finishedHandler?(.success(VoiceTranscript("hello")))
        XCTAssertEqual(seen, [.asking, .listening(""), .idle])
    }

    func testCancelPreventsLatePermissionFromStartingMicrophone() {
        let voice = FakeVoice()
        voice.deferPermission = true
        let (s, draft) = session(voice, draft: "typed")
        s.toggle()
        XCTAssertEqual(s.state, .asking)
        s.cancel()
        voice.permissionReply?(.granted)
        XCTAssertEqual(voice.started, 0)
        XCTAssertEqual(s.state, .idle)
        XCTAssertEqual(draft(), "typed")
    }

    func testLateSpeechDoesNotOverwriteDraftOrInterruptNextSession() {
        let voice = FakeVoice()
        let (s, draft) = session(voice, draft: "typed")
        s.toggle()
        voice.partialHandler?("old draft")
        let late = voice.finishedHandler
        s.cancel()
        XCTAssertEqual(draft(), "typed")
        s.toggle()
        late?(.success(VoiceTranscript("stale")))
        XCTAssertEqual(s.state, .listening(""))
        voice.finishedHandler?(.success(VoiceTranscript("new")))
        XCTAssertEqual(draft(), "typed new")
    }

    func testTogglingWhileListeningStopsAndMergeNeverReplacesOrDoublesSpaces() {
        let voice = FakeVoice()
        let (s, _) = session(voice)
        s.toggle()
        s.toggle()
        XCTAssertEqual(voice.stopped, 1)
        XCTAssertEqual(VoiceDictation.merge(draft: "  one ", spoken: " two "), "one two")
        XCTAssertEqual(VoiceDictation.merge(draft: "", spoken: "two"), "two")
        XCTAssertEqual(VoiceDictation.merge(draft: "one", spoken: "   "), "one")
    }
    func testMaterialUncertaintyRequiresExplicitCorrectionOrAcceptance() {
        let voice = FakeVoice()
        let (s, draft) = session(voice, draft: "Find the invoice")
        s.toggle()
        voice.partialHandler?("for 50 euro")
        voice.finishedHandler?(.success(VoiceTranscript("for 50 euro", needsReview: true)))
        XCTAssertEqual(s.state, .reviewing("for 50 euro"))
        XCTAssertEqual(draft(), "Find the invoice")
        s.acceptReview("   ")
        XCTAssertTrue(s.state.needsReview)
        s.acceptReview("for 15 euro")
        XCTAssertEqual(draft(), "Find the invoice for 15 euro")
        XCTAssertEqual(s.state, .idle)
        XCTAssertFalse(VoiceTranscript.needsReview([("please", 0), ("invoice", 0.9)]))
        XCTAssertTrue(VoiceTranscript.needsReview([("invoice", 0.9), ("50", 0.2)]))
    }

}
