import Foundation

/// One chronological surface for tasks, updates, risks, decisions and actions (UI/UX specification 4.7). Only real events appear; nothing is invented to fill the space.
public struct ActivityItem: Identifiable, Equatable, Sendable {
    public enum Kind: Equatable, Sendable { case task, update, risk, decision, action }

    public let id: String
    public let kind: Kind
    public let title: String
    public let detail: String
    public let date: Date
    public let needsAttention: Bool
    public let destination: Destination?
    /// Items with the same key are one event (a notification and the task it came from must not appear twice).
    public let dedupeKey: String

    public init(id: String, kind: Kind, title: String, detail: String, date: Date, needsAttention: Bool = false, dedupeKey: String? = nil, destination: Destination? = nil) {
        self.id = id; self.kind = kind; self.title = title; self.detail = detail; self.date = date; self.needsAttention = needsAttention; self.dedupeKey = dedupeKey ?? id; self.destination = destination
    }

    /// The symbol that goes with the label (status never relies on colour alone).
    public var symbol: String {
        switch kind {
        case .task: return "text.bubble"
        case .update: return "arrow.triangle.2.circlepath"
        case .risk: return "exclamationmark.triangle"
        case .decision: return "questionmark.circle"
        case .action: return "bolt.circle"
        }
    }
}

public enum ActivityFeed {
    /// Newest first, one item per event (the most recent of any duplicates is kept).
    public static func merged(_ items: [ActivityItem]) -> [ActivityItem] {
        var best: [String: ActivityItem] = [:]
        for item in items {
            if let existing = best[item.dedupeKey], existing.date >= item.date { continue }
            best[item.dedupeKey] = item
        }
        return best.values.sorted { $0.date == $1.date ? $0.id < $1.id : $0.date > $1.date }
    }

    /// "Needs your attention": only material items, hidden when there are none.
    public static func needingAttention(_ items: [ActivityItem]) -> [ActivityItem] { merged(items).filter { $0.needsAttention } }

    /// The home surface's "Continue where you left off": a small number of recent tasks.
    public static func recentTasks(_ items: [ActivityItem], limit: Int = 3) -> [ActivityItem] { Array(merged(items).filter { $0.kind == .task }.prefix(limit)) }
}

/// The greeting on Home: used only when the local time is known.
public enum Greeting {
    public static func text(hour: Int?) -> String {
        guard let hour, (0...23).contains(hour) else { return "Your Atlas" }
        switch hour {
        case 5..<12: return "Good morning"
        case 12..<18: return "Good afternoon"
        default: return "Good evening"
        }
    }
}

extension ActivityItem {
    /// An item for "Needs your attention" from the Core's attention list. A kind this app does not know is not shown (never as raw text).
    public static func fromAttention(_ raw: [String: Any], now: Date) -> ActivityItem? {
        guard let key = raw["key"] as? String, let detail = raw["title"] as? String else { return nil }
        switch raw["kind"] as? String {
        case "calendar_conflict":
            return ActivityItem(id: "attention-" + key, kind: .risk, title: "Two events overlap", detail: detail, date: now, needsAttention: true, dedupeKey: key, destination: .lifeArea(OwnDomain.calendar.title))
        case "possible_duplicate":  // reported by the Core, never merged: the owner decides whether to archive one (UC-L23)
            let area = (raw["area"] as? String).flatMap(OwnDomain.init(rawValue:))
            let destination = [OwnDomain.calendar, .contacts].first(where: { $0 == area }).map { Destination.lifeArea($0.title) }
            return ActivityItem(id: "attention-" + key, kind: .decision, title: "Possibly recorded twice", detail: detail,
                                date: now, needsAttention: true, dedupeKey: key, destination: destination)
        case "storage_pressure":  // content-free from the Core (its level only): the words are the app's own, and the details are in Settings (UC-044, UC-L24)
            let critical = raw["record_id"] as? String == "critical"
            return ActivityItem(
                id: "attention-" + key, kind: .risk, title: critical ? "This Mac is nearly out of space" : "This Mac is running low on space",
                detail: "Atlas has paused work that can wait. Nothing was deleted. Settings shows what Atlas keeps.", date: now, needsAttention: true, dedupeKey: key, destination: .settings)
        default:
            return nil
        }
    }
}


public struct PaperworkDeadlineCounts: Equatable, Sendable {
    public let overdue: Int
    public let today: Int
    public let nextSevenDays: Int

    public init?(_ raw: Any?) {
        guard let fields = raw as? [String: Int], Set(fields.keys) == Set(["overdue", "today", "next_seven_days"]),
              let overdue = fields["overdue"], overdue >= 0, let today = fields["today"], today >= 0,
              let next = fields["next_seven_days"], next >= 0 else { return nil }
        self.overdue = overdue
        self.today = today
        self.nextSevenDays = next
    }

    public var headline: String? {
        let segments: [String?] = [
            overdue > 0 ? "\(overdue) overdue" : nil,
            today > 0 ? "\(today) due today" : nil,
            nextSevenDays > 0 ? "\(nextSevenDays) due in the next 7 days" : nil,
        ]
        let text = segments.compactMap { $0 }.joined(separator: ", ")
        return text.isEmpty ? nil : "Paperwork: " + text
    }
}

public struct HomeAttentionSnapshot: Sendable {
    public let items: [ActivityItem]
    public let paperwork: PaperworkDeadlineCounts?
    public let more: Bool
}

public struct HomeSignal: Equatable {
    public enum Kind: Equatable { case storage, overdue, pendingApproval, dueToday }
    public let kind: Kind
    public let message: String
    public let action: String
    public let destination: Destination

    public static func choose(attention: [ActivityItem], paperwork: PaperworkDeadlineCounts?, pendingApprovals: Int?) -> Self? {
        if let critical = attention.first(where: { $0.dedupeKey.hasPrefix("storage_pressure:critical:") }) {
            return Self(kind: .storage, message: critical.title, action: "Review storage", destination: .settings)
        }
        let admin = Destination.lifeArea(OwnDomain.admin.title)
        if let paperwork, paperwork.overdue > 0, let headline = paperwork.headline {
            return Self(kind: .overdue, message: headline, action: "Review paperwork", destination: admin)
        }
        if let pendingApprovals, pendingApprovals > 0 {
            return Self(kind: .pendingApproval, message: "There are decisions ready for your review.",
                        action: "Review pending decisions", destination: .activity)
        }
        if let paperwork, paperwork.today > 0, let headline = paperwork.headline {
            return Self(kind: .dueToday, message: headline, action: "Review paperwork", destination: admin)
        }
        return nil
    }
}
