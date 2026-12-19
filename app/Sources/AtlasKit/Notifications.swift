import Foundation

/// Which notifications the app may show (UI/UX specification 4.7 and 9): opt-in, material, deduplicated, and content-free by default so a lock screen or another device learns nothing private.
public struct NotificationPlan: Equatable {
    public let id: String
    public let title: String
    public let body: String
}

public enum NotificationPlanner {
    public static let maxPerRound = 3
    public static let genericBody = "Something needs your attention. Open Atlas to see what."

    /// Plans for items that need attention and have not been notified yet. Nothing at all unless the owner turned notifications on.
    public static func plans(for items: [ActivityItem], alreadyNotified: Set<String>, enabled: Bool) -> [NotificationPlan] {
        guard enabled else { return [] }
        var seen = alreadyNotified
        var out: [NotificationPlan] = []
        for item in ActivityFeed.needingAttention(items) where !seen.contains(item.dedupeKey) {
            seen.insert(item.dedupeKey)
            out.append(NotificationPlan(id: item.dedupeKey, title: "Atlas", body: genericBody))
            if out.count == maxPerRound { break }
        }
        return out
    }

    public static func banners(for items: [KeptNotification], categories: [NotificationCategorySwitch],
                               alreadyNotified: Set<String>, enabled: Bool, now: Date, since: Date,
                               calendar: Calendar = .current) -> [NotificationPlan] {
        guard enabled else { return [] }
        let hour = calendar.component(.hour, from: now)
        let quiet = hour >= 22 || hour < 7
        let enabledKinds = Set(categories.filter(\.on).map(\.id))
        let material: Set<String> = ["bill_due", "calendar_conflict", "unusual_transaction", "storage_pressure", "briefing_ready"]
        var seen = alreadyNotified
        var output: [NotificationPlan] = []
        for notification in items where notification.unread && enabledKinds.contains(notification.kind) {
            guard notification.date >= since, (0...86_400).contains(now.timeIntervalSince(notification.date)),
                  notification.urgent || (!quiet && material.contains(notification.kind)),
                  seen.insert(notification.id).inserted else { continue }
            output.append(.init(id: notification.id, title: "Atlas", body: genericBody))
            if output.count == maxPerRound { break }
        }
        return output
    }

}

/// One notification the Core keeps (UC-L25): it survives a restart, is never delivered twice, and stays read or dismissed. The Core sends codes only; the words come from here.
public struct KeptNotification: Equatable, Identifiable {
    public let id: String
    public let kind: String
    public let recordID: String
    public let urgent: Bool
    public let unread: Bool
    public let date: Date

    /// Plain words for a kind; a kind this app does not know is not shown.
    public static func title(_ kind: String) -> String? {
        switch kind {
        case "bill_due": return "A bill is due soon"
        case "calendar_conflict": return "Two events overlap"
        case "possible_duplicate": return "Possibly recorded twice"
        case "unusual_transaction": return "An unusual expense"
        case "briefing_ready": return "Your briefing is ready"
        case "source_changed": return "Something changed in a source you watch"
        case "storage_pressure": return "Atlas is running low on storage"
        default: return nil
        }
    }

    public var title: String { Self.title(kind) ?? "" }

    /// Open an existing area; an alert can never authorize or execute an action.
    public var reviewDestination: Destination? {
        switch kind {
        case "bill_due", "unusual_transaction": return .lifeArea("Finance")
        case "calendar_conflict": return .lifeArea("Calendar")
        case "source_changed": return .library
        case "storage_pressure": return .settings
        default: return nil
        }
    }

    public var stateLine: String { (urgent ? "Urgent. " : "") + (unread ? "Not read yet" : "Read") }

    /// For the Activity feed: a kept notification appears once, under its own key; only an unread one needs attention.
    public var activityItem: ActivityItem {
        ActivityItem(id: "notification-" + id, kind: kind == "possible_duplicate" ? .decision : .risk, title: title, detail: stateLine, date: date, needsAttention: unread, dedupeKey: "notification-" + id)
    }
}

/// One category the owner can turn on or off in Settings.
public struct NotificationCategorySwitch: Equatable, Identifiable {
    public let id: String
    public let on: Bool

    public var label: String {
        switch id {
        case "bill_due": return "Bills that are due soon"
        case "calendar_conflict": return "Events that overlap"
        case "possible_duplicate": return "Things that may be recorded twice"
        case "unusual_transaction": return "Unusual expenses"
        case "briefing_ready": return "Your scheduled briefing"
        case "source_changed": return "Changes in the sources you watch"
        case "storage_pressure": return "Low disk space"
        default: return ""
        }
    }
}

public enum KeptNotifications {
    /// The Core's notification list in the app's terms. Unknown kinds and categories are left out, never shown as raw codes; a malformed answer gives nil.
    public static func from(_ response: [String: Any]) -> (items: [KeptNotification], categories: [NotificationCategorySwitch])? {
        guard let rows = response["notifications"] as? [[String: Any]], let switches = response["categories"] as? [[String: Any]] else { return nil }
        let parser = ISO8601DateFormatter()
        let items = rows.compactMap { row -> KeptNotification? in
            guard let id = row["id"] as? String, let kind = row["kind"] as? String, KeptNotification.title(kind) != nil, let rid = row["record_id"] as? String,
                  let state = row["state"] as? String, let at = row["at"] as? String, let date = parser.date(from: at) else { return nil }
            return KeptNotification(id: id, kind: kind, recordID: rid, urgent: (row["priority"] as? String) == "urgent", unread: state == "unread", date: date)
        }
        let categories = switches.compactMap { row -> NotificationCategorySwitch? in
            guard let id = row["category"] as? String, let on = row["on"] as? Bool else { return nil }
            let found = NotificationCategorySwitch(id: id, on: on)
            return found.label.isEmpty ? nil : found
        }
        return (items, categories)
    }
}
