import AppKit
import AtlasMacClient
import SwiftUI

/// A colour that follows the system appearance (spec 2.3, NA-12): one light and one dark value per token.
private func adaptive(light: (CGFloat, CGFloat, CGFloat, CGFloat), dark: (CGFloat, CGFloat, CGFloat, CGFloat)) -> Color {
    Color(nsColor: NSColor(name: nil, dynamicProvider: { appearance in
        let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let c = isDark ? dark : light
        return NSColor(red: c.0, green: c.1, blue: c.2, alpha: c.3)
    }))
}

/// Atlas visual tokens. Views take colour, type and spacing from here; no literal values elsewhere.
enum AtlasStyle {
    /// The sidebar is the website's green rail (#0f2b27 light, #0c1211 dark), with rail-ink #e9f2ee and rail-muted #a5bdb6.
    static let ink = adaptive(light: (0.059, 0.169, 0.153, 1), dark: (0.047, 0.071, 0.067, 1))
    static let inkText = Color(red: 0.914, green: 0.949, blue: 0.933)
    static let inkMuted = Color(red: 0.647, green: 0.741, blue: 0.714)
    /// Selected sidebar items use the dark-mode accent (#8ad5c2): it stays legible on the always-dark rail.
    static let railAccent = Color(red: 0.541, green: 0.835, blue: 0.761)
    /// Website palette (core/tools/atlas_style.py): light #f4f6f3 / dark #121716 canvas, surface-2 #eceee9 / #252e2b tone.
    static let canvas = adaptive(light: (0.957, 0.965, 0.953, 1), dark: (0.071, 0.090, 0.086, 1))
    static let tone = adaptive(light: (0.925, 0.933, 0.914, 1), dark: (0.145, 0.180, 0.169, 1))
    static let text = adaptive(light: (0.090, 0.137, 0.135, 1), dark: (0.953, 0.957, 0.937, 1))
    static let muted = adaptive(light: (0.322, 0.376, 0.365, 1), dark: (0.667, 0.714, 0.698, 1))
    /// Brand green: #14675c light, #8ad5c2 dark. Used for accent, the one Ask button and selected states.
    static let accent = adaptive(light: (0.078, 0.404, 0.361, 1), dark: (0.541, 0.835, 0.761, 1))
    /// Hairline line colour: #dbe0db light, #323c39 dark.
    static let rule = adaptive(light: (0.859, 0.878, 0.859, 1), dark: (0.196, 0.235, 0.224, 1))

    static let columnWidth: CGFloat = 720
    static let spacing: CGFloat = 36

    /// Text size from Settings (AtlasPreferences.textSize). Every shared font below is scaled by it.
    static var textScale: CGFloat { AtlasPreferences.textSize == .large ? 1.2 : 1 }
    static func display(_ size: CGFloat = 28) -> Font { .system(size: size * textScale, weight: .semibold) }
    static var lead: Font { .system(size: 16 * textScale) }
    static var body: Font { .system(size: 14 * textScale) }
    static var caption: Font { .system(size: 12 * textScale) }
}

/// Owner settings kept on this Mac in UserDefaults (Settings screen). The tokens and the root view read them.
enum AtlasPreferences {
    enum Appearance: String, CaseIterable, Sendable { case system, light, dark }
    enum TextSize: String, CaseIterable, Sendable { case standard, large }
    enum StartScreen: String, CaseIterable, Sendable { case home, today, chat }

    static let appearanceKey = "atlas.settings.appearance"
    static let textSizeKey = "atlas.settings.textSize"
    static let startScreenKey = "atlas.settings.startScreen"
    static let weatherLineKey = "atlas.settings.weatherLine"
    static let unusedSourcesKey = "atlas.settings.unusedSources"

    static var appearance: Appearance {
        Appearance(rawValue: UserDefaults.standard.string(forKey: appearanceKey) ?? "") ?? .system
    }
    static var textSize: TextSize {
        TextSize(rawValue: UserDefaults.standard.string(forKey: textSizeKey) ?? "") ?? .standard
    }
    static var startScreen: StartScreen {
        StartScreen(rawValue: UserDefaults.standard.string(forKey: startScreenKey) ?? "") ?? .home
    }
    /// The weather line on Home is on by default.
    static var weatherLine: Bool { UserDefaults.standard.object(forKey: weatherLineKey) as? Bool ?? true }
    /// Sources the owner has switched off for Ask. Every other allowed source is used.
    static var unusedSources: Set<String> { Set(UserDefaults.standard.stringArray(forKey: unusedSourcesKey) ?? []) }

    static func setSource(_ source: String, used: Bool) {
        var unused = unusedSources
        if used { unused.remove(source) } else { unused.insert(source) }
        UserDefaults.standard.set(unused.sorted(), forKey: unusedSourcesKey)
    }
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

/// The one next step for a page with nothing to show: a single plain accent button, no explanation.
struct NextStepButton: View {
    let title: String
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Text(title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
        }
        .buttonStyle(.plain)
    }
}

/// Vertical bars drawn with native shapes. Heights are scaled from values the Core returned; nothing is estimated here.
struct BarChart: View {
    struct Bar: Identifiable {
        let label: String; let value: Double; let text: String
        var id: String { label }
    }
    let bars: [Bar]
    /// Called with the tapped bar. Nil leaves the bars inert.
    var onSelect: ((Bar) -> Void)? = nil

    var body: some View {
        let largest = bars.map { abs($0.value) }.max() ?? 0
        HStack(alignment: .bottom, spacing: 12) {
            ForEach(bars) { bar in
                Button { onSelect?(bar) } label: {
                    VStack(spacing: 6) {
                        Text(bar.text).font(AtlasStyle.caption).monospacedDigit().foregroundStyle(AtlasStyle.muted)
                        RoundedRectangle(cornerRadius: 4)
                            .fill(bar.value < 0 ? AtlasStyle.muted : AtlasStyle.accent)
                            .frame(height: largest > 0 ? CGFloat(max(4, 110 * abs(bar.value) / largest)) : 4)
                        Text(bar.label).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, alignment: .bottom)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(onSelect == nil)
            }
        }
        .frame(height: 170, alignment: .bottom)
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }
}

/// One value on a drill-in detail: a label and the Core's text for it.
struct DrillRow {
    let label: String
    let value: String
}

/// What a tapped bar, tile or row opens in place: a title and the Core's values for it.
struct DrillDetail: Identifiable {
    let id: String
    let title: String
    let rows: [DrillRow]

    /// Builds the rows from optional Core values; a missing or blank value adds no row.
    static func makeRows(_ pairs: [(label: String, value: String?)]) -> [DrillRow] {
        var out: [DrillRow] = []
        for pair in pairs {
            if let value = pair.value, !value.trimmingCharacters(in: .whitespaces).isEmpty {
                out.append(DrillRow(label: pair.label, value: value))
            }
        }
        return out
    }
}

/// The drill-in shown in place of a page's visual: a back control, the title and the Core's values.
struct DrillView: View {
    let detail: DrillDetail
    let onBack: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 28) {
            Button(action: onBack) {
                Label("Back", systemImage: "chevron.left")
                    .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
            }
            .buttonStyle(.plain)
            Text(detail.title).font(AtlasStyle.display(20)).foregroundStyle(AtlasStyle.text)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(detail.rows.enumerated()), id: \.offset) { _, row in
                    DataRow(label: row.label, value: row.value)
                }
                HairlineRule()
            }
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }
}

/// A label, a trailing value and a hairline above it: the one row used for Core lists on these pages.
struct DataRow: View {
    let label: String
    let value: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(value).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, 10)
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
