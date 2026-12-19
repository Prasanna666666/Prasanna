import CoreFoundation
import Foundation

/// "What can Atlas do?" (UC-032): the Core's capability registry in plain words. The Core computes every state from what is really wired; this file only turns
/// its codes into words, and never says something works when the Core says it is off, not set up or not built.
public struct CapabilityView: Equatable, Identifiable {
    public enum Group: Int, Equatable, CaseIterable {
        case works, off, notBuilt

        public var heading: String {
            switch self {
            case .works: return "Works now"
            case .off: return "Off or not set up"
            case .notBuilt: return "Not built yet"
            }
        }
    }

    public let id: String
    public let kind: String
    public let code: String
    public let state: String
    public let asksFirst: Bool

    static func words(_ code: String) -> String {
        let text = code.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: "-", with: " ")
        return text.prefix(1).uppercased() + text.dropFirst()
    }

    public var title: String {
        switch kind {
        case "source", "records": return code == "mail_attachment" ? "Mail attachments" : SourceNames.title(code)
        case "connector": return Self.words(code)
        case "research": return "Searching the public web"
        case "browser": return "Reading a web page you allow"
        case "model": return "Local model " + code
        case "action":
            let parts = code.split(separator: ".", maxSplits: 1).map(String.init)
            return parts.count == 2 ? SourceNames.title(parts[0]) + ": " + Self.words(parts[1]).lowercased() : Self.words(code)
        case "future":
            switch code {
            case "health_ingestion": return "Automatic HealthKit import"
            case "phone_push": return "Notifications on your phone"
            default: return Self.words(code)
            }
        default: return Self.words(code)
        }
    }

    public var stateLine: String {
        switch state {
        case "on": return "On"
        case "available": return asksFirst ? "Available. Atlas asks you first, every time." : "Available"
        case "connected": return "Connected"
        case "off": return kind == "research" ? "Off. It stays off unless you turn it on." : "Off. You can turn it on in Settings."
        case "not_connected": return "Not connected"
        case "needs_attention": return "Needs attention"
        case "not_set_up": return "Not set up on this Mac"
        case "not_installed": return "Not installed"
        default: return "Not built yet"
        }
    }

    public var group: Group {
        switch state {
        case "on", "available", "connected": return .works
        case "not_built": return .notBuilt
        default: return .off
        }
    }
}

public enum Capabilities {
    static let kinds: Set<String> = ["source", "records", "connector", "research", "browser", "model", "action", "feature", "future"]

    public static func workspaceRecordCodes(_ state: LoadState<[CapabilityView]>) -> Set<String> {
        guard case .loaded(let capabilities) = state else { return [] }
        return Set(capabilities.compactMap { row in
            row.kind == "records" && row.state == "available" ? row.code : nil
        })
    }

    public static func isCapabilityQuestion(_ question: String) -> Bool {
        let prompt = question.lowercased().trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "?")))
        return ["what can atlas do", "what can you do", "show capabilities"].contains(prompt)
    }
    static let states: Set<String> = ["on", "off", "available", "connected", "not_connected", "needs_attention", "not_set_up", "not_installed", "not_built"]

    /// The registry in the app's terms. An entry with a kind or state this app does not know is left out rather than guessed as working.
    public static func from(_ response: [String: Any]) -> LoadState<[CapabilityView]> {
        guard let rows = response["capabilities"] as? [[String: Any]] else { return .unavailable(.unknownState) }
        let views = rows.compactMap { row -> CapabilityView? in
            guard let kind = row["kind"] as? String, kinds.contains(kind), let code = row["id"] as? String,
                  let state = row["state"] as? String, states.contains(state) else { return nil }
            return CapabilityView(id: kind + ":" + code, kind: kind, code: code, state: state, asksFirst: row["asks_first"] as? Bool ?? false)
        }
        guard Set(views.map(\.id)).count == views.count else { return .unavailable(.unknownState) }
        return views.isEmpty ? .empty : .loaded(views)
    }

    /// Workflow checks must not default an omitted approval field or silently skip unknown action states.
    public static func workflowActions(from response: [String: Any]) -> [CapabilityView]? {
        guard let rows = response["capabilities"] as? [[String: Any]] else { return nil }
        let actions = rows.filter { ($0["kind"] as? String) == "action" }
        guard actions.count <= 256 else { return nil }
        var seen = Set<String>(), result: [CapabilityView] = []
        for action in actions {
            guard let code = action["id"] as? String, !code.isEmpty, code.utf8.count <= 120,
                  seen.insert(code).inserted, let state = action["state"] as? String,
                  ["available", "not_connected", "needs_attention", "not_set_up", "not_built"].contains(state),
                  let approval = action["asks_first"] as? NSNumber, CFGetTypeID(approval) == CFBooleanGetTypeID() else { return nil }
            result.append(CapabilityView(id: "action:" + code, kind: "action", code: code, state: state, asksFirst: approval.boolValue))
        }
        return result
    }

    /// The groups to show, in order, each with its entries; empty groups are hidden.
    public static func grouped(_ views: [CapabilityView]) -> [(group: CapabilityView.Group, items: [CapabilityView])] {
        CapabilityView.Group.allCases.compactMap { g in
            let items = views.filter { $0.group == g }
            return items.isEmpty ? nil : (group: g, items: items)
        }
    }
}

/// A signed registry confirms installation, not that a particular answer will succeed.
public enum LocalModelSetupState: Equatable {
    case checking, unknown, noneInstalled, otherModelOnly, installed

    public static func from(_ registry: LoadState<[CapabilityView]>) -> Self {
        switch registry {
        case .idle, .loading: return .checking
        case .loaded(let rows):
            let anyInstalled = rows.contains { $0.kind == "model" && $0.state == "available" }
            let everyday = rows.first { $0.kind == "feature" && $0.code == "everyday_local_model" }
            switch everyday?.state {
            case "available" where anyInstalled: return .installed
            case "not_installed": return anyInstalled ? .otherModelOnly : .noneInstalled
            default: return anyInstalled ? .unknown : .noneInstalled
            }
        default: return .unknown
        }
    }
}
