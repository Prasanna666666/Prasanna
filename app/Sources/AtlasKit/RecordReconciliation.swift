import Foundation

/// Findings about an authorized local snapshot, not instructions to merge or delete originals.
public enum RecordReconciliation {
    public struct Group: Identifiable, Equatable {
        public let id: String
        public let title: String
        public let differingFields: [String]
        public let records: [OwnRecord]
    }

    public static func inspect(_ rows: [OwnRecord], domain: OwnDomain) -> [Group] {
        var grouped: [String: [OwnRecord]] = [:]
        for item in rows {
            if let identity = reference(item, domain) { grouped[identity, default: []].append(item) }
        }
        return grouped.keys.sorted().compactMap { identity in
            guard let candidates = grouped[identity], candidates.count > 1 else { return nil }
            let keys = Set(candidates.flatMap { Array($0.fields.keys) }).subtracting(["serial_ref", "booking", "email"])
            let changed = keys.filter { key in Set(candidates.map { $0.fields[key] ?? "" }).count > 1 }.sorted()
            let differing = (Set(candidates.map(\.title)).count > 1 ? ["title"] : [])
                + (Set(candidates.map(\.date)).count > 1 ? ["date"] : []) + changed
            let label: String
            switch domain {
            case .inventory: label = "Shared serial reference"
            case .travel: label = "Shared booking reference"
            case .contacts: label = "Shared email address"
            default: return nil
            }
            return Group(id: candidates.map(\.id).sorted().joined(separator: ":"), title: label,
                         differingFields: differing, records: candidates.sorted { $0.id < $1.id })
        }
    }

    public static func fieldLabel(_ key: String, domain: OwnDomain) -> String {
        switch key {
        case "title": return "Title"
        case "date": return "Saved date"
        case "warranty_until": return "Warranty end"
        case "return_by": return "Return deadline"
        case "repair_due": return "Repair follow-up"
        case "starts": return "Start"
        case "ends": return "End"
        case "starts_zone", "ends_zone": return "Time zone"
        case "text", "note", "repair_note": return "Notes"
        default: return key.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private static func reference(_ row: OwnRecord, _ domain: OwnDomain) -> String? {
        let field: String
        switch domain {
        case .inventory: field = "serial_ref"
        case .travel: field = "booking"
        case .contacts: field = "email"
        default: return nil
        }
        guard let raw = row.fields[field]?.trimmingCharacters(in: .whitespacesAndNewlines),
              (4...180).contains(raw.count), !raw.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { return nil }
        if domain == .contacts {
            let components = raw.split(separator: "@", omittingEmptySubsequences: false)
            guard components.count == 2, components.allSatisfy({ !$0.isEmpty }), !raw.contains(where: \.isWhitespace) else { return nil }
            // Domain case is insignificant; the local part stays exact.
            return String(components[0]) + "@" + components[1].lowercased()
        }
        // Never guess a serial/booking reference by deleting punctuation or folding case.
        return raw
    }
}
