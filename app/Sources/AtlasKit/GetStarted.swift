import Foundation

/// A deliberate first-run choice over sources actually offered by this Core. Every switch starts off.
public struct GetStartedChoice: Equatable {
    public static let orderedTypes = ["documents", "mail", "calendar", "contacts", "notes", "photos", "finance", "health"]
    public var documents = false
    public var mail = false
    private var additional: Set<String> = []

    public init(documents: Bool = false, mail: Bool = false) { self.documents = documents; self.mail = mail }

    public var sources: [String] {
        Self.orderedTypes.filter { contains($0) }
    }
    public var canContinue: Bool { true }

    public func contains(_ source: String) -> Bool {
        source == "documents" ? documents : (source == "mail" ? mail : additional.contains(source))
    }

    public mutating func set(_ source: String, on: Bool) {
        guard Self.orderedTypes.contains(source) else { return }
        switch source {
        case "documents": documents = on
        case "mail": mail = on
        default:
            if on { additional.insert(source) } else { additional.remove(source) }
        }
    }

    public mutating func retainOffered(_ offered: Set<String>) {
        for source in sources where !offered.contains(source) { set(source, on: false) }
    }
}

public enum GetStartedFlow {
    public static func request(for choice: GetStartedChoice, alreadyEnabled: Set<String> = []) -> [String]? {
        let fresh = choice.sources.filter { !alreadyEnabled.contains($0) }
        return fresh.isEmpty ? nil : fresh
    }

    /// The consent choice is remembered, including when nothing is enabled.
    public static func needsGetStarted(completedOnce: Bool) -> Bool { !completedOnce }
}

public enum SourcePermission: String {
    case granted, missing, unknown

    public var statusText: String {
        switch self {
        case .granted: return "System access on"
        case .missing: return "System access off. Review Privacy & Security in System Settings if needed."
        case .unknown: return "Waiting for confirmed system access. Atlas can’t read this source yet."
        }
    }

    public static func states(in response: [String: Any]) -> [String: Self] {
        var seen = Set<String>()
        var states: [String: Self] = [:]
        for row in response["sources"] as? [[String: Any]] ?? [] {
            guard let source = row["source_type"] as? String else { continue }
            let state = Self(rawValue: row["os_access"] as? String ?? "") ?? .unknown
            states[source] = seen.insert(source).inserted ? state : .unknown
        }
        return states
    }

    public static func usable(_ grants: [[String: Any]], within permissions: [String: Self]) -> [[String: Any]] {
        grants.filter {
            guard let type = $0["source_type"] as? String else { return false }
            return $0["revoked"] as? Bool == false && permissions[type] == .granted
        }
    }
}
