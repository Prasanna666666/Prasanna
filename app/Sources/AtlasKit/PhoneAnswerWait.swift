import Foundation

public enum PhoneAnswerWait {
    public enum Failure: Error { case timedOut }

    public struct Status: Equatable, Sendable {
        public let phase: TaskPhase
        public let reason: String?

        public init(state: String, reason: String?) {
            phase = TaskPhase.from(coreState: state)
            self.reason = reason
        }
    }

    /// Bounds local polling independently of the Core's task deadline. The caller owns cancellation.
    public static func untilTerminal(
        timeout: Duration = .seconds(135),
        interval: Duration = .milliseconds(400),
        state: () async throws -> String
    ) async throws {
        _ = try await terminalStatus(timeout: timeout, interval: interval) {
            Status(state: try await state(), reason: nil)
        }
    }

    public static func terminalStatus(
        timeout: Duration = .seconds(135),
        interval: Duration = .milliseconds(400),
        reconnectPolls: Int = 0,
        status: () async throws -> Status
    ) async throws -> Status {
        let clock = ContinuousClock()
        let deadline = clock.now.advanced(by: timeout)
        var missed = 0
        while clock.now < deadline {
            try Task.checkCancellation()
            let observed: Status
            do {
                observed = try await status()
                missed = 0
            } catch AtlasError.local(let message) {
                try Task.checkCancellation()
                guard missed < reconnectPolls else { throw AtlasError.local(message) }
                missed += 1
                try await clock.sleep(until: min(deadline, clock.now.advanced(by: interval)), tolerance: nil)
                continue
            }
            try Task.checkCancellation()
            guard clock.now < deadline else { break }
            if observed.phase.isTerminal || observed.phase == .unknown { return observed }
            try await clock.sleep(until: min(deadline, clock.now.advanced(by: interval)), tolerance: nil)
        }
        try Task.checkCancellation()
        throw Failure.timedOut
    }
}
