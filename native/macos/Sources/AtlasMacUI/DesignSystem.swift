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
    /// Row padding from Settings (AtlasPreferences.density): compact rows are tighter.
    static var rowPadding: CGFloat { AtlasPreferences.density == .compact ? 8 : 14 }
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

    /// Assistant: the model shown and the per-kind routing choice ("auto" or an installed model id). Kept on this Mac.
    static let defaultModelKey = "atlas.settings.defaultModel"
    static let showModelKey = "atlas.settings.showModel"
    static let routeQuickKey = "atlas.settings.route.quick"
    static let routeResearchKey = "atlas.settings.route.research"
    static let routeLongKey = "atlas.settings.route.long"
    /// Insights: sources left out of Today's insights, how often they refresh, and whether they show on Today.
    static let insightSourcesOffKey = "atlas.settings.insightSourcesOff"
    static let insightRefreshKey = "atlas.settings.insightRefresh"
    static let showInsightsKey = "atlas.settings.showInsights"
    /// Appearance: density and reduce motion.
    static let densityKey = "atlas.settings.density"
    static let reduceMotionKey = "atlas.settings.reduceMotion"
    /// Notifications: one switch each.
    static let notifyApprovalsKey = "atlas.settings.notify.approvals"
    static let notifyBillsKey = "atlas.settings.notify.bills"
    static let notifyTripsKey = "atlas.settings.notify.trips"
    static let notifyHealthKey = "atlas.settings.notify.health"
    /// Master switch: when off, no local notification is posted and the four switches above are disabled (their saved values stay).
    static let notifyAllKey = "atlas.settings.notify.all"

    enum Refresh: String, CaseIterable, Sendable {
        case manual, hourly, daily
        /// How long Today's insights are kept before they reload. Manual never reloads on its own.
        var interval: TimeInterval? {
            switch self {
            case .manual: return nil
            case .hourly: return 3600
            case .daily: return 86400
            }
        }
    }
    enum Density: String, CaseIterable, Sendable { case comfortable, compact }
    /// Routing for the next question: Auto, or the model kept for that kind of question (route keys above).
    enum Routing: String, CaseIterable, Sendable { case auto, quick, research, long }
    /// The four local notifications Settings can switch off.
    enum Notice: CaseIterable, Sendable {
        case approvals, bills, trips, health
        var key: String {
            switch self {
            case .approvals: return AtlasPreferences.notifyApprovalsKey
            case .bills: return AtlasPreferences.notifyBillsKey
            case .trips: return AtlasPreferences.notifyTripsKey
            case .health: return AtlasPreferences.notifyHealthKey
            }
        }
    }

    static let routingKey = "atlas.settings.routing"
    static let insightsRefreshedAtKey = "atlas.settings.insightsRefreshedAt"
    static var density: Density { Density(rawValue: UserDefaults.standard.string(forKey: densityKey) ?? "") ?? .comfortable }
    static var reduceMotion: Bool { UserDefaults.standard.bool(forKey: reduceMotionKey) }
    static var insightRefresh: Refresh { Refresh(rawValue: UserDefaults.standard.string(forKey: insightRefreshKey) ?? "") ?? .daily }
    static var routing: Routing { Routing(rawValue: UserDefaults.standard.string(forKey: routingKey) ?? "") ?? .auto }
    /// The model id the Core should use for the chosen routing: "auto", or the model kept for that kind of question.
    static func routedModel(for routing: Routing) -> String {
        let key: String
        switch routing {
        case .auto: return "auto"
        case .quick: key = routeQuickKey
        case .research: key = routeResearchKey
        case .long: key = routeLongKey
        }
        let kept = UserDefaults.standard.string(forKey: key) ?? "auto"
        return kept.isEmpty ? "auto" : kept
    }
    /// A local notification is shown only while its Settings switch is on. Switches default to on.
    /// The master Notifications switch is on by default.
    static var notifyAll: Bool { UserDefaults.standard.object(forKey: notifyAllKey) as? Bool ?? true }
    /// A notice posts only when the master switch is on and its own switch is on.
    static func notifies(_ notice: Notice) -> Bool {
        notifyAll && (UserDefaults.standard.object(forKey: notice.key) as? Bool ?? true)
    }

    static var insightSourcesOff: Set<String> { Set(UserDefaults.standard.stringArray(forKey: insightSourcesOffKey) ?? []) }
    static func setInsightSource(_ source: String, used: Bool) {
        var off = insightSourcesOff
        if used { off.remove(source) } else { off.insert(source) }
        UserDefaults.standard.set(off.sorted(), forKey: insightSourcesOffKey)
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

/// Whole days from today to a Core date (ISO-8601, or yyyy-MM-dd). Nil when the Core's text does not parse.
func daysFromToday(_ value: String) -> Int? {
    var parsed = timestamp(value)
    if parsed == nil {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        parsed = f.date(from: String(value.prefix(10)))
    }
    guard let date = parsed else { return nil }
    let cal = Calendar.current
    return cal.dateComponents([.day], from: cal.startOfDay(for: Date()), to: cal.startOfDay(for: date)).day
}

/// A Core number as text (for example "1234.50"). Nil when the text is not a plain number.
func coreNumber(_ text: String?) -> Double? {
    guard let text else { return nil }
    return Double(text.trimmingCharacters(in: .whitespaces))
}

/// Hero ring: one Core figure in the centre, the ring fills to `fraction` with a short calm animation. Status colour: accent (good) or muted.
struct HeroRing: View {
    let fraction: Double
    let title: String
    let value: String
    var tint: Color = AtlasStyle.accent
    @State private var shown: Double = 0
    @Environment(\.accessibilityReduceMotion) private var systemReduceMotion
    /// No animation when the system or the Settings switch asks for reduced motion.
    private var still: Bool { systemReduceMotion || AtlasPreferences.reduceMotion }

    var body: some View {
        ZStack {
            Circle().stroke(AtlasStyle.tone, lineWidth: 16)
            Circle()
                .trim(from: 0, to: CGFloat(min(1, max(0, shown))))
                .stroke(tint, style: StrokeStyle(lineWidth: 16, lineCap: .round))
                .rotationEffect(.degrees(-90))
            VStack(spacing: 4) {
                Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                Text(value).font(AtlasStyle.display(24)).monospacedDigit().foregroundStyle(AtlasStyle.text)
            }
        }
        .frame(width: 176, height: 176)
        .onAppear { if still { shown = fraction } else { withAnimation(.easeOut(duration: 0.6)) { shown = fraction } } }
        .onChange(of: fraction) { _, new in
            if still { shown = new } else { withAnimation(.easeOut(duration: 0.4)) { shown = new } }
        }
        .accessibilityElement(children: .combine)
    }
}

/// Swipeable insight cards: one card per Core-derived insight, paged horizontally. Each card is one number and a short label.
struct InsightCarousel: View {
    struct Card: Identifiable {
        let id: String; let title: String; let value: String; let note: String
        var status: Color = AtlasStyle.muted
        var onTap: (() -> Void)? = nil
    }
    let cards: [Card]

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 16) {
                ForEach(cards) { card in
                    Button { card.onTap?() } label: {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 8) {
                                Circle().fill(card.status).frame(width: 8, height: 8)
                                Text(card.title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                            Text(card.value).font(AtlasStyle.display(24)).monospacedDigit().foregroundStyle(AtlasStyle.text)
                            Text(card.note).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(2)
                        }
                        .padding(16)
                        .frame(width: 210, alignment: .leading)
                        .contentShape(RoundedRectangle(cornerRadius: 14))
                    }
                    .buttonStyle(.plain)
                    .disabled(card.onTap == nil)
                }
            }
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }
}

/// A pulsing marker for an item due soon. Calm, short, and only while the item is due.
struct DueMarker: View {
    @State private var pulse = false
    @Environment(\.accessibilityReduceMotion) private var systemReduceMotion
    var body: some View {
        Circle().fill(AtlasStyle.accent).frame(width: 10, height: 10)
            .scaleEffect(pulse ? 1.35 : 1)
            .opacity(pulse ? 0.55 : 1)
            .onAppear {
                // Reduced motion: the marker stays still.
                guard !(systemReduceMotion || AtlasPreferences.reduceMotion) else { return }
                withAnimation(.easeInOut(duration: 1.2).repeatForever(autoreverses: true)) { pulse = true }
            }
    }
}

/// One horizontal bar split by Core values, with each part's figure beneath. A tapped part opens its values.
struct SplitBar: View {
    struct Part: Identifiable {
        let label: String; let value: Double; let text: String
        var id: String { label }
    }
    let parts: [Part]
    var onSelect: ((Part) -> Void)? = nil

    private func tint(_ index: Int) -> Color { index == 0 ? AtlasStyle.accent : AtlasStyle.muted.opacity(0.55) }

    var body: some View {
        let total = parts.reduce(0.0) { $0 + max(0, $1.value) }
        VStack(alignment: .leading, spacing: 18) {
            GeometryReader { geo in
                HStack(spacing: 3) {
                    ForEach(Array(parts.enumerated()), id: \.offset) { index, part in
                        Button { onSelect?(part) } label: {
                            Rectangle().fill(tint(index)).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .frame(width: total > 0 ? max(0, (geo.size.width - 3 * CGFloat(parts.count - 1)) * CGFloat(max(0, part.value) / total)) : 0)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }
            .frame(height: 28)
            HStack(alignment: .top, spacing: 40) {
                ForEach(Array(parts.enumerated()), id: \.offset) { index, part in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 8) {
                            Circle().fill(tint(index)).frame(width: 8, height: 8)
                            Text(part.label).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        }
                        Text(part.text).font(AtlasStyle.display(20)).monospacedDigit().foregroundStyle(AtlasStyle.text)
                    }
                }
            }
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }
}

/// A range track from the Core's lowest to highest value, with the latest reading as a marker. Draws nothing it lacks.
struct RangeTrack: View {
    let low: Double?
    let high: Double?
    let latest: Double?

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(AtlasStyle.tone).frame(height: 8)
                if let lo = low, let hi = high, hi > lo, let value = latest {
                    let fraction = min(1, max(0, (value - lo) / (hi - lo)))
                    Circle().fill(AtlasStyle.accent)
                        .frame(width: 18, height: 18)
                        .offset(x: CGFloat(fraction) * (geo.size.width - 18))
                }
            }
            .frame(height: 18)
        }
        .frame(height: 18)
    }
}
