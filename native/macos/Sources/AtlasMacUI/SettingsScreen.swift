import AppKit
import AtlasMacClient
import SwiftUI
import UniformTypeIdentifiers

/// Settings: four sections shared with iPhone (General, Your data, Notifications, More).
/// General groups assistant, appearance and insight preferences. Source grants and connectors change only through the Core's owner routes.
@MainActor
struct SettingsScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var page: SettingsPage?
    // SCR-07: the in-app update control. The owner chooses a release folder; the Core checks and installs it.
    @State private var choosingUpdate = false
    @State private var choosingBackupFolder = false
    @State private var confirmingRollback = false
    @State private var memoryQuery = ""
    @State private var newMemoryText = ""
    @State private var correctionText: [String: String] = [:]
    @State private var expiryText: [String: String] = [:]

    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    @AppStorage(AtlasPreferences.startScreenKey) private var startScreen = AtlasPreferences.StartScreen.home
    @AppStorage(AtlasPreferences.weatherLineKey) private var weatherLine = true
    @AppStorage(AtlasPreferences.showInsightsKey) private var showInsights = true
    @AppStorage(AtlasPreferences.densityKey) private var density = AtlasPreferences.Density.comfortable
    @AppStorage(AtlasPreferences.reduceMotionKey) private var reduceMotion = false
    @AppStorage(AtlasPreferences.notifyAllKey) private var notifyAll = true
    @AppStorage(AtlasPreferences.notifyApprovalsKey) private var notifyApprovals = true
    @AppStorage(AtlasPreferences.notifyBillsKey) private var notifyBills = true
    @AppStorage(AtlasPreferences.notifyTripsKey) private var notifyTrips = true
    @AppStorage(AtlasPreferences.notifyHealthKey) private var notifyHealth = true
    @State private var insightsOff: Set<String> = AtlasPreferences.insightSourcesOff
    @Environment(\.openURL) private var openURL
    // More > Sources: the rows whose Setup button has been pressed, so their explain_next sentence is shown.
    @State private var openedSetup: Set<String> = []

    enum SettingsPage: String, CaseIterable, Identifiable {
        case general, data, notifications, more
        var id: String { rawValue }
        var title: String {
            switch self {
            case .general: return "General"
            case .data: return "Your data"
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
                        SettingsCard {
                            ForEach(SettingsPage.allCases) { item in
                                Button { page = item } label: {
                                    SettingsRow(title: item.title, detail: summary(item))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                    }
                }
            }
        }
        .task {
            await model.refreshUpdate()
            await model.loadDevices()
            await model.loadSources()
            await model.loadInternetForAnswers()
            await model.loadSourceUpdates()
            await model.loadStorage()
            await model.loadBackup()
            await model.loadMemories()
            await model.loadMemoryDeletionAudit()
        }
        .fileImporter(isPresented: $choosingUpdate, allowedContentTypes: [.folder]) { result in
            if case .success(let folder) = result { Task { await model.installUpdate(from: folder) } }
        }
        .fileImporter(isPresented: $choosingBackupFolder, allowedContentTypes: [.folder]) { result in
            if case .success(let folder) = result { Task { await model.setBackupFolder(folder) } }
        }
        .confirmationDialog("Go back to the previous version?", isPresented: $confirmingRollback) {
            Button("Go back") { Task { await model.rollBackUpdate() } }
        }
    }

    /// One line under each top-level row, in plain words.
    private func summary(_ item: SettingsPage) -> String {
        switch item {
        case .general: return "Assistant and appearance"
        case .data: return "\(model.allowedSources.count) allowed"
        case .notifications: return "Approvals, bills, trips and health"
        case .more: return "Sources, devices and system"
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
        case .general: generalPage
        case .data: dataPage
        case .notifications: notificationsPage
        case .more: morePage
        }
    }

    private var generalPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            assistantPage
            appearancePage
            insightsPage
        }
    }

    // MARK: Assistant

    private var assistantPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            group("Model") {
                if model.modelChoice != nil {
                    choiceRow("Default model", modelSelection, modelOptions)
                } else {
                    row("Default model", "Not reported")
                }
            }
            group("Internet") {
                if model.internetForAnswers != nil {
                    toggleRow("Internet for answers", internetForAnswersBinding)
                } else {
                    row("Internet for answers", "Not reported")
                }
            }
        }
    }

    /// "Internet for answers": the Core's one owner switch (off by default). The same value the website and the phones read.
    private var internetForAnswersBinding: Binding<Bool> {
        Binding(
            get: { model.internetForAnswers ?? false },
            set: { on in Task { await model.setInternetForAnswers(on) } }
        )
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
            group("Saved memory") {
                HStack(spacing: 10) {
                    TextField("Search saved memory", text: $memoryQuery)
                        .textFieldStyle(.roundedBorder)
                    Button("Search") { Task { await model.loadMemories(query: memoryQuery) } }
                        .buttonStyle(AtlasButtonStyle()).disabled(model.memoryBusy)
                }
                .padding(.vertical, 8)
                HStack(spacing: 10) {
                    TextField("Add a memory you explicitly want saved", text: $newMemoryText)
                        .textFieldStyle(.roundedBorder)
                    Button("Save") {
                        let value = newMemoryText.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !value.isEmpty else { return }
                        Task { if await model.saveMemory(value) { newMemoryText = "" } }
                    }
                    .buttonStyle(AtlasButtonStyle(solid: true))
                    .disabled(model.memoryBusy || newMemoryText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                .padding(.bottom, 8)
                if let records = model.memories?.items, !records.isEmpty {
                    ForEach(records) { record in
                        VStack(alignment: .leading, spacing: 7) {
                            Text(record.text).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                            Text("\(record.category ?? "Uncategorised") · \(record.confidence) · version \(record.version)")
                                .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            TextField("Correct this memory", text: Binding(
                                get: { correctionText[record.memoryId] ?? record.text },
                                set: { correctionText[record.memoryId] = $0 }
                            ), axis: .vertical)
                            .textFieldStyle(.roundedBorder)
                            Button("Save correction") {
                                let value = (correctionText[record.memoryId] ?? record.text).trimmingCharacters(in: .whitespacesAndNewlines)
                                Task { await model.correctMemory(record, text: value) }
                            }
                            .disabled(model.memoryBusy || (correctionText[record.memoryId] ?? record.text).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                            HStack(spacing: 10) {
                                TextField("Expiry (ISO 8601, optional)", text: Binding(
                                    get: { expiryText[record.memoryId] ?? record.expiresAt ?? "" },
                                    set: { expiryText[record.memoryId] = $0 }
                                ))
                                .textFieldStyle(.roundedBorder)
                                Button("Set expiry") {
                                    let value = expiryText[record.memoryId] ?? record.expiresAt ?? ""
                                    Task { await model.updateMemoryExpiry(record, expiresAt: value.isEmpty ? nil : value) }
                                }
                                .disabled(model.memoryBusy)
                                if record.expiresAt != nil {
                                    Button("Clear") { Task { await model.updateMemoryExpiry(record, expiresAt: nil) } }
                                        .disabled(model.memoryBusy)
                                }
                            }
                            HStack(spacing: 16) {
                                Button("Inspect source") { Task { await model.inspectMemory(record) } }
                                Button("Request deletion") { Task { await model.requestMemoryRemoval(record) } }
                                    .foregroundStyle(.orange)
                            }
                            .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                            if let preview = model.memorySourcePreview, model.memorySourcePreviewID == record.memoryId {
                                Text(preview.text).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                        }
                        .padding(.vertical, AtlasStyle.rowPadding)
                    }
                } else if model.memories != nil {
                    row("No saved memories", "Nothing matched this search")
                } else {
                    row("Memory", model.connected ? "Search to review saved memories" : "Core not connected")
                }
                if let outcome = model.memoryDeleteOutcome {
                    row("Deletion request", outcome.status == "needs_approval"
                         ? "Nothing is deleted yet. Approve it under Activity."
                         : outcome.status)
                }
                if let audit = model.memoryDeletionAudit, !audit.items.isEmpty {
                    row("Deletion history", "\(audit.items.count) recorded deletions")
                }
            }
            group("Open to your chat") {
                ForEach(dataSources) { source in
                    sourceRow(source.id, source.label)
                }
            }
            if !shownUpdates.isEmpty {
                group("Updates") {
                    Button(model.updatingSources ? "Refreshing" : "Refresh now") { Task { await model.refreshAll() } }
                        .disabled(model.updatingSources)
                        .buttonStyle(AtlasButtonStyle()).padding(.vertical, 8)
                    ForEach(shownUpdates) { update in
                        updateRow(update)
                        if update.pace == "morning" {
                            toggleRow("Update \(Self.updateName(update.watcherId).lowercased()) every morning", morningUpdate(update.watcherId))
                        } else if update.watcherId == "documents" || update.watcherId == "photos" {
                            toggleRow("Automatically index new and changed files", morningUpdate(update.watcherId))
                        }
                        if let detects = update.detects {
                            DisclosureGroup("What to look for in photos") {
                                ForEach(Self.photoKinds.filter { detects[$0.0] != nil }, id: \.0) { kind, name in
                                    toggleRow(name, lookFor(kind, update.watcherId))
                                }
                            }
                            .font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                        }
                        if update.attachments != nil {
                            toggleRow("Read mail attachments", readAttachments(update.watcherId))
                            ForEach(Array((update.unopened ?? []).enumerated()), id: \.offset) { _, file in
                                row(file.name, "Not opened: " + file.reason.replacingOccurrences(of: "_", with: " "))
                            }
                        }
                    }
                }
            }
            if let storage = model.storage {
                group("Storage") {
                    storageBar(storage)
                    row("Atlas", Self.size(storage.atlasBytes))
                }
            }
        }
    }

    private static func size(_ bytes: Int64) -> String { ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file) }

    /// The disk Atlas keeps its data on: how full it is, and the free space in words.
    private func storageBar(_ storage: StorageStatus) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            ProgressView(value: storage.usedShare)
                .tint(storage.pressure == "ok" ? AtlasStyle.accent : Color.orange)
                .accessibilityLabel("Disk used")
            HStack {
                Text("\(Self.size(storage.freeBytes)) free").foregroundStyle(AtlasStyle.text)
                Spacer()
                Text("of \(Self.size(storage.totalBytes))").foregroundStyle(AtlasStyle.muted)
            }
            .font(AtlasStyle.body)
        }
        .padding(.vertical, AtlasStyle.rowPadding)
    }

    /// Mail and notes update each morning; documents and photos only from their button (UC-038).
    private var shownUpdates: [SourceUpdate] {
        ["mail", "notes", "documents", "photos"].compactMap { id in model.sourceUpdates.first { $0.watcherId == id && $0.state != "stopped" } }
    }

    /// Notes are read together with Apple Reminders and Calendar.
    private static func updateName(_ source: String) -> String {
        source == "notes" ? "Notes, reminders and calendar" : source.prefix(1).uppercased() + source.dropFirst()
    }

    private func morningUpdate(_ source: String) -> Binding<Bool> {
        Binding(
            get: { model.sourceUpdates.contains { $0.watcherId == source && $0.state != "paused" } },
            set: { on in Task { await model.setMorningUpdate(source, on) } }
        )
    }

    private static let photoKinds = [
        ("things", "Things and scenes"), ("animals", "Animals"), ("people", "People"), ("words", "Written words"),
        ("codes", "Documents and codes"), ("colours", "Colours"), ("picture", "Light, sharpness and time of day"),
    ]

    private func lookFor(_ kind: String, _ source: String) -> Binding<Bool> {
        Binding(
            get: { model.sourceUpdates.contains { $0.watcherId == source && $0.detects?[kind] == true } },
            set: { on in Task { await model.setLookFor(kind, in: source, on) } }
        )
    }

    private func readAttachments(_ source: String) -> Binding<Bool> {
        Binding(
            get: { model.sourceUpdates.contains { $0.watcherId == source && $0.attachments == true } },
            set: { on in Task { await model.setReadAttachments(source, on) } }
        )
    }

    private func updateRow(_ update: SourceUpdate) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(Self.updateName(update.watcherId)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(update.updating == true ? "Updating" : "Ready")
                    .font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, AtlasStyle.rowPadding)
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
            row(label, "On")  // chat is open on everything Atlas holds: there is nothing to switch off
        } else {
            VStack(alignment: .leading, spacing: 0) {
                HairlineRule()
                HStack(spacing: 16) {
                    Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Button("Allow") { Task { await model.allowSource(source) } }
                        .buttonStyle(AtlasButtonStyle())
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
                row("Dashboard refresh", "Every 5 minutes while open")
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
                choiceRow("Open on", $startScreen, [(.home, "Home"), (.today, "Today")])
                toggleRow("Weather line on Home", $weatherLine)
            }
        }
    }

    // MARK: Notifications

    private var notificationsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            group("All notifications") {
                toggleRow("Notifications", $notifyAll)
            }
            group("Tell me about") {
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
            group("Sources") {
                if let list = model.sources {
                    ForEach(list.sources) { source in
                        sourceRow(source)
                    }
                } else {
                    row("Loading sources", "")
                }
            }
            group("iPhone") {
                toggleRow("Connect iPhone", Binding(
                    get: { model.phoneRelayOn },
                    set: { on in Task { await model.setPhoneRelay(on) } }
                ))
                .disabled(model.restartingCore)
                row("Away from home", "Uses Tailscale on this Mac and the iPhone")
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
            group("Backup") {
                row("Destination", model.backup?.destination ?? "Not configured")
                HStack {
                    Spacer()
                    Button("Choose backup folder") { choosingBackupFolder = true }
                        .disabled(model.backingUp || !model.connected)
                }
                .buttonStyle(.plain).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                .padding(.vertical, AtlasStyle.rowPadding)
                row("Last verified", model.backup?.latestVerifiedAt ?? "No verified backup yet")
                row("Last outcome", model.backup?.lastOutcome ?? "Not run")
                HStack {
                    Spacer()
                    Button(model.backingUp ? "Backing up…" : "Back up now") {
                        Task { await model.runBackup() }
                    }
                    .disabled(model.backingUp || !model.connected)
                }
                .buttonStyle(.plain).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                .padding(.vertical, AtlasStyle.rowPadding)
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

    /// One source: a status dot, its title and plain words, and one button that calls the matching existing route.
    @ViewBuilder
    private func sourceRow(_ source: SourceList.Source) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Circle().fill(Self.dotColor(source.status)).frame(width: 8, height: 8)
                Text(source.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(source.plainStatus).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                if let action = source.action, let label = source.buttonLabel {
                    // Documents: the button opens the system folder picker, never a text box.
                    let shown = source.id == "documents" ? "Choose folder" : label
                    Button(shown) { runSourceAction(source, action) }
                        .buttonStyle(AtlasButtonStyle())
                }
            }
            .padding(.vertical, AtlasStyle.rowPadding)
            if openedSetup.contains(source.id) {
                Text(source.setupSentence).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, AtlasStyle.rowPadding)
            }
        }
    }

    /// Allow grants the source through the consent route; Connect opens the Gmail sign-in (mail only); Documents opens the
    /// folder picker; Setup shows its sentence.
    private func runSourceAction(_ source: SourceList.Source, _ action: String) {
        switch action {
        case "allow" where source.id == "documents":
            chooseDocumentsFolder(source, allowFirst: true)
        case "allow":
            Task { await model.allowSource(source.id); await model.loadSources() }
        case "setup" where source.id == "documents":
            chooseDocumentsFolder(source, allowFirst: false)
        case "connect" where source.id == "mail":
            Task { if let url = await model.gmailSignInURL() { openURL(url) } }
        case "setup":
            openedSetup.insert(source.id)
        default:
            break
        }
    }

    /// The system folder picker (NSOpenPanel). Cancelling changes nothing. The consent grant for documents comes first
    /// when the row offered Allow, then the Core moves the index to the chosen folder.
    private func chooseDocumentsFolder(_ source: SourceList.Source, allowFirst: Bool) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = "Choose"
        panel.message = "Choose the folder Atlas should index for documents."
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        Task {
            if allowFirst { await model.allowSource(source.id) }
            await model.setDocumentsFolder(folder)
        }
    }

    /// Green when connected, amber when setup is needed, muted otherwise.
    static func dotColor(_ status: String) -> Color {
        switch status {
        case "connected": return Color(red: 0.18, green: 0.62, blue: 0.36)
        case "needs_setup": return Color(red: 0.80, green: 0.55, blue: 0.05)
        default: return AtlasStyle.muted
        }
    }

    // MARK: Shared rows

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        SettingsCard(title, content: content)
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
                Toggle(label, isOn: isOn).labelsHidden().toggleStyle(.switch).tint(AtlasStyle.accent)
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
