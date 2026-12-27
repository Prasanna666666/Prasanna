import AtlasMacClient
import SwiftUI

/// Atlas visual tokens. Views take colour, type and spacing from here; no literal values elsewhere.
enum AtlasStyle {
    static let ink = Color(red: 0.063, green: 0.071, blue: 0.094)
    static let inkText = Color(red: 0.930, green: 0.920, blue: 0.900)
    static let inkMuted = Color(red: 0.930, green: 0.920, blue: 0.900).opacity(0.55)
    static let canvas = Color(red: 0.975, green: 0.958, blue: 0.930)
    static let tone = Color(red: 0.940, green: 0.918, blue: 0.880)
    static let text = Color(red: 0.094, green: 0.090, blue: 0.106)
    static let muted = Color(red: 0.420, green: 0.400, blue: 0.380)
    static let accent = Color(red: 0.150, green: 0.400, blue: 1.000)
    static let rule = Color(red: 0.094, green: 0.090, blue: 0.106).opacity(0.10)

    static let columnWidth: CGFloat = 720
    static let spacing: CGFloat = 36

    static func display(_ size: CGFloat = 28) -> Font { .system(size: size, weight: .semibold) }
    static let lead = Font.system(size: 16)
    static let body = Font.system(size: 14)
    static let caption = Font.system(size: 12)
}

/// The one title of a screen. No context line.
struct ScreenHeader: View {
    let title: String
    var body: some View {
        Text(title).font(AtlasStyle.display()).foregroundStyle(AtlasStyle.text)
            .accessibilityAddTraits(.isHeader)
    }
}

/// A Core ISO-8601 timestamp as a short local date, or the raw text when it does not parse.
func shortDate(_ value: String) -> String {
    guard let date = timestamp(value) else { return value }
    return date.formatted(.dateTime.day().month(.abbreviated).year())
}

/// A hairline divider. The only separator used between rows.
struct HairlineRule: View {
    var body: some View { Rectangle().fill(AtlasStyle.rule).frame(height: 1) }
}

/// A single calm line, used for empty, unavailable and how-to-begin states.
struct QuietLine: View {
    let text: String
    var body: some View {
        Text(text).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.muted)
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }
}

/// Page frame: warm canvas, one reading column, generous margins.
struct CanvasPage<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        ScrollView {
            content
                .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                .padding(.horizontal, 56)
                .padding(.vertical, 56)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(AtlasStyle.canvas)
    }
}

extension TaskPhase {
    /// Plain-language lifecycle label for a task, as the owner sees it.
    var lifecycleLabel: String {
        switch self {
        case .requested: return "Received"
        case .policyChecked: return "Checking access"
        case .queued: return "Waiting"
        case .running: return "Working"
        case .retrieved: return "Searching sources"
        case .drafted: return "Preparing an answer"
        case .verified: return "Checking the answer"
        case .waitingForOwner: return "Waiting for you"
        case .completed: return "Completed"
        case .partiallyCompleted: return "Completed with limitations"
        case .failed: return "Failed"
        case .cancelled: return "Cancelled"
        case .expired: return "Expired"
        }
    }
}

/// Briefing sections whose data the Core actually returned (not refused or unavailable).
@MainActor
func availableBriefingSections(_ model: WorkspaceModel, areas: [String]? = nil) -> [Briefing.Section] {
    let sections = model.briefing?.latest?.sections ?? []
    return sections.filter { section in
        section.state != "not_permitted" && section.state != "unavailable" &&
            (areas == nil || areas?.contains(section.area) == true)
    }
}

/// Human label for a source type or briefing area: "unusual_expenses" becomes "Unusual expenses".
func display(_ value: String) -> String {
    value.replacingOccurrences(of: "_", with: " ").capitalized
}
