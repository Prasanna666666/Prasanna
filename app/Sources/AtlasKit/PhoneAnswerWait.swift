import Foundation

public enum PhoneAnswerWait {
    public enum Failure: Error { case timedOut }

    /// Bounds local polling independently of the Core's task deadline. The caller owns cancellation.
    public static func untilTerminal(
        timeout: Duration = .seconds(135),
        interval: Duration = .milliseconds(400),
        state: () async throws -> String
    ) async throws {
        let clock = ContinuousClock()
        let deadline = clock.now.advanced(by: timeout)
        while clock.now < deadline {
            try Task.checkCancellation()
            let phase = TaskPhase.from(coreState: try await state())
            try Task.checkCancellation()
            guard clock.now < deadline else { break }
            if phase.isTerminal || phase == .unknown { return }
            try await clock.sleep(until: min(deadline, clock.now.advanced(by: interval)), tolerance: nil)
        }
        try Task.checkCancellation()
        throw Failure.timedOut
    }
}
