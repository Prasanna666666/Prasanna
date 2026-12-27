import AtlasMacClient
import Foundation
import SwiftUI
import UIKit
import UserNotifications

/// The Mac app's approved tokens (native/macos/Sources/AtlasMacUI/DesignSystem.swift AtlasStyle), adaptive light and dark.
/// NA-50, NA-77: the same colours, sizes and spacing as the Mac screens. Views take them from here.
enum AtlasStyle {
    /// Website palette (core/tools/atlas_style.py): canvas #f4f6f3 / #121716, surface-2 #eceee9 / #252e2b.
    static let canvas = adaptive(light: (0.957, 0.965, 0.953), dark: (0.071, 0.090, 0.086))
    static let tone = adaptive(light: (0.925, 0.933, 0.914), dark: (0.145, 0.180, 0.169))
    static let text = adaptive(light: (0.090, 0.137, 0.135), dark: (0.953, 0.957, 0.937))
    static let muted = adaptive(light: (0.322, 0.376, 0.365), dark: (0.667, 0.714, 0.698))
    /// Brand green: #14675c light, #8ad5c2 dark. Used for accent, the one Ask button and selected states.
    static let accent = adaptive(light: (0.078, 0.404, 0.361), dark: (0.541, 0.835, 0.761))
    /// Hairline line colour: #dbe0db light, #323c39 dark.
    static let rule = adaptive(light: (0.859, 0.878, 0.859), dark: (0.196, 0.235, 0.224))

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

    private static func adaptive(light: (CGFloat, CGFloat, CGFloat), dark: (CGFloat, CGFloat, CGFloat)) -> Color {
        Color(uiColor: UIColor { trait in
            let c = trait.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: c.0, green: c.1, blue: c.2, alpha: 1)
        })
    }
}

/// Owner settings kept on this phone in UserDefaults (Settings screen). The tokens and the root view read them.
/// Keys match the Mac's AtlasPreferences; each device keeps its own choices.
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

    /// Same keys as the Mac (AtlasMacUI/DesignSystem.swift). Each device keeps its own choices.
    static let defaultModelKey = "atlas.settings.defaultModel"
    static let showModelKey = "atlas.settings.showModel"
    static let routeQuickKey = "atlas.settings.route.quick"
    static let routeResearchKey = "atlas.settings.route.research"
    static let routeLongKey = "atlas.settings.route.long"
    static let insightSourcesOffKey = "atlas.settings.insightSourcesOff"
    static let insightRefreshKey = "atlas.settings.insightRefresh"
    static let showInsightsKey = "atlas.settings.showInsights"
    static let densityKey = "atlas.settings.density"
    static let reduceMotionKey = "atlas.settings.reduceMotion"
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
    /// Today's insights reload when there is nothing shown yet, or when the chosen interval has passed since the last good load.
    static func insightsDue(loaded: Bool) -> Bool {
        guard loaded else { return true }
        guard let interval = insightRefresh.interval,
              let last = UserDefaults.standard.object(forKey: insightsRefreshedAtKey) as? Date else { return false }
        return Date().timeIntervalSince(last) >= interval
    }
    static func stampInsightsRefresh() { UserDefaults.standard.set(Date(), forKey: insightsRefreshedAtKey) }

    static var insightSourcesOff: Set<String> { Set(UserDefaults.standard.stringArray(forKey: insightSourcesOffKey) ?? []) }
    static func setInsightSource(_ source: String, used: Bool) {
        var off = insightSourcesOff
        if used { off.remove(source) } else { off.insert(source) }
        UserDefaults.standard.set(off.sorted(), forKey: insightSourcesOffKey)
    }
}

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

/// The one title of a screen (NA-11, NA-50). No navigation large title is used.
struct ScreenHeader: View {
    let title: String
    var body: some View {
        Text(title).font(AtlasStyle.display()).foregroundStyle(AtlasStyle.text)
            .accessibilityAddTraits(.isHeader)
    }
}

/// A hairline divider: the only separator between rows (NA-51, no boxes).
struct HairlineRule: View {
    var body: some View { Rectangle().fill(AtlasStyle.rule).frame(height: 1) }
}

/// A single calm line for empty, unavailable and how-to-begin states (NA-43).
struct QuietLine: View {
    let text: String
    var body: some View {
        Text(text).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.muted)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Page frame: the warm canvas and one reading column, as the Mac CanvasPage.
struct CanvasPage<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        ScrollView {
            content
                .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                .padding(.horizontal, 20)
                .padding(.vertical, 24)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(AtlasStyle.canvas.ignoresSafeArea())
    }
}

/// A titled group of hairline rows, with a caption above it and no box around it (NA-51).
struct MobileGroup<Content: View>: View {
    let title: String
    let content: Content
    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // NA-11: body-weight group label, not a heading style.
            Text(title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                .padding(.bottom, 8)
            content
            HairlineRule()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// One plain line of text between hairlines.
struct PlainRow: View {
    let text: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            Text(text).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 14)
        }
    }
}

/// A label and its value on one hairline row.
struct ValueRow: View {
    let label: String
    let value: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer(minLength: 8)
                Text(value).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                    .multilineTextAlignment(.trailing)
            }
            .padding(.vertical, 14)
        }
    }
}

@main
@MainActor
struct AtlasIOSApp: App {
    // NA-62: the pairing kept in the Keychain, if this phone is paired. No pairing means the
    // pairing screen is shown instead; no sample data or fake owner connection is ever built.
    @StateObject private var state = MobileState(session: PairedMac.restore())

    var body: some Scene {
        WindowGroup { AtlasMobileRoot(state: state) }
    }
}

@MainActor
struct AtlasMobileRoot: View {
    @ObservedObject var state: MobileState
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.scenePhase) private var scenePhase
    /// Settings: the opening screen (Home or Today; Chat is Home) and the phone's tab selection.
    @State private var destination: MobileDestination? = AtlasMobileRoot.startDestination
    @State private var tab: MobileTab = .screen(AtlasMobileRoot.startDestination)
    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard

    static var startDestination: MobileDestination { AtlasPreferences.startScreen == .today ? .today : .home }

    var body: some View {
        Group {
            if state.session == nil {
                PairingScreen(state: state)
            } else if sizeClass == .regular {
                NavigationSplitView {
                    List(MobileDestination.allCases, selection: $destination) { item in
                        Label(item.tabTitle, systemImage: item.symbol).tag(item)
                    }
                    .navigationTitle("Atlas")
                } detail: {
                    NavigationStack { mobileScreen(destination ?? .home, state: state) }
                }
                .id(textSize)
            } else {
                // NA-10, NA-60: a bottom tab bar with the main destinations; "More" holds the rest.
                TabView(selection: $tab) {
                    ForEach(MobileDestination.phoneTabs) { item in
                        NavigationStack { mobileScreen(item, state: state) }
                            .tabItem { Label(item.tabTitle, systemImage: item.symbol) }
                            .tag(MobileTab.screen(item))
                    }
                    NavigationStack { MobileMoreList(state: state) }
                        .tabItem { Label("More", systemImage: "ellipsis.circle") }
                        .tag(MobileTab.more)
                }
                .id(textSize)
            }
        }
        .preferredColorScheme(appearance == .system ? nil : (appearance == .dark ? .dark : .light))
        .tint(AtlasStyle.accent)
        .privacySensitive()
        .overlay {
            if scenePhase != .active {
                ZStack {
                    Color(uiColor: .systemBackground).ignoresSafeArea()
                    Label("Atlas", systemImage: "lock.shield")
                        .font(.title2.weight(.semibold))
                }
            }
        }
        .task {
            if state.linkState == .unavailable { await state.refreshConnection() }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await state.resumeForeground() } }
            else { state.pauseForeground() }
        }
        // A page's next step: open its destination in the tab bar, or under More when it is not a tab.
        .onChange(of: state.requestedDestination) { _, target in
            guard let target else { return }
            destination = target
            tab = MobileDestination.phoneTabs.contains(target) ? .screen(target) : .more
            state.requestedDestination = nil
        }
    }
}

/// The phone's tab selection: one of the tab-bar destinations, or the More tab.
enum MobileTab: Hashable {
    case screen(MobileDestination)
    case more
}

/// NA-60: the phone's "More" tab, listing the destinations that are not in the tab bar.
@MainActor
struct MobileMoreList: View {
    @ObservedObject var state: MobileState
    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: 0) {
                ScreenHeader(title: "More")
                    .padding(.bottom, 20)
                ForEach(MobileDestination.phoneMore) { item in
                    NavigationLink {
                        mobileScreen(item, state: state)
                    } label: {
                        VStack(alignment: .leading, spacing: 0) {
                            HairlineRule()
                            HStack(spacing: 12) {
                                Label(item.rawValue, systemImage: item.symbol)
                                    .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                Spacer()
                                Image(systemName: "chevron.right")
                                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                            .padding(.vertical, 14)
                            .contentShape(Rectangle())
                        }
                    }
                    .buttonStyle(.plain)
                }
                HairlineRule()
            }
        }
    }
}

@MainActor
struct LinkStatusView: View {
    @ObservedObject var state: MobileState
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(state.linkState.text, systemImage: state.isAuthorized ? "checkmark.shield" : "lock.shield")
                .font(.footnote.weight(.medium))
            // NA-04: a failure is one plain line and one Try again control.
            if case .failed = state.linkState, state.hasConnectionInput {
                Button("Try again") { Task { await state.refreshConnection() } }
                    .font(.caption.weight(.semibold))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}
