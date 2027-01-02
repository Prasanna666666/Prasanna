import Foundation

/// Shared owner-preference schema and defaults for every native client.
/// Values remain in each device's existing UserDefaults; keys are intentionally stable.
public enum AtlasPreferences {
    public enum Appearance: String, CaseIterable, Sendable { case system, light, dark }
    public enum TextSize: String, CaseIterable, Sendable { case standard, large }
    public enum StartScreen: String, CaseIterable, Sendable { case home, today }
    public enum Density: String, CaseIterable, Sendable { case comfortable, compact }
    public enum Notice: CaseIterable, Sendable {
        case approvals, bills, trips, health
        public var key: String {
            switch self {
            case .approvals: return AtlasPreferences.notifyApprovalsKey
            case .bills: return AtlasPreferences.notifyBillsKey
            case .trips: return AtlasPreferences.notifyTripsKey
            case .health: return AtlasPreferences.notifyHealthKey
            }
        }
    }

    public static let appearanceKey = "atlas.settings.appearance"
    public static let textSizeKey = "atlas.settings.textSize"
    public static let startScreenKey = "atlas.settings.startScreen"
    public static let weatherLineKey = "atlas.settings.weatherLine"
    public static let insightSourcesOffKey = "atlas.settings.insightSourcesOff"
    public static let showInsightsKey = "atlas.settings.showInsights"
    public static let densityKey = "atlas.settings.density"
    public static let reduceMotionKey = "atlas.settings.reduceMotion"
    public static let notifyApprovalsKey = "atlas.settings.notify.approvals"
    public static let notifyBillsKey = "atlas.settings.notify.bills"
    public static let notifyTripsKey = "atlas.settings.notify.trips"
    public static let notifyHealthKey = "atlas.settings.notify.health"
    public static let notifyAllKey = "atlas.settings.notify.all"

    public static var appearance: Appearance { Appearance(rawValue: UserDefaults.standard.string(forKey: appearanceKey) ?? "") ?? .system }
    public static var textSize: TextSize { TextSize(rawValue: UserDefaults.standard.string(forKey: textSizeKey) ?? "") ?? .standard }
    public static var startScreen: StartScreen { StartScreen(rawValue: UserDefaults.standard.string(forKey: startScreenKey) ?? "") ?? .home }
    public static var weatherLine: Bool { UserDefaults.standard.object(forKey: weatherLineKey) as? Bool ?? true }
    public static var density: Density { Density(rawValue: UserDefaults.standard.string(forKey: densityKey) ?? "") ?? .comfortable }
    public static var reduceMotion: Bool { UserDefaults.standard.bool(forKey: reduceMotionKey) }
    public static var notifyAll: Bool { UserDefaults.standard.object(forKey: notifyAllKey) as? Bool ?? true }
    public static func notifies(_ notice: Notice) -> Bool {
        notifyAll && (UserDefaults.standard.object(forKey: notice.key) as? Bool ?? true)
    }
    public static var insightSourcesOff: Set<String> { Set(UserDefaults.standard.stringArray(forKey: insightSourcesOffKey) ?? []) }
    public static func setInsightSource(_ source: String, used: Bool) {
        var off = insightSourcesOff
        if used { off.remove(source) } else { off.insert(source) }
        UserDefaults.standard.set(off.sorted(), forKey: insightSourcesOffKey)
    }
}
