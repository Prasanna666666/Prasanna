import Foundation

/// Serializes phone storage changes without blocking the UI during Core requests.
@MainActor
public final class PhoneSession {
    public struct State {
        public let link: PhoneEngine.Link
        public let pending: Int
        public let changesToReview: [QueuedChangeReview]
        public let cleanupConfirmed: Bool

        fileprivate init(_ engine: PhoneEngine) {
            link = engine.link
            pending = engine.pendingChanges
            changesToReview = engine.changesToReview
            cleanupConfirmed = engine.cleanupConfirmed
        }
    }

    public let initialState: State
    public private(set) var isUnpairing = false
    private let engine: PhoneEngine
    private let worker = DispatchQueue(label: "app.atlas.phone.session")
    private var pairing = Pairing()

    private final class Pairing {
        private let lock = NSLock()
        private var valid = true

        var isValid: Bool { lock.withLock { valid } }
        func invalidate() { lock.withLock { valid = false } }
    }

    public init(engine: PhoneEngine) {
        self.engine = engine
        initialState = State(engine)
    }

    public func perform<Value>(_ operation: @escaping (PhoneEngine) -> Value) async -> (Value, State)? {
        guard !isUnpairing else { return nil }
        let currentPairing = pairing
        guard let (value, state) = await enqueue(operation, within: currentPairing), pairing === currentPairing else { return nil }
        if state.link == .revoked {
            currentPairing.invalidate()
            pairing = Pairing()
        }
        return (value, state)
    }

    /// Once the serial worker has erased the data, there can be no older operation left to write it back.
    public func unpair() async -> State? {
        guard !isUnpairing else { return nil }
        pairing.invalidate()
        pairing = Pairing()
        isUnpairing = true
        let result = await enqueue({ $0.unpair() })
        isUnpairing = false
        return result?.1
    }

    private func enqueue<Value>(_ operation: @escaping (PhoneEngine) -> Value, within pairing: Pairing? = nil) async -> (Value, State)? {
        let engine = self.engine
        return await withCheckedContinuation { continuation in
            worker.async {
                guard pairing?.isValid != false else {
                    continuation.resume(returning: nil)
                    return
                }
                let value = operation(engine)
                continuation.resume(returning: (value, State(engine)))
            }
        }
    }
}
