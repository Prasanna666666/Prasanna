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
        ])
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
        ])
    }

    static func energy(_ client: NativeCoreClient) async throws -> DomainPanel {
        let e = try await client.homeEnergy()
        var lines: [String] = []
        if let s = e.summary {
            lines = ["Measured: \(kWh(s.measuredWh))", "Estimated: \(kWh(s.estimatedWh))", "Missing data: \(s.missingSeconds) s"]
        }
        return DomainPanel(note: "Status: \(words(e.status))", blocks: [DomainBlock(title: "Energy", lines: lines)])
    }

    /// NA-93: the Core's list of the owner's document names, newest first. No query.
    static func documents(_ client: NativeCoreClient) async throws -> DomainPanel {
        let r = try await client.documentList()
        return DomainPanel(note: r.documents.isEmpty ? "Nothing in Documents yet." : nil, blocks: [
            DomainBlock(title: "Documents", lines: r.documents.map { $0.title }),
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
        let empty: String? = blocks.isEmpty ? "Nothing is available to this phone right now." : nil
        return DomainPanel(note: next ?? empty, blocks: blocks)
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

/// Shows a loaded panel as grouped rows, or the one line the Core's refusal or failure allows.
struct DomainSections: View {
    let panel: DomainPanel?
    let notice: String?

    var body: some View {
        Group {
            if let notice {
                Section { Text(notice).font(.callout).foregroundStyle(.secondary) }
            }
            if let panel {
                if let note = panel.note {
                    Section { Text(note).font(.callout) }
                }
                ForEach(panel.blocks) { block in
                    Section {
                        if block.lines.isEmpty {
                            Text("Nothing to show.").foregroundStyle(.secondary)
                        }
                        ForEach(Array(block.lines.enumerated()), id: \.offset) { item in
                            Text(item.element)
                        }
                    } header: {
                        Text(block.title)
                    }
                }
            }
        }
    }
}

/// A read-only Mac screen on the phone: loads its one route when shown and on pull to refresh.
@MainActor
struct MobileDomainView: View {
    @ObservedObject var state: MobileState
    let title: String
    let load: @Sendable (NativeCoreClient) async throws -> DomainPanel
    @State var panel: DomainPanel?
    @State var notice: String?

    var body: some View {
        List {
            DomainSections(panel: panel, notice: notice)
        }
        .listStyle(.plain)
        .navigationTitle(title)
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

    var body: some View {
        List {
            Section {
                TextField("Search your documents", text: $query)
                    .textInputAutocapitalization(.never)
                    .submitLabel(.search)
                    .onSubmit { Task { await search() } }
                    .accessibilityLabel("Search your documents")
                Button("Search") { Task { await search() } }
                    .disabled(busy || query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            DomainSections(panel: panel, notice: notice)
        }
        .listStyle(.plain)
        .navigationTitle("Documents")
        .refreshable { await reload() }
        .task { await reload() }
    }

    /// NA-93: the list of the owner's document names, loaded on open and on pull to refresh.
    private func reload() async {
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
        panel = result.0
        notice = result.1
    }
}

/// Settings on the phone: this device's pairing, the sources it may ask for, and removing the pairing.
@MainActor
struct MobileSettingsView: View {
    @ObservedObject var state: MobileState
    @State var confirmRemove = false

    var body: some View {
        List {
            Section("Paired Mac") {
                Label(state.linkState.text, systemImage: state.isAuthorized ? "checkmark.shield" : "lock.shield")
                Button("Check connection") { Task { await state.refreshConnection() } }
                    .disabled(!state.hasConnectionInput)
            }
            Section("Connectors") {
                Text("Connectors are set up and checked on your Mac.").foregroundStyle(.secondary)
            }
            Section("Sources this phone may ask for") {
                if state.allowedSources.isEmpty {
                    Text("None").foregroundStyle(.secondary)
                }
                ForEach(state.allowedSources, id: \.self) { source in
                    Text(DomainLoaders.words(source))
                }
            }
            Section {
                Button("Remove pairing", role: .destructive) { confirmRemove = true }
                    .disabled(!state.hasConnectionInput)
            } footer: {
                Text("Removes this phone's key and everything it shows. Pair again with a new code from the Mac.")
            }
        }
        .navigationTitle("Settings")
        .confirmationDialog("Remove this phone's pairing?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove pairing", role: .destructive) { state.forgetPairing() }
        }
    }
}

/// The phone's More list: every Mac destination that is not a tab.
@MainActor
struct MobileMoreList: View {
    @ObservedObject var state: MobileState

    var body: some View {
        List(MobileDestination.phoneMore) { item in
            NavigationLink {
                mobileScreen(item, state: state)
            } label: {
                Label(item.rawValue, systemImage: item.symbol)
            }
        }
        .navigationTitle("More")
    }
}

/// The screen for one destination. Chat, Today, History and Activity keep their own views.
@MainActor
@ViewBuilder
func mobileScreen(_ item: MobileDestination, state: MobileState) -> some View {
    switch item {
    case .chat: MobileChatView(state: state)
    case .today: MobileTodayView(state: state)
    case .history: MobileHistoryView(state: state)
    case .activity: MobileActivityView(state: state)
    case .home: MobileDomainView(state: state, title: "Home", load: DomainLoaders.home)
    case .photos: MobileDomainView(state: state, title: "Photos", load: DomainLoaders.photos)
    case .documents: MobileDocumentsView(state: state)
    case .health: MobileDomainView(state: state, title: "Health", load: DomainLoaders.health)
    case .travel: MobileDomainView(state: state, title: "Travel", load: DomainLoaders.travel)
    case .finance: MobileDomainView(state: state, title: "Finance", load: DomainLoaders.finance)
    case .energy: MobileDomainView(state: state, title: "Home & Energy", load: DomainLoaders.energy)
    case .settings: MobileSettingsView(state: state)
    }
}
