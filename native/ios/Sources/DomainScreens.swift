import AtlasMacClient
import SwiftUI

/// Runs one call on the shared paired-device client. A refusal from the Core is shown as the Core's own message.
@MainActor
enum DomainCall {
    static func run<Value: Sendable>(_ state: MobileState, _ work: @Sendable (NativeCoreClient) async throws -> Value) async -> (Value?, String?) {
        guard let client = state.nativeClient else { return (nil, "Pair with your Mac first.") }
        do { return (try await work(client), nil) }
        catch { return (nil, (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request.") }
    }
}

/// The Core's own names in plain words.
enum DomainLoaders {
    /// "unusual_expenses" becomes "Unusual Expenses".
    static func words(_ value: String) -> String {
        value.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

/// One page of the owner's life, drawn as on the Mac (AtlasMacClient/PageDesign.swift) from the Core's page. It loads on open and stays on
/// screen while it is brought up to date.
@MainActor
struct MobileDomainView: View {
    @ObservedObject var state: MobileState
    let page: CorePage
    @State private var surface: PageSurface?
    @State private var notice: String?

    var body: some View {
        AtlasPageView(name: page, page: surface, notice: notice) { state.openNextStep(.settings, draft: nil) }
            .background(AtlasStyle.canvas.ignoresSafeArea())
            .refreshable { await reload() }
            .task { await reload() }
    }

    private func reload() async {
        let page = self.page
        let result = await DomainCall.run(state) { try await $0.page(page) }
        if let fresh = result.0 {
            withAnimation(.easeOut(duration: 0.25)) { surface = fresh }
            if page == .today { await LocalNotifier.announceToday(fresh.insights) }
        }
        notice = surface == nil ? result.1 : nil
    }
}

/// Settings on the phone, as a personal app: six rows (Assistant, Your data, Insights, Appearance, Notifications, More).
/// Each row opens one page of toggles and choices. Choices stay on this phone (AtlasPreferences). Source grants are made on the Mac.
@MainActor
struct MobileSettingsView: View {
    @ObservedObject var state: MobileState
    @State var confirmRemove = false
    @State private var page: MobileSettingsPage?
    @State private var modelChoice: ModelChoice?
    @State private var modelNotice: String?
    @State private var insightsOff: Set<String> = AtlasPreferences.insightSourcesOff
    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    @AppStorage(AtlasPreferences.startScreenKey) private var startScreen = AtlasPreferences.StartScreen.home
    @AppStorage(AtlasPreferences.weatherLineKey) private var weatherLine = true
    @AppStorage(AtlasPreferences.showModelKey) private var showModel = false
    @AppStorage(AtlasPreferences.routeQuickKey) private var routeQuick = "auto"
    @AppStorage(AtlasPreferences.routeResearchKey) private var routeResearch = "auto"
    @AppStorage(AtlasPreferences.routeLongKey) private var routeLong = "auto"
    @AppStorage(AtlasPreferences.routingKey) private var routing = AtlasPreferences.Routing.auto
    @AppStorage(AtlasPreferences.showInsightsKey) private var showInsights = true
    @AppStorage(AtlasPreferences.insightRefreshKey) private var insightRefresh = AtlasPreferences.Refresh.daily
    @AppStorage(AtlasPreferences.densityKey) private var density = AtlasPreferences.Density.comfortable
    @AppStorage(AtlasPreferences.reduceMotionKey) private var reduceMotion = false
    @AppStorage(AtlasPreferences.notifyAllKey) private var notifyAll = true
    @AppStorage(AtlasPreferences.notifyApprovalsKey) private var notifyApprovals = true
    @AppStorage(AtlasPreferences.notifyBillsKey) private var notifyBills = true
    @AppStorage(AtlasPreferences.notifyTripsKey) private var notifyTrips = true
    @AppStorage(AtlasPreferences.notifyHealthKey) private var notifyHealth = true
    @Environment(\.openURL) private var openURL
    // More > Sources: the list from GET /v1/sources (or every known source as not connected when the Core does not answer).
    @State private var sources: SourceList?
    @State private var openedSetup: Set<String> = []
    @State private var sourceNotice: String?

    enum MobileSettingsPage: String, CaseIterable, Identifiable {
        case assistant, data, insights, appearance, notifications, more
        var id: String { rawValue }
        var title: String {
            switch self {
            case .assistant: return "Assistant"
            case .data: return "Your data"
            case .insights: return "Insights"
            case .appearance: return "Appearance"
            case .notifications: return "Notifications"
            case .more: return "More"
            }
        }
    }

    var body: some View {
        Group {
            if let page {
                MobileSettingsSubpage(title: page.title, onBack: { self.page = nil }) {
                    detail(page)
                }
            } else {
                CanvasPage {
                    VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                        ScreenHeader(title: "Settings")
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(MobileSettingsPage.allCases) { item in
                                Button { page = item } label: {
                                    MobileSettingsRow(title: item.title, detail: summary(item))
                                }
                                .buttonStyle(.plain)
                            }
                            HairlineRule()
                        }
                    }
                }
            }
        }
        .confirmationDialog("Remove this phone's pairing?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove pairing", role: .destructive) { state.forgetPairing() }
        }
        .task {
            await loadModel()
            await loadSources()
            await state.loadInternetForAnswers()
        }
    }

    /// One plain line under each top-level row.
    private func summary(_ item: MobileSettingsPage) -> String {
        switch item {
        case .assistant: return modelChoice?.choice ?? "Auto"
        case .data: return "\(state.allowedSources.count) allowed"
        case .insights: return showInsights ? "Shown on Today" : "Hidden on Today"
        case .appearance: return appearance.rawValue.capitalized
        case .notifications: return "Approvals, bills, trips and health"
        case .more: return state.linkState.text
        }
    }

    @ViewBuilder
    private func detail(_ page: MobileSettingsPage) -> some View {
        switch page {
        case .assistant: assistantPage
        case .data: dataPage
        case .insights: insightsPage
        case .appearance: appearancePage
        case .notifications: notificationsPage
        case .more: morePage
        }
    }

    // MARK: Assistant

    private var assistantPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Model") {
                ValueRow(label: "Answering now", value: modelChoice.map { $0.choice == "auto" ? "Auto" : $0.choice } ?? (modelNotice ?? "Not reported"))
                if modelChoice != nil {
                    choiceRow("Default model", modelSelection, modelOptions)
                }
                toggleRow("Show the model in answers", $showModel)
            }
            MobileGroup("Internet") {
                if let internet = state.internetForAnswers {
                    toggleRow("Internet for answers", Binding(
                        get: { internet },
                        set: { on in Task { await state.setInternetForAnswers(on) } }
                    ))
                } else {
                    ValueRow(label: "Internet for answers", value: "Not reported")
                }
            }
            MobileGroup("Which model answers") {
                choiceRow("Routing", $routing, [(.auto, "Auto"), (.quick, "Quick"), (.research, "Research"), (.long, "Long")])
                choiceRow("Quick questions", $routeQuick, modelOptions)
                choiceRow("Research questions", $routeResearch, modelOptions)
                choiceRow("Long answers", $routeLong, modelOptions)
            }
            MobileGroup("Installed models") {
                if let eligible = modelChoice?.eligible, !eligible.isEmpty {
                    ForEach(eligible) { descriptor in
                        ValueRow(label: descriptor.modelId, value: descriptor.role)
                    }
                } else {
                    ValueRow(label: "Installed models", value: "None yet")
                }
            }
        }
    }

    private var modelOptions: [(String, String)] {
        [("auto", "Auto")] + (modelChoice?.eligible ?? []).map { ($0.modelId, $0.modelId) }
    }

    private var modelSelection: Binding<String> {
        Binding(
            get: { modelChoice?.choice ?? "auto" },
            set: { id in Task { await chooseModel(id) } }
        )
    }

    // MARK: Your data

    private var dataPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Sources Atlas can use on this phone") {
                if state.allowedSources.isEmpty {
                    ValueRow(label: "No source allowed", value: "Allow on your Mac")
                }
                ForEach(state.allowedSources, id: \.self) { source in
                    toggleRow(DomainLoaders.words(source), Binding(
                        get: { state.selectedSources.contains(source) },
                        set: { state.changeSource(source, include: $0) }
                    ))
                }
            }
            MobileGroup("Allowing and turning off") {
                ValueRow(label: "Allow or turn off sources", value: "On your Mac, in Settings")
            }
        }
    }

    // MARK: Insights

    private var insightsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Today") {
                toggleRow("Show insights on Today", $showInsights)
                choiceRow("How often they refresh", $insightRefresh, [(.manual, "Manual"), (.hourly, "Hourly"), (.daily, "Daily")])
            }
            MobileGroup("Sources for insights") {
                if state.allowedSources.isEmpty {
                    ValueRow(label: "No source allowed", value: "Allow a source on your Mac")
                } else {
                    ForEach(state.allowedSources, id: \.self) { source in
                        toggleRow(DomainLoaders.words(source), Binding(
                            get: { !insightsOff.contains(source) },
                            set: { on in
                                AtlasPreferences.setInsightSource(source, used: on)
                                insightsOff = AtlasPreferences.insightSourcesOff
                            }
                        ))
                    }
                }
            }
        }
    }

    // MARK: Appearance

    private var appearancePage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Look") {
                choiceRow("Colour scheme", $appearance, [(.system, "System"), (.light, "Light"), (.dark, "Dark")])
                ValueRow(label: "Accent", value: "Atlas green")
                choiceRow("Text size", $textSize, [(.standard, "Standard"), (.large, "Large")])
                choiceRow("Spacing", $density, [(.comfortable, "Comfortable"), (.compact, "Compact")])
                toggleRow("Reduce motion", $reduceMotion)
            }
            MobileGroup("Opening") {
                choiceRow("Open on", $startScreen, [(.home, "Home"), (.today, "Today"), (.chat, "Chat")])
                toggleRow("Weather line on Home", $weatherLine)
            }
        }
    }

    // MARK: Notifications

    private var notificationsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("All notifications") {
                toggleRow("Notifications", $notifyAll)
            }
            MobileGroup("Tell me about") {
                toggleRow("Approvals waiting for me", $notifyApprovals).disabled(!notifyAll)
                toggleRow("Bills due", $notifyBills).disabled(!notifyAll)
                toggleRow("Trips", $notifyTrips).disabled(!notifyAll)
                toggleRow("Health reminders", $notifyHealth).disabled(!notifyAll)
            }
        }
    }

    // MARK: More

    private var morePage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Sources") {
                if let list = sources {
                    ForEach(list.sources) { source in
                        sourceRow(source)
                    }
                } else {
                    ValueRow(label: "Loading sources", value: "")
                }
                if let sourceNotice {
                    Text(sourceNotice).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        .padding(.top, 8)
                }
            }
            MobileGroup("This iPhone") {
                ValueRow(label: "Mac Core", value: state.linkState.text)
                Button("Check connection") { Task { await state.refreshConnection() } }
                    .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                    .padding(.vertical, 14)
                    .disabled(!state.hasConnectionInput)
                Button("Remove pairing", role: .destructive) { confirmRemove = true }
                    .buttonStyle(.plain).font(AtlasStyle.body)
                    .padding(.bottom, 14)
                    .disabled(!state.hasConnectionInput)
            }
            MobileGroup("Privacy") {
                ValueRow(label: "Core connection", value: "Your paired Mac only")
                ValueRow(label: "Internet", value: "Only when you ask")
            }
            MobileGroup("About") {
                ValueRow(label: "Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Not reported")
            }
            Text("Removing the pairing removes this phone's key and everything it shows. Pair again with a new code from the Mac.")
                .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
        }
    }

    // MARK: Sources (the paired Core decides what it returns)

    /// One source: a status dot, its title, plain words and one button that calls the same route the Mac uses.
    private func sourceRow(_ source: SourceList.Source) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 12) {
                Circle().fill(Self.dotColor(source.status)).frame(width: 8, height: 8)
                Text(source.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer(minLength: 8)
                Text(source.plainStatus).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                    .multilineTextAlignment(.trailing)
                if let action = source.action, let label = source.buttonLabel {
                    Button(label) { Task { await runSourceAction(source, action) } }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                }
            }
            .padding(.vertical, 14)
            if openedSetup.contains(source.id) {
                Text(source.setupSentence).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, 14)
            }
        }
    }

    /// Allow grants the source through the consent route; Connect opens the Gmail sign-in (mail only); Setup shows its sentence.
    private func runSourceAction(_ source: SourceList.Source, _ action: String) async {
        guard let client = state.nativeClient else { return }
        switch action {
        case "allow":
            do {
                _ = try await client.allowSources([source.id])
                sourceNotice = nil
                await state.refreshConnection()
            } catch {
                sourceNotice = (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request."
            }
            await loadSources()
        case "connect" where source.id == "mail":
            do {
                openURL(try await client.beginGmailConnect())
                sourceNotice = nil
            } catch {
                sourceNotice = (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request."
            }
        case "setup":
            openedSetup.insert(source.id)
        default:
            break
        }
    }

    private func loadSources() async {
        guard let client = state.nativeClient else {
            sources = .notConnected
            return
        }
        do { sources = try await client.sources() } catch { sources = .notConnected }
    }

    /// Green when connected, amber when setup is needed, muted otherwise.
    private static func dotColor(_ status: String) -> Color {
        switch status {
        case "connected": return Color(red: 0.18, green: 0.62, blue: 0.36)
        case "needs_setup": return Color(red: 0.80, green: 0.55, blue: 0.05)
        default: return AtlasStyle.muted
        }
    }

    // MARK: Model calls (the paired Core decides what it returns)

    private func loadModel() async {
        guard let client = state.nativeClient else {
            modelChoice = nil
            modelNotice = "Pair with your Mac first."
            return
        }
        do {
            modelChoice = try await client.modelChoice()
            modelNotice = nil
        } catch {
            modelChoice = nil
            modelNotice = "Model state is not available on this phone."
        }
    }

    private func chooseModel(_ id: String) async {
        guard let client = state.nativeClient else { return }
        do {
            modelChoice = try await client.chooseModel(id)
            modelNotice = nil
        } catch {
            modelNotice = (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request."
            modelChoice = try? await client.modelChoice()
        }
    }

    // MARK: Shared rows

    /// A label with an on/off switch on the right.
    private func toggleRow(_ label: String, _ isOn: Binding<Bool>) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 12) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer(minLength: 8)
                Toggle(label, isOn: isOn).labelsHidden()
            }
            .padding(.vertical, AtlasStyle.rowPadding)
        }
    }

    /// A label above a segmented choice.
    private func choiceRow<T: Hashable>(_ label: String, _ selection: Binding<T>, _ options: [(T, String)]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            VStack(alignment: .leading, spacing: 10) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Picker(label, selection: selection) {
                    ForEach(options, id: \.0) { option in
                        Text(option.1).tag(option.0)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            .padding(.vertical, AtlasStyle.rowPadding)
        }
    }
}

/// One top-level Settings row on the phone: a title, a plain summary and a chevron.
private struct MobileSettingsRow: View {
    let title: String
    let detail: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Text(detail).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                Spacer(minLength: 8)
                Image(systemName: "chevron.right").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, 16)
            .contentShape(Rectangle())
        }
    }
}

/// A Settings page on the phone: a back control, the title and the page content.
private struct MobileSettingsSubpage<Content: View>: View {
    let title: String
    let onBack: () -> Void
    let content: Content

    init(title: String, onBack: @escaping () -> Void, @ViewBuilder content: () -> Content) {
        self.title = title
        self.onBack = onBack
        self.content = content()
    }

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                Button(action: onBack) {
                    Label("Settings", systemImage: "chevron.left")
                        .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                }
                .buttonStyle(.plain)
                ScreenHeader(title: title)
                content
            }
        }
    }
}

/// The screen for one destination on the Mac rail (NA-10). Home, Today, Activity and Settings keep their own views.
@MainActor
@ViewBuilder
func mobileScreen(_ item: MobileDestination, state: MobileState) -> some View {
    switch item {
    case .home: MobileHomeView(state: state)
    case .today: MobileTodayView(state: state)
    case .photos: MobileDomainView(state: state, page: .photos)
    case .documents: MobileDomainView(state: state, page: .documents)
    case .mail: MobileMailView(state: state)
    case .health: MobileDomainView(state: state, page: .health)
    case .travel: MobileDomainView(state: state, page: .travel)
    case .finance: MobileDomainView(state: state, page: .money)
    case .energy: MobileDomainView(state: state, page: .energy)
    case .activity: MobileActivityView(state: state)
    case .settings: MobileSettingsView(state: state)
    }
}

/// Mail: owner-actionable items as tiles on a day strip, loaded on open and on pull to refresh. No search, no forms.
@MainActor
struct MobileMailView: View {
    @ObservedObject var state: MobileState
    @State var mail: MailUseful?
    @State var notice: String?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Mail")
                content
            }
        }
        .refreshable { await reload() }
        .task { await reload() }
    }

    @ViewBuilder private var content: some View {
        if let mail, mail.state == "available" {
            if mail.items.isEmpty {
                QuietLine(text: "Nothing to act on right now.")
            } else {
                ForEach(MailTileFacts.byDay(mail.items)) { day in
                    VStack(alignment: .leading, spacing: 12) {
                        Text(MailTileFacts.shortDate(day.day)).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(alignment: .top, spacing: 12) {
                                ForEach(day.items) { item in MobileMailTile(item: item) }
                            }
                        }
                    }
                }
            }
        } else {
            QuietLine(text: notice ?? "Mail is not connected yet.")
        }
    }

    private func reload() async {
        guard let client = state.nativeClient else { mail = nil; notice = "Pair with your Mac first."; return }
        do { mail = try await client.usefulMail(); notice = nil }
        catch { mail = nil; notice = (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request." }
    }
}

/// One Mail item as a tile: its icon, a word, and the figure or date that matters.
struct MobileMailTile: View {
    let item: MailUseful.Item

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: MailTileFacts.symbol(item.kind)).foregroundStyle(AtlasStyle.accent)
                Spacer()
                Text(MailTileFacts.label(item.kind)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            Spacer(minLength: 0)
            switch item.kind {
            case "bill":
                HStack {
                    Text(item.amount ?? "").font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Circle().trim(from: 0, to: MailTileFacts.dueFraction(item.due) ?? 0)
                        .stroke(AtlasStyle.accent, style: StrokeStyle(lineWidth: 4, lineCap: .round))
                        .rotationEffect(.degrees(-90)).frame(width: 26, height: 26)
                }
            case "reply_owed":
                Text(MailTileFacts.initial(item.sender)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    .frame(width: 36, height: 36).background(Circle().fill(AtlasStyle.canvas))
            case "delivery":
                ProgressView(value: 0).tint(AtlasStyle.accent)
            default:
                Text(item.due.map { MailTileFacts.shortDate(String($0.prefix(10))) } ?? "").font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
            }
        }
        .padding(14)
        .frame(width: 150, height: 120, alignment: .topLeading)
    }
}
