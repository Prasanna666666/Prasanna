import AtlasMacClient
import Foundation
import UserNotifications

/// Local notifications for the Settings > Notifications switches. A new item the Core reports (a Today insight
/// or a pending approval) is posted once, and only while its switch is on. Item ids are kept in UserDefaults so an
/// item never notifies twice. Items seen while a switch is off are still remembered, so turning it on later does
/// not flood the owner with items that were already there.
enum LocalNotifier {
    static let seenKey = "atlas.notify.seenItems"
    static let askedKey = "atlas.notify.permissionAsked"
    private static let keepLimit = 500

    /// One item: a stable id, one short title and one line.
    struct Item: Sendable {
        let id: String
        let title: String
        let line: String
    }

    /// The insight areas that belong to a switch: money is bills due, travel is trips, wellbeing is health.
    static func notice(forInsightKind kind: String?) -> AtlasPreferences.Notice? {
        switch kind {
        case "money": return .bills
        case "travel": return .trips
        case "wellbeing": return .health
        default: return nil
        }
    }

    /// Today's insight cards, grouped by the switch each one belongs to.
    static func announceToday(_ insights: [PageInsight]) async {
        var grouped: [AtlasPreferences.Notice: [Item]] = [:]
        for insight in insights {
            guard let notice = notice(forInsightKind: insight.kind), let title = insight.title, !title.isEmpty else { continue }
            let line = insight.value ?? insight.detail ?? ""
            let id = "\(insight.kind ?? "")|\(title)|\(line)"
            grouped[notice, default: []].append(Item(id: id, title: title, line: short(line)))
        }
        for notice in AtlasPreferences.Notice.allCases {
            await announce(notice, grouped[notice] ?? [])
        }
    }

    /// Pending approvals waiting for the owner.
    static func announceApprovals(_ entries: [PendingApprovalList.Entry]) async {
        await announce(.approvals, entries.map { Item(id: $0.approvalId, title: "Approval waiting", line: short($0.action)) })
    }

    /// Posts the items not seen before, when the switch is on. Requests permission once, the first time.
    static func announce(_ notice: AtlasPreferences.Notice, _ items: [Item]) async {
        guard !items.isEmpty else { return }
        let defaults = UserDefaults.standard
        var seen = defaults.stringArray(forKey: seenKey) ?? []
        var known = Set(seen)
        var fresh: [Item] = []
        for item in items {
            let key = "\(notice.key)|\(item.id)"
            guard !known.contains(key) else { continue }
            known.insert(key)
            seen.append(key)
            fresh.append(item)
        }
        guard !fresh.isEmpty else { return }
        defaults.set(Array(seen.suffix(keepLimit)), forKey: seenKey)
        guard AtlasPreferences.notifies(notice) else { return }

        let center = UNUserNotificationCenter.current()
        if !defaults.bool(forKey: askedKey) {
            defaults.set(true, forKey: askedKey)
            _ = try? await center.requestAuthorization(options: [.alert, .sound])
        }
        let status = await center.notificationSettings().authorizationStatus
        guard status == .authorized || status == .provisional else { return }
        for item in fresh {
            let content = UNMutableNotificationContent()
            content.title = item.title
            content.body = item.line
            content.sound = .default
            try? await center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        }
    }

    /// One line only: the Core's text, cut to a short length.
    private static func short(_ text: String) -> String {
        String(text.prefix(140))
    }
}
