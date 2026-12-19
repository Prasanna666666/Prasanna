/// The owner's choice to open Atlas when they sign in. macOS owns registration and approval.
public enum LoginItemStatus: Equatable {
    case off, enabled, needsApproval, unavailable

    public var enabledOrRequested: Bool { self == .enabled || self == .needsApproval }

    public var description: String {
        switch self {
        case .off: return "Atlas opens when you start it."
        case .enabled: return "Atlas opens after you sign in to this Mac."
        case .needsApproval: return "Allow Atlas in Login Items to finish turning this on."
        case .unavailable: return "macOS cannot register this copy of Atlas as a login item."
        }
    }
}

@MainActor
public protocol LoginItemService {
    var status: LoginItemStatus { get }
    func register() throws
    func unregister() throws
}

public struct LoginItemResult {
    public let status: LoginItemStatus
    public let failure: String?

    @MainActor
    public static func setEnabled(_ enabled: Bool, service: any LoginItemService) -> LoginItemResult {
        let before = service.status
        guard before != .unavailable, before.enabledOrRequested != enabled else {
            return LoginItemResult(status: before, failure: nil)
        }
        do {
            if enabled { try service.register() } else { try service.unregister() }
            let after = service.status
            let failure = after.enabledOrRequested == enabled ? nil : "macOS did not confirm the Login Items change."
            return LoginItemResult(status: after, failure: failure)
        } catch {
            return LoginItemResult(status: service.status, failure: "Atlas could not change Login Items. Check System Settings and try again.")
        }
    }
}

/// Closing a window and explicitly quitting are separate choices for an opted-in host.
public enum BackgroundHostPolicy {
    public static let preferenceKey = "atlasKeepCoreOnWindowClose"

    public static func shouldQuitAfterClosingLastWindow(keepHosting: Bool) -> Bool {
        !keepHosting
    }
}
