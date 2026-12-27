import AppKit
import AtlasMacClient
import SwiftUI
import UniformTypeIdentifiers

/// Settings, as a personal app: an account header, six rows (Assistant, Your data, Insights, Appearance, Notifications, More).
/// Each row opens one page of toggles and choices. Choices are kept on this Mac (AtlasPreferences). Source grants and
/// connectors change only through the Core's existing owner routes.
@MainActor
struct SettingsScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var page: SettingsPage?
    // SCR-07: the in-app update control. The owner chooses a release folder; the Core checks and installs it.
    @State private var choosingUpdate = false
    @State private var confirmingRollback = false

    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    @AppStorage(AtlasPreferences.startScreenKey) private var startScreen = AtlasPreferences.StartScreen.home
    @AppStorage(AtlasPreferences.weatherLineKey) private var weatherLine = true
    @AppStorage(AtlasPreferences.defaultModelKey) private var defaultModel = "auto"
    @AppStorage(AtlasPreferences.showModelKey) private var showModel = false
    @AppStorage(AtlasPreferences.routeQuickKey) private var routeQuick = "auto"
    @AppStorage(AtlasPreferences.routeResearchKey) private var routeResearch = "auto"
    @AppStorage(AtlasPreferences.routeLongKey) private var routeLong = "auto"
    @AppStorage(AtlasPreferences.routingKey) private var routing = AtlasPreferences.Routing.auto
    @AppStorage(AtlasPreferences.showInsightsKey) private var showInsights = true
    @AppStorage(AtlasPreferences.insightRefreshKey) private var insightRefresh = AtlasPreferences.Refresh.daily
    @AppStorage(AtlasPreferences.densityKey) private var density = AtlasPreferences.Density.comfortable
    @AppStorage(AtlasPreferences.reduceMotionKey) private var reduceMotion = false
    @AppStorage(AtlasPreferences.notifyApprovalsKey) private var notifyApprovals = true
    @AppStorage(AtlasPreferences.notifyBillsKey) private var notifyBills = true
    @AppStorage(AtlasPreferences.notifyTripsKey) private var notifyTrips = true
    @AppStorage(AtlasPreferences.notifyHealthKey) private var notifyHealth = true
    @State private var insightsOff: Set<String> = AtlasPreferences.insightSourcesOff

    enum SettingsPage: String, CaseIterable, Identifiable {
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

    /// The sources Atlas knows by name, with the label the owner sees. Any other allowed source is listed too.
    private static let knownSources: [DataSource] = [
        DataSource(id: "finance", label: "Money"), DataSource(id: "health", label: "Health"), DataSource(id: "mail", label: "Mail"),
        DataSource(id: "attachments", label: "Attachments"), DataSource(id: "documents", label: "Documents"),
        DataSource(id: "travel", label: "Travel"), DataSource(id: "photos", label: "Photos"),
        DataSource(id: "calendar", label: "Calendar"), DataSource(id: "notes", label: "Notes"),
    ]

    var body: some View {
        Group {
            if let page {
                SettingsSubpage(title: page.title, onBack: { self.page = nil }) {
                    detail(page)
                }
            } else {
                CanvasPage {
                    VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                        ScreenHeader(title: "Settings")
                        accountHeader
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(SettingsPage.allCases) { item in
                                Button { page = item } label: {
                                    SettingsRow(title: item.title, detail: summary(item))
                                }
                                .buttonStyle(.plain)
                            }
                            HairlineRule()
                        }
                        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                    }
                }
            }
        }
        .task {
            await model.refreshUpdate()
            await model.loadDevices()
            await model.loadConnectors()
        }
        .fileImporter(isPresented: $choosingUpdate, allowedContentTypes: [.folder]) { result in
            if case .success(let folder) = result { Task { await model.installUpdate(from: folder) } }
        }
        .confirmationDialog("Go back to the previous version?", isPresented: $confirmingRollback) {
            Button("Go back") { Task { await model.rollBackUpdate() } }
        }
    }

    /// One line under each top-level row, in plain words.
    private func summary(_ item: SettingsPage) -> String {
        switch item {
        case .assistant: return defaultModel == "auto" ? "Choosing the best model" : defaultModel
        case .data: return "\(model.allowedSources.count) allowed"
        case .insights: return showInsights ? "Shown on Today" : "Hidden on Today"
        case .appearance: return appearance.rawValue.capitalized
        case .notifications: return "Approvals, bills, trips and health"
        case .more: return "Connectors, Core and about"
        }
    }

    private var accountHeader: some View {
        HStack(spacing: 16) {
            Image(systemName: "person.crop.circle").font(.system(size: 40)).foregroundStyle(AtlasStyle.accent)
            VStack(alignment: .leading, spacing: 4) {
                Text("Your Atlas").font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Text("Kept private on this Mac").font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
            }
            Spacer()
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }

    @ViewBuilder
    private func detail(_ page: SettingsPage) -> some View {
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
            group("Model") {
                row("Answering now", model.modelChoice.map { display($0.choice) } ?? "Not reported")
                choiceRow("Default model", modelSelection, modelOptions)
                toggleRow("Show the model in answers", $showModel)
            }
            group("Which model answers") {
                choiceRow("Routing", $routing, [(.auto, "Auto"), (.quick, "Quick"), (.research, "Research"), (.long, "Long")])
                choiceRow("Quick questions", $routeQuick, modelOptions)
                choiceRow("Research questions", $routeResearch, modelOptions)
                choiceRow("Long answers", $routeLong, modelOptions)
            }
            group("Installed models") {
                if let eligible = model.modelChoice?.eligible, !eligible.isEmpty {
                    ForEach(eligible) { descriptor in
                        row(descriptor.modelId, "\(descriptor.role), \(descriptor.runtime)")
                    }
                } else {
                    row("Installed models", "None yet")
                }
            }
        }
    }

    /// Auto, or each installed model the Core reports.
    private var modelOptions: [(String, String)] {
        [("auto", "Auto")] + (model.modelChoice?.eligible ?? []).map { ($0.modelId, $0.modelId) }
    }

    /// The Core's chosen default model: Auto, or the installed model the owner picks. The pick is sent to the Core.
    private var modelSelection: Binding<String> {
        Binding(
            get: { model.modelChoice?.choice ?? "auto" },
            set: { id in Task { await model.chooseModel(id) } }
        )
    }

    // MARK: Your data

    private var dataPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            group("Sources Atlas can use") {
                ForEach(dataSources) { source in
                    sourceRow(source.id, source.label)
                }
            }
            group("Welcome") {
                Button("Run the welcome steps again") { model.restartWelcome() }
                    .buttonStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                    .padding(.vertical, AtlasStyle.rowPadding)
            }
            if !model.allowedSources.isEmpty {
                group("Turn off everything") {
                    Button("Turn off all sources", role: .destructive) { Task { await model.revokeAllSources() } }
                        .buttonStyle(.plain).font(AtlasStyle.lead)
                        .padding(.vertical, AtlasStyle.rowPadding)
                }
            }
        }
    }

    /// Known sources first, then any other source the Core allows.
    private var dataSources: [DataSource] {
        let known = Self.knownSources
        let extra = model.allowedSources
            .filter { id in !known.contains { $0.id == id } }
            .map { DataSource(id: $0, label: display($0)) }
        return known + extra
    }

    @ViewBuilder
    private func sourceRow(_ source: String, _ label: String) -> some View {
        if model.allowedSources.contains(source) {
            toggleRow(label, Binding(
                get: { model.selectedSources.contains(source) },
                set: { model.setSourceUsed(source, $0) }
            ))
        } else {
            VStack(alignment: .leading, spacing: 0) {
                HairlineRule()
                HStack(spacing: 16) {
                    Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Button("Allow") { Task { await model.allowSource(source) } }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                }
                .padding(.vertical, AtlasStyle.rowPadding)
            }
        }
    }

    // MARK: Insights

    private var insightsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            group("Today") {
                toggleRow("Show insights on Today", $showInsights)
                choiceRow("How often they refresh", $insightRefresh, [(.manual, "Manual"), (.hourly, "Hourly"), (.daily, "Daily")])
            }
            group("Sources for insights") {
                if model.allowedSources.isEmpty {
                    row("No source allowed", "Allow a source in Your data")
                } else {
                    ForEach(model.allowedSources, id: \.self) { source in
                        toggleRow(display(source), Binding(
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
            group("Look") {
                choiceRow("Colour scheme", $appearance, [(.system, "System"), (.light, "Light"), (.dark, "Dark")])
                row("Accent", "Atlas green")
                choiceRow("Text size", $textSize, [(.standard, "Standard"), (.large, "Large")])
                choiceRow("Spacing", $density, [(.comfortable, "Comfortable"), (.compact, "Compact")])
                toggleRow("Reduce motion", $reduceMotion)
            }
            group("Opening") {
                choiceRow("Open on", $startScreen, [(.home, "Home"), (.today, "Today"), (.chat, "Chat")])
                toggleRow("Weather line on Home", $weatherLine)
            }
        }
    }

    // MARK: Notifications

    private var notificationsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            group("Tell me about") {
                toggleRow("Approvals waiting for me", $notifyApprovals)
                toggleRow("Bills due", $notifyBills)
                toggleRow("Trips", $notifyTrips)
                toggleRow("Health reminders", $notifyHealth)
            }
        }
    }

    // MARK: More

    private var morePage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            group("Connectors") {
                if let list = model.connectors, !list.connectors.isEmpty {
                    ForEach(list.connectors) { connector in
                        connectorRow(connector)
                    }
                } else {
                    row("No connectors reported", "")
                }
            }
            group("Connected devices") {
                let devices = model.devices?.devices.filter { !$0.isRevoked } ?? []
                if devices.isEmpty {
                    row("No paired device", "")
                } else {
                    ForEach(devices) { device in
                        row(device.label, device.connection)
                    }
                }
            }
            group("Core") {
                row("Core", model.connected ? "Running on this Mac" : "Not connected")
                row("Core details", model.consentDebug.isEmpty ? "None" : model.consentDebug)
                logRow
                HStack(spacing: 12) {
                    Button(model.restartingCore ? "Restarting the Core" : "Restart the Core") { Task { _ = await model.restartCore() } }
                        .disabled(model.restartingCore)
                }
                .buttonStyle(.plain).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                .padding(.vertical, AtlasStyle.rowPadding)
            }
            group("Updates") {
                if let update = model.update {
                    row("Installed version", update.installed ?? "Not managed yet")
                    HStack(spacing: 12) {
                        Button("Install from a release folder") { choosingUpdate = true }
                            .disabled(model.updateBusy)
                        Button("Go back to the previous version") { confirmingRollback = true }
                            .disabled(!update.canRollBack || model.updateBusy)
                    }
                    .buttonStyle(.plain).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                    .padding(.vertical, AtlasStyle.rowPadding)
                } else {
                    row("Updates", "Not managed by this Core")
                }
            }
            group("About") {
                row("Version", model.update?.installed ?? "Not reported")
                row("Connection", "This Mac only")
                row("Internet", "Only when you ask")
            }
        }
    }

    /// The Core's log folder (core.log is written here) with a button that opens it in Finder.
    private var logRow: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text("Log folder").font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(CoreHost.dataFolder).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    .lineLimit(1).truncationMode(.middle)
                Button("Show in Finder") { NSWorkspace.shared.open(URL(fileURLWithPath: CoreHost.dataFolder, isDirectory: true)) }
                    .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                    .disabled(CoreHost.dataFolder.isEmpty)
            }
            .padding(.vertical, AtlasStyle.rowPadding)
        }
    }

    @ViewBuilder
    private func connectorRow(_ connector: ConnectorList.Connector) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(connector.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(Self.connectorState(connector)).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                if connector.state == "connected" {
                    Button("Disconnect", role: .destructive) { Task { await model.disconnectConnector(connector.id) } }
                        .buttonStyle(.plain).font(AtlasStyle.body)
                }
            }
            .padding(.vertical, AtlasStyle.rowPadding)
        }
    }

    /// Plain words for the Core's connector state. A link that lost its sign-in or changed account asks for a sign-in.
    static func connectorState(_ connector: ConnectorList.Connector) -> String {
        let signIn = connector.problem == "unauthorised" || connector.problem == "identity_changed"
        switch connector.state {
        case "connected": return "Connected"
        case "needs_attention": return signIn ? "Needs your sign-in" : "Needs attention"
        case "not_connected": return connector.problem == "identity_changed" ? "Needs your sign-in" : "Not connected"
        default: return "Not connected"
        }
    }

    // MARK: Shared rows

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
            content()
            HairlineRule()
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }

    private func row(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(value).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, AtlasStyle.rowPadding)
        }
    }

    /// A label with an on/off switch on the right.
    private func toggleRow(_ label: String, _ isOn: Binding<Bool>) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Toggle(label, isOn: isOn).labelsHidden().toggleStyle(.switch)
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

/// One source line on the Your data page.
private struct DataSource: Identifiable {
    let id: String
    let label: String
}

/// One top-level Settings row: a title, a plain summary and a chevron.
private struct SettingsRow: View {
    let title: String
    let detail: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Text(detail).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                Spacer()
                Image(systemName: "chevron.right").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, AtlasStyle.rowPadding + 2)
            .contentShape(Rectangle())
        }
    }
}

/// A Settings page: a back control, the page title and its content, in the shared page frame.
private struct SettingsSubpage<Content: View>: View {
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
