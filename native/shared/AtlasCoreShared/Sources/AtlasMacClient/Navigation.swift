import Foundation

/// The canonical destination set shared by every Atlas native client.
/// Navigation presentation (Mac rail, iPad sidebar, iPhone tabs) stays in each platform adapter.
public enum AtlasDestination: String, CaseIterable, Identifiable, Hashable, Sendable {
    case home = "Home"
    case today = "Today"
    case photos = "Photos"
    case documents = "Documents"
    case mail = "Mail"
    case health = "Health"
    case travel = "Travel"
    case finance = "Finance"
    case energy = "Home & Energy"
    case investments = "Investments"
    case activity = "Activity"
    case settings = "Settings"

    public var id: String { rawValue }

    /// Consistent user-facing name across native clients.
    public var navigationTitle: String {
        switch self {
        case .home: return "Chat"
        case .energy: return "Home"
        case .finance: return "Money"
        case .settings: return "Me"
        default: return rawValue
        }
    }

    /// Shared SF Symbol name; each platform decides how to present it.
    public var symbol: String {
        switch self {
        case .home: return "house"
        case .today: return "sun.max"
        case .photos: return "photo.on.rectangle"
        case .documents: return "doc.text"
        case .mail: return "envelope"
        case .health: return "heart"
        case .travel: return "airplane"
        case .finance: return "chart.line.uptrend.xyaxis"
        case .energy: return "bolt"
        case .investments: return "chart.pie"
        case .activity: return "list.bullet"
        case .settings: return "gearshape"
        }
    }
}
