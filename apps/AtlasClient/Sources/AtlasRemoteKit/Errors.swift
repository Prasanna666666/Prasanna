import Foundation

/// A failure as the screens may show it. `local` never reached a Core answer; `core` is the Core's own error code. Nothing from the wire is shown.
public enum AtlasError: Error, Equatable {
    case local(String)
    case core(code: String)

    /// The request may or may not have reached the Core: keep the same intent and send it again, never a new one.
    public var outcomeUnknown: Bool {
        if case .local = self { return true }
        return false
    }

    public var message: String {
        switch self {
        case .local(let code):
            return code == "reply_unverified"
                ? "Atlas could not verify the reply from your home Mac. Nothing is shown as done."
                : "Your home Atlas cannot be reached. Nothing is shown as done."
        case .core(let code):
            switch code {
            case "forbidden": return "This client is not allowed to do that."
            case "unauthenticated": return "The home Atlas did not accept this request. Check the clock on both devices."
            case "source_denied": return "That source is not enabled for this client."
            case "not_found": return "That is not available."
            case "conflict": return "It changed in the meantime. Open it again."
            default: return "Atlas could not do that."
            }
        }
    }
}

/// What the owner is told about the connection. Only `connected` may be followed by live results.
public enum LinkState: Equatable { case notEnrolled, reconnecting, connected, unavailable, revoked }
