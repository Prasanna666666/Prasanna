import SwiftUI
import AtlasMacClient

/// One block of plain lines from a Core reply. The phone computes no domain figures; it only lays out what the Core returned.
struct DomainBlock: Sendable, Identifiable {
    let title: String
    let lines: [String]
    var id: String { title }
}

struct DomainPanel: Sendable {
    var note: String?
    var blocks: [DomainBlock]
    /// Bars the Core's figures produce (for example monthly net). Empty when the Core gave none.
    var bars: [DomainBar] = []
    var barsTitle: String = ""
}

/// One bar: a label, the Core's value as a number for its height, and the text the Core wrote.
struct DomainBar: Sendable, Identifiable {
    let label: String
    let value: Double
    let text: String
    var id: String { label }
}

/// A page's one next step, shown when the page has nothing to show: a single button that opens where it is done.
struct NextStep: Sendable {
    let title: String
    let destination: MobileDestination
    var draft: String? = nil
}

/// Bars drawn with native shapes, scaled to the largest value. Heights come from Core values; nothing is estimated here.
struct DomainBarChart: View {
    let bars: [DomainBar]

    var body: some View {
        let largest = bars.map { abs($0.value) }.max() ?? 0
        HStack(alignment: .bottom, spacing: 12) {
            ForEach(bars) { bar in
                VStack(spacing: 6) {
                    Text(bar.text).font(AtlasStyle.caption).monospacedDigit().foregroundStyle(AtlasStyle.muted)
                        .lineLimit(1).minimumScaleFactor(0.6)
                    RoundedRectangle(cornerRadius: 4)
                        .fill(bar.value < 0 ? AtlasStyle.muted : AtlasStyle.accent)
                        .frame(height: largest > 0 ? CGFloat(max(4, 110 * abs(bar.value) / largest)) : 4)
                    Text(bar.label).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .bottom)
            }
        }
        .frame(height: 170, alignment: .bottom)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

/// Runs one call on the shared paired-device client. A refusal from the Core is shown as the Core's own message.
@MainActor
enum DomainCall {
    static func run(_ state: MobileState, _ work: @Sendable (NativeCoreClient) async throws -> DomainPanel) async -> (DomainPanel?, String?) {
        guard let client = state.nativeClient else { return (nil, "Pair with your Mac first.") }
        do { return (try await work(client), nil) }
        catch { return (nil, (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request.") }
    }
}

/// The Mac screens' data, read through the shared NativeCoreClient. Each loader is one existing route.
enum DomainLoaders {
    static func home(_ client: NativeCoreClient) async throws -> DomainPanel {
        briefing(try await client.briefing(), areas: nil)
    }

    static func travel(_ client: NativeCoreClient) async throws -> DomainPanel {
        briefing(try await client.briefing(), areas: ["travel", "travel_updates", "connected_travel_updates"])
    }

    static func finance(_ client: NativeCoreClient) async throws -> DomainPanel {
        let f = try await client.financeSummary()
        return DomainPanel(note: "State: \(words(f.state))", blocks: [
            DomainBlock(title: "Cash flow", lines: (f.cashFlow ?? []).map { cashFlowLine($0) }),
            DomainBlock(title: "Unusual", lines: (f.unusual ?? []).map { unusualLine($0) }),
            DomainBlock(title: "Planned bills", lines: (f.plannedBills ?? []).map { billLine($0) }),
        ], bars: moneyBars(f.cashFlow ?? []), barsTitle: "Net by month")
    }

    /// Bars for the Core's monthly net, in the first currency reported. Rows the Core left blank are skipped.
    static func moneyBars(_ flow: [FinanceSummary.CashFlow]) -> [DomainBar] {
        guard let currency = flow.first?.currency else { return [] }
        return flow.compactMap { row in
            guard row.currency == currency, let net = row.net, let value = Double(net) else { return nil }
            return DomainBar(label: row.month, value: value, text: "\(net) \(currency)")
        }
    }

    static func health(_ client: NativeCoreClient) async throws -> DomainPanel {
        let h = try await client.healthSummary()
        let count = h.readingCount.map { " · \($0) readings" } ?? ""
        return DomainPanel(note: "State: \(words(h.state))\(count)", blocks: [
            DomainBlock(title: "Measures", lines: (h.measures ?? []).map { measureLine($0) }),
        ])
    }

    static func photos(_ client: NativeCoreClient) async throws -> DomainPanel {
        let p = try await client.photoTimeline()
        let total = p.totalInSnapshot.map { " · \($0) in snapshot" } ?? ""
        return DomainPanel(note: "State: \(words(p.state))\(total)", blocks: [
            DomainBlock(title: "Months", lines: (p.months ?? []).map { "\($0.month): \($0.photos) photos, \($0.videos) videos" }),
            DomainBlock(title: "Latest", lines: (p.latest ?? []).map { "\($0.takenAt) · \(words($0.kind))" }),
        ], bars: (p.months ?? []).map { DomainBar(label: $0.month, value: Double($0.photos), text: "\($0.photos)") }, barsTitle: "Photos by month")
    }

    static func energy(_ client: NativeCoreClient) async throws -> DomainPanel {
        let e = try await client.homeEnergy()
        var lines: [String] = []
        if let s = e.summary {
            lines = ["Measured: \(kWh(s.measuredWh))", "Estimated: \(kWh(s.estimatedWh))", "Missing data: \(s.missingSeconds) s"]
        }
        var bars: [DomainBar] = []
        if let s = e.summary {
            bars = [
                DomainBar(label: "Measured", value: Double(s.measuredWh), text: kWh(s.measuredWh)),
                DomainBar(label: "Estimated", value: Double(s.estimatedWh), text: kWh(s.estimatedWh)),
            ]
        }
        return DomainPanel(note: "Status: \(words(e.status))", blocks: [DomainBlock(title: "Energy", lines: lines)], bars: bars, barsTitle: "Measured and estimated")
    }

    /// NA-93: the Core's list of the owner's document names, newest first. No query. The empty line is shown by the screen.
    static func documents(_ client: NativeCoreClient) async throws -> DomainPanel {
        let r = try await client.documentList()
        return DomainPanel(note: nil, blocks: [
            DomainBlock(title: "Newest first", lines: r.documents.map { $0.title }),
        ])
    }

    static func documents(_ client: NativeCoreClient, query: String) async throws -> DomainPanel {
        let r = try await client.librarySearch(query, scope: ["documents"])
        return DomainPanel(note: "State: \(words(r.state))", blocks: [
            DomainBlock(title: "Results", lines: r.results.map { "\($0.title) · \($0.excerpt)" }),
        ])
    }

    static func briefing(_ b: Briefing, areas: [String]?) -> DomainPanel {
        let sections = (b.latest?.sections ?? []).filter { s in
            s.state != "not_permitted" && s.state != "unavailable" && (areas?.contains(s.area) ?? true)
        }
        let blocks = sections.map { s in DomainBlock(title: words(s.area), lines: s.items.map { itemLine($0) }) }
        let next = b.nextAt.map { "Next: \($0)" }
        return DomainPanel(note: next, blocks: blocks)
    }

    static func itemLine(_ i: Briefing.Item) -> String {
        let amount = i.amount.map { ($0 + " " + (i.currency ?? "")).trimmingCharacters(in: .whitespaces) }
        return [i.title, amount, i.at].compactMap { $0 }.joined(separator: " · ")
    }

    static func cashFlowLine(_ c: FinanceSummary.CashFlow) -> String {
        "\(c.month): in \(c.income ?? "–"), out \(c.expense ?? "–"), net \(c.net ?? "–") \(c.currency)"
    }

    static func unusualLine(_ u: FinanceSummary.Unusual) -> String {
        "\(u.day) \(words(u.category)): \(u.amount) \(u.currency)"
    }

    static func billLine(_ b: FinanceSummary.PlannedBill) -> String {
        "\(b.dueDate) \(b.description): \(b.amount) \(b.currency)"
    }

    static func measureLine(_ m: HealthSummary.Measure) -> String {
        let latest = m.latest.map { "\($0.value) \(m.unit) on \($0.date)" } ?? "no reading"
        return "\(words(m.measure)): \(latest) (\(m.count))"
    }

    static func kWh(_ wh: Int) -> String { String(format: "%.1f kWh", Double(wh) / 1000) }

    /// "unusual_expenses" becomes "Unusual expenses".
    static func words(_ value: String) -> String {
        value.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

/// Shows a loaded panel as hairline groups, or the one calm line the Core's refusal or an empty result allows (NA-43).
struct DomainSections: View {
    let panel: DomainPanel?
    let notice: String?
    let emptyLine: String
    var nextStep: NextStep? = nil
    var onNextStep: ((NextStep) -> Void)? = nil

    private var filled: [DomainBlock] { (panel?.blocks ?? []).filter { !$0.lines.isEmpty } }

    var body: some View {
        VStack(alignment: .leading, spacing: 28) {
            if let notice {
                QuietLine(text: notice)
            }
            if let note = panel?.note {
                Text(note).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            if let bars = panel?.bars, !bars.isEmpty {
                MobileGroup(panel?.barsTitle ?? "") {
                    DomainBarChart(bars: bars)
                        .padding(.vertical, 14)
                }
            }
            if filled.isEmpty && (panel?.bars.isEmpty ?? true) {
                if let nextStep, let onNextStep {
                    Button(nextStep.title) { onNextStep(nextStep) }
                        .buttonStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                } else if notice == nil {
                    QuietLine(text: emptyLine)
                }
            }
            ForEach(filled) { block in
                MobileGroup(block.title) {
                    ForEach(Array(block.lines.enumerated()), id: \.offset) { _, line in
                        PlainRow(text: line)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A read-only Mac screen on the phone: loads its one route when shown and on pull to refresh.
@MainActor
struct MobileDomainView: View {
    @ObservedObject var state: MobileState
    let title: String
    let load: @Sendable (NativeCoreClient) async throws -> DomainPanel
    let emptyLine: String
    var nextStep: NextStep? = nil
    @State var panel: DomainPanel?
    @State var notice: String?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: title)
                DomainSections(panel: panel, notice: notice, emptyLine: emptyLine,
                               nextStep: nextStep, onNextStep: { state.openNextStep($0.destination, draft: $0.draft) })
            }
        }
        .refreshable { await reload() }
        .task { await reload() }
    }

    private func reload() async {
        let result = await DomainCall.run(state, load)
        panel = result.0
        notice = result.1
    }
}

/// Documents: the Core's list of the owner's document names, loaded on open and on pull to refresh (NA-93), plus the restored search (NA-42).
@MainActor
struct MobileDocumentsView: View {
    @ObservedObject var state: MobileState
    @State var query = ""
    @State var panel: DomainPanel?
    @State var notice: String?
    @State var busy = false
    @State var searched = false

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Documents")
                VStack(alignment: .leading, spacing: 0) {
                    TextField("Search your documents", text: $query)
                        .textInputAutocapitalization(.never)
                        .submitLabel(.search)
                        .onSubmit { Task { await search() } }
                        .font(AtlasStyle.lead)
                        .foregroundStyle(AtlasStyle.text)
                        .accessibilityLabel("Search your documents")
                        .padding(.vertical, 12)
                    HairlineRule()
                    Button("Search") { Task { await search() } }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                        .padding(.vertical, 12)
                        .disabled(busy || query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                DomainSections(
                    panel: panel,
                    notice: notice,
                    emptyLine: searched ? "No documents match that search." : "Nothing in Documents yet.",
                    nextStep: searched ? nil : NextStep(title: "Add documents in Settings", destination: .settings),
                    onNextStep: { state.openNextStep($0.destination, draft: $0.draft) }
                )
            }
        }
        .refreshable { await reload() }
        .task { await reload() }
    }

    /// NA-93: the list of the owner's document names, loaded on open and on pull to refresh.
    private func reload() async {
        searched = false
        let result = await DomainCall.run(state) { try await DomainLoaders.documents($0) }
        panel = result.0
        notice = result.1
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        busy = true
        defer { busy = false }
        let result = await DomainCall.run(state) { try await DomainLoaders.documents($0, query: text) }
        searched = true
        panel = result.0
        notice = result.1
    }
}

/// Settings on the phone, as the Mac Settings screen: Appearance, Opening, Sources, Privacy, Local model, Connected devices (NA-46).
/// Appearance, text size, opening screen, weather line and Ask sources are kept on this phone only (UserDefaults).
@MainActor
struct MobileSettingsView: View {
    @ObservedObject var state: MobileState
    @State var confirmRemove = false
    @State private var modelChoice: ModelChoice?
    @State private var modelNotice: String?
    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    @AppStorage(AtlasPreferences.startScreenKey) private var startScreen = AtlasPreferences.StartScreen.home
    @AppStorage(AtlasPreferences.weatherLineKey) private var weatherLine = true

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Settings")
                MobileGroup("Appearance") {
                    choiceRow("Appearance", $appearance, [(.system, "System"), (.light, "Light"), (.dark, "Dark")])
                    choiceRow("Text size", $textSize, [(.standard, "Standard"), (.large, "Large")])
                }
                MobileGroup("Opening") {
                    choiceRow("Open on", $startScreen, [(.home, "Home"), (.today, "Today"), (.chat, "Chat")])
                    toggleRow("Weather line on Home", $weatherLine)
                }
                MobileGroup("Sources") {
                    if state.allowedSources.isEmpty {
                        ValueRow(label: "No source connected", value: "")
                    }
                    ForEach(state.allowedSources, id: \.self) { source in
                        toggleRow(DomainLoaders.words(source), Binding(
                            get: { state.selectedSources.contains(source) },
                            set: { state.changeSource(source, include: $0) }
                        ))
                    }
                }
                MobileGroup("Privacy") {
                    ValueRow(label: "Core connection", value: "Your paired Mac only")
                    ValueRow(label: "Internet", value: "Only when you ask")
                }
                MobileGroup("Local model") {
                    if let choice = modelChoice {
                        ValueRow(label: "Answering model", value: choice.choice == "auto" ? "Auto" : choice.choice)
                        if let eligible = choice.eligible, !eligible.isEmpty {
                            choiceRow("Model", modelSelection, [("auto", "Auto")] + eligible.map { ($0.modelId, $0.modelId) })
                        } else {
                            ValueRow(label: "Installed models", value: "None yet")
                        }
                    } else {
                        ValueRow(label: "Answering model", value: modelNotice ?? "Not reported")
                    }
                }
                MobileGroup("Connected devices") {
                    ValueRow(label: "This iPhone", value: state.linkState.text)
                    Button("Check connection") { Task { await state.refreshConnection() } }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                        .padding(.vertical, 14)
                        .disabled(!state.hasConnectionInput)
                    Button("Remove pairing", role: .destructive) { confirmRemove = true }
                        .buttonStyle(.plain).font(AtlasStyle.body)
                        .padding(.bottom, 14)
                        .disabled(!state.hasConnectionInput)
                }
                Text("Removing the pairing removes this phone's key and everything it shows. Pair again with a new code from the Mac.")
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
        }
        .confirmationDialog("Remove this phone's pairing?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove pairing", role: .destructive) { state.forgetPairing() }
        }
        .task { await loadModel() }
    }

    /// Ask uses the Core's chosen model: Auto, or an installed model the owner picks. The pick is sent to the Core, as on the Mac.
    private var modelSelection: Binding<String> {
        Binding(
            get: { modelChoice?.choice ?? "auto" },
            set: { id in Task { await chooseModel(id) } }
        )
    }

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
}

extension MobileSettingsView {
    /// A label with an on/off switch on the right.
    fileprivate func toggleRow(_ label: String, _ isOn: Binding<Bool>) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 12) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer(minLength: 8)
                Toggle(label, isOn: isOn).labelsHidden()
            }
            .padding(.vertical, 14)
        }
    }

    /// A label above a segmented choice.
    fileprivate func choiceRow<T: Hashable>(_ label: String, _ selection: Binding<T>, _ options: [(T, String)]) -> some View {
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
            .padding(.vertical, 14)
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
    case .photos: MobileDomainView(state: state, title: "Photos", load: DomainLoaders.photos, emptyLine: "No photos yet.",
                                   nextStep: NextStep(title: "Allow Photos in Settings", destination: .settings))
    case .documents: MobileDocumentsView(state: state)
    case .mail: MobileMailView(state: state)
    case .health: MobileDomainView(state: state, title: "Health", load: DomainLoaders.health, emptyLine: "No health readings yet.",
                                   nextStep: NextStep(title: "Add a health reading to see progress", destination: .home, draft: "Add a health reading: "))
    case .travel: MobileDomainView(state: state, title: "Travel", load: DomainLoaders.travel, emptyLine: "Connect a travel source in Settings.",
                                   nextStep: NextStep(title: "Connect a travel source in Settings", destination: .settings))
    case .finance: MobileDomainView(state: state, title: "Money", load: DomainLoaders.finance, emptyLine: "No finance records yet.",
                                    nextStep: NextStep(title: "Import your bank transactions to see spending", destination: .settings))
    case .energy: MobileDomainView(state: state, title: "Home & Energy", load: DomainLoaders.energy, emptyLine: "No energy records yet.",
                                   nextStep: NextStep(title: "Connect a home energy source in Settings", destination: .settings))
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
        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
    }
}
