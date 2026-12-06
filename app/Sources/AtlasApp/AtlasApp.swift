import AtlasKit
import CryptoKit
import Security
import SwiftUI
import UserNotifications

/// The app owns the Core it starts: quitting the app (menu, window close, logout, shutdown) stops it, waits for it and reaps it, so no Core keeps processing sources after the UI is gone.
/// If the app crashes instead, the Core stops by itself (it watches its parent) and the next launch reaps anything left behind (`CoreLauncher.reapLeftovers`).
final class AppDelegate: NSObject, NSApplicationDelegate {
    /// Test-scoped appearance: only the UI tests set ATLAS_UI_TEST_APPEARANCE, so the accessibility audit can run in a known, verified
    /// Light or Dark appearance. Without it the app follows the system, as always.
    func applicationWillFinishLaunching(_ notification: Notification) {
        #if DEBUG  // the UI tests run a Debug build; a release build carries no test seam at all
        switch ProcessInfo.processInfo.environment["ATLAS_UI_TEST_APPEARANCE"] {
        case "Dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        case "Light": NSApp.appearance = NSAppearance(named: .aqua)
        default: break
        }
        guard let path = ProcessInfo.processInfo.environment["ATLAS_UI_TEST_STATE_FILE"] else { return }
        // UI-test diagnostics only (architect review 6094872675, MAC-08 option iii): the app's own record of whether it is active and which
        // window is key, written to the file the test names, so an accessibility tree that reports the window as Disabled can be explained.
        let names: [Notification.Name] = [NSApplication.didBecomeActiveNotification, NSApplication.didResignActiveNotification, NSWindow.didBecomeKeyNotification, NSWindow.didResignKeyNotification, NSWindow.didBecomeMainNotification, NSWindow.didChangeOcclusionStateNotification]
        for name in names {
            stateObservers.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { _ in MainActor.assumeIsolated { Self.recordState(name.rawValue, to: path) } })
        }
        if ProcessInfo.processInfo.environment["ATLAS_UI_TEST_KEY_WINDOW"] == "1" {
            // UI-test diagnostics (MAC-08 option a): on the hosted runner the window became main but never key, and macOS reported it occluded.
            // Make it key and front once it is main, so the audit measures an active, key, visible window; the app's state file records the result.
            stateObservers.append(NotificationCenter.default.addObserver(forName: NSWindow.didBecomeMainNotification, object: nil, queue: .main) { note in
                MainActor.assumeIsolated {
                    guard let window = note.object as? NSWindow, !window.isKeyWindow else { return }
                    NSApp.activate(ignoringOtherApps: true)
                    window.makeKeyAndOrderFront(nil)
                    window.orderFrontRegardless()
                    Self.recordState("made-key", to: path)
                }
            })
        }
        #endif
    }

    private var stateObservers: [NSObjectProtocol] = []

    @MainActor static func recordState(_ event: String, to path: String) {
        let windows = NSApp.windows.map { w in "'\(w.title)' key=\(w.isKeyWindow) main=\(w.isMainWindow) visible=\(w.isVisible) visibleOcclusion=\(w.occlusionState.contains(.visible)) sheet=\(w.attachedSheet != nil)" }
        let line = "\(event): appearance=\(NSApp.effectiveAppearance.name.rawValue) active=\(NSApp.isActive) hidden=\(NSApp.isHidden) modal=\(NSApp.modalWindow != nil) policy=\(NSApp.activationPolicy().rawValue) windows=\(windows)\n"
        if let handle = FileHandle(forWritingAtPath: path) {
            handle.seekToEndOfFile()
            handle.write(Data(line.utf8))
            try? handle.close()
        } else {
            try? line.write(toFile: path, atomically: true, encoding: .utf8)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { Launcher.shared.stop() }
}

@main
struct AtlasApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel()
    var body: some Scene {
        WindowGroup("Atlas") {
            #if DEBUG
            if ProcessInfo.processInfo.environment["ATLAS_UI_TEST_PROBE"] == "1" {
                UITestProbeView().frame(minWidth: 520, minHeight: 420)  // UI-test diagnostics only: the flagged paragraph alone in a plain window
            } else {
                RootView(model: model).frame(minWidth: 520, minHeight: 420)
            }
            #else
            RootView(model: model).frame(minWidth: 520, minHeight: 420)
            #endif
        }
        .commands {
            CommandMenu("Go") {
                ForEach(1...6, id: \.self) { number in
                    if let destination = Sidebar.destination(forShortcut: number, in: model.availability) {
                        Button(destination.title) { model.selection = destination }.keyboardShortcut(KeyEquivalent(Character("\(number)")), modifiers: .command)
                    }
                }
            }
        }
    }
}

/// The owner client's identity lives in the Keychain: a random client id and an Ed25519 key, both generated once on first run. The public key is enrolled with the Core as the owner
/// client by `CoreClient.enrolSelf()` the first time the Core says it does not know this client (see `ConversationModel.refreshConsent`).
enum KeyStore {
    private static func read(_ service: String) -> Data? {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecReturnData as String: true]
        var item: CFTypeRef?
        return SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess ? item as? Data : nil
    }

    private static func write(_ service: String, _ data: Data) throws {
        let add: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecValueData as String: data,
                                  kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
        guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { throw AtlasError.local("keychain") }
    }

    static func identity() throws -> (id: String, signer: Curve25519.Signing.PrivateKey) {
        let signer: Curve25519.Signing.PrivateKey
        if let data = read("atlas-owner-client") { signer = try Curve25519.Signing.PrivateKey(rawRepresentation: data) } else {
            signer = Curve25519.Signing.PrivateKey(); try write("atlas-owner-client", signer.rawRepresentation)
        }
        if let data = read("atlas-owner-client-id"), let id = String(data: data, encoding: .utf8) { return (id, signer) }
        let id = "owner-" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(16)
        try write("atlas-owner-client-id", Data(id.utf8))
        return (id, signer)
    }
}

/// The app owns its Core: it starts it with `CoreLauncher`, which generates a one-time bootstrap code, hands it to the Core over the child's standard input and keeps it in memory
/// here. A Core started any other way has no code and refuses to start on a fresh data folder. Where the Core executable comes from (packaging) is NOT built: `coreExecutable` points
/// at a Python with the `atlas_core` package, for development.
enum Launcher {
    private static let home = FileManager.default.homeDirectoryForCurrentUser
    /// The folders the owner designates: Documents and Apple Mail's own folder (the Core only reads them once the owner enabled the source AND macOS lets it list them), and the
    /// installed public key that signed the model manifest (bundled with the app; where it lives is part of packaging, not built).
    /// The Python bundled inside the app (`scripts/package_mac.sh`), else the system one for development.
    /// A development and CI override: a Python with `atlas_core` installed, named by the environment of the person running the app. The packaged app never sets it.
    private static let developmentPython: URL? = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"].flatMap { FileManager.default.isExecutableFile(atPath: $0) ? URL(fileURLWithPath: $0) : nil }
    private static let bundledPython = Bundle.main.resourceURL?.appendingPathComponent("python/bin/python3")
    private static let support = home.appendingPathComponent("Library/Application Support/Atlas")
    /// The update screen exists only when the release-signing public key is installed: without it the Core is not told about updates and the section stays hidden.
    /// The phone channel is off unless the owner saved a private address for it in Settings; the Core refuses anything that is not private again.
    private static var relayArguments: [String] {
        guard let saved = UserDefaults.standard.string(forKey: "atlas.relayBind"), let bind = RelayBind.parse(saved) else { return [] }
        return ["--relay-bind", bind]
    }

    private static var updateArguments: [String] {
        let key = support.appendingPathComponent("release.pub")
        return FileManager.default.fileExists(atPath: key.path) ? ["--update-root", support.appendingPathComponent("app").path, "--update-pubkey", key.path] : []
    }
    static let shared: CoreLauncher = {
        prepareBrowser()
        return CoreLauncher(
        executable: developmentPython ?? bundledPython.flatMap { FileManager.default.isExecutableFile(atPath: $0.path) ? $0 : nil } ?? URL(fileURLWithPath: "/usr/bin/python3"),
        arguments: ["-m", "atlas_core.serve",
                    "--documents-source", "documents=" + home.appendingPathComponent("Documents").path,
                    "--mail-source", "mail=" + home.appendingPathComponent("Library/Mail").path,
                    "--manifest-pubkey", support.appendingPathComponent("models/manifest.pub").path] + updateArguments + relayArguments)
    }()

    /// The browser for web reading travels inside the app when it was packaged with one; the Core's worker finds it through this variable. Nothing is downloaded at run time.
    private static func prepareBrowser() {
        guard let folder = Bundle.main.resourceURL?.appendingPathComponent("browsers"), FileManager.default.fileExists(atPath: folder.path) else { return }
        setenv("PLAYWRIGHT_BROWSERS_PATH", folder.path, 1)
    }
    static var bootstrapCode: String? { shared.bootstrapCode }
}

/// One finished or running exchange in the Ask Atlas conversation.
struct Turn: Identifiable {
    let id = UUID()
    let question: String
    var answer: AnswerView?
    var phase: TaskPhase?
    var failure: String?
    var taskID: String?
    var found: SearchOnlyView?  // UC-L08: the model was not available, so no answer was written; what Atlas found instead
    var note: String? = nil  // a past question reopened from the history whose answer cannot be shown (withheld, none, still running)
    var ending: TaskEnding? = nil  // UC-016: how it ended, in plain words with the next step (cancelled, expired, failed and why, no evidence)
}

struct DeviceRow: Identifiable {
    let id: String
    let label: String
    let revoked: Bool
}

@MainActor
final class AppModel: ObservableObject {
    // Navigation and launch
    @Published var selection: Destination = .home
    @Published var launch: LaunchState = .startingCore
    @Published var needsGetStarted = true
    // Finance and sources the owner could still turn on
    @Published var financeServed = false
    @Published var finance: LoadState<FinanceView> = .idle
    @Published var healthServed = false
    @Published var health: LoadState<HealthView> = .idle
    @Published var voiceState: VoiceState = .idle
    private(set) lazy var voice: VoiceSession = VoiceSession(input: SystemSpeech(), draft: { [unowned self] in self.question }, setDraft: { [unowned self] in self.question = $0 })
    @Published var webServed = false
    @Published var webHosts: LoadState<[String]> = .idle
    @Published var webPage: WebPageView?
    @Published var webMessage: String?
    @Published var connectionsServed = false
    @Published var connections: LoadState<[ConnectorView]> = .idle
    @Published var connectionMessage: String?
    @Published var reading = false
    private(set) lazy var aloud: AloudSession = AloudSession(speaker: SystemSpeaker())
    @Published var highlights: AnswerView?
    @Published var highlightsNote: String?
    @Published var review: LoadState<ReviewView> = .idle
    @Published var updates: LoadState<UpdateView> = .idle
    @Published var updateMessage: String?
    @Published var backups: LoadState<BackupView> = .idle
    @Published var backupMessage: String?
    @Published private(set) var memories: LoadState<[MemoryItem]> = .idle
    @Published private(set) var briefingSchedule: LoadState<BriefingScheduleStatus> = .idle
    @Published private(set) var latestBriefing: LoadState<Briefing> = .idle
    private var briefingRequest: UUID?
    @Published private(set) var changesPage: LoadState<ChangePage> = .idle
    @Published private(set) var changesMessage: String?
    private var changesRequest: UUID?
    @Published private(set) var briefingScheduleMessage: String?
    @Published private(set) var savingBriefingSchedule = false
    @Published private(set) var sourceWatchers: LoadState<[SourceWatcher]> = .idle
    @Published private(set) var watcherMessage: String?
    @Published private(set) var savingWatcher = false
    private var watcherRequest: UUID?
    @Published private(set) var memoryAudit: [String] = []
    @Published private(set) var memoryMessage: String?
    @Published private(set) var savingMemory = false
    private var memoryRequest: UUID?
    @Published var offeredSources: [String] = []
    // Own records (Calendar, Contacts, Notes)
    @Published var editsAvailable = false
    @Published var ownRecords: [OwnDomain: LoadState<[OwnRecord]>] = [:]
    @Published private(set) var bulkUndoIDs: [OwnDomain: String] = [:]
    @Published private(set) var bulkUndoMessages: [OwnDomain: String] = [:]
    @Published private(set) var bulkUndoInProgress: Set<OwnDomain> = []
    @Published var undoLabel: String?
    @Published var undoFailure: String?
    private(set) var undoActionID: String?
    // Library
    @Published var library: LoadState<LibraryPage> = .idle
    @Published var libraryQuery = ""
    @Published var librarySort = LibrarySort.bestMatch
    @Published var libraryFilter: String?
    // Conversation
    @Published var question = ""
    @Published var turns: [Turn] = []
    @Published var busy = false
    @Published var failure: String?
    // Conversation history: read from the Core's durable store, so past questions survive a restart (the logic is HistoryRunner in AtlasKit)
    @Published var history: LoadState<HistoryPage> = .idle
    @Published var historyQuery = ""
    @Published var historyScope = HistoryScope.active
    @Published var historyMessage: String?
    private var historyRequest: UUID?
    private let historyGeneration = ResultGeneration()
    @Published var selectedCitation: CitationView?
    private var evidenceRequest: UUID?
    @Published var evidence: LoadState<CitationInspection> = .idle
    // Activity and approvals
    @Published var activity: [ActivityItem] = []
    @Published var attention: [ActivityItem] = []
    @Published var notificationsOn = UserDefaults.standard.bool(forKey: AppModel.notifyKey)
    @Published var keptNotifications: [KeptNotification] = []  // kept by the Core across restarts (UC-L25)
    @Published var notificationCategories: [NotificationCategorySwitch] = []
    @Published var capabilities: LoadState<[CapabilityView]> = .idle  // what Atlas can do now, from the Core (UC-032)
    private var notified: Set<String> = []
    static let notifyKey = "atlas.notify"
    @Published var approval: ApprovalFlow?
    private var approvalPayload: [String: Any] = [:]  // the exact payload the Core asked approval for: it is what runs, never a rebuilt copy
    // Settings
    @Published var grants: [[String: Any]] = []
    @Published var indexLine = ""
    @Published private(set) var unreadableFiles: LoadState<UnreadableFileList> = .idle
    @Published private(set) var unreadableLocation: (id: String, text: String)?
    private var unreadableRequest: UUID?
    @Published var storage: StorageView?  // what Atlas keeps on this Mac, in plain words (UC-044, UC-L24); nil when the Core cannot say
    @Published var research = false
    @Published var devices: [DeviceRow] = []
    @Published var pairingInvite: String?
    @Published var pairingMessage: String?

    private var gate = SubmissionGate()
    private var tracker = PhaseTracker()
    private let stopSignal = StopSignal()  // the owner's Stop for the running question (QuestionRunner applies it at any timing)
    private let generation = ResultGeneration()  // MAC-20: results that come back after a withdrawal are discarded
    private var client: CoreClient?
    private let support = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Atlas")
    private var socket: String { support.appendingPathComponent("run/core.sock").path }
    static let completedKey = "atlas.getStartedCompleted"
    static let selectionKey = "atlas.selection"

    init() {
        selection = Sidebar.restored(UserDefaults.standard.string(forKey: Self.selectionKey), in: availability)
        Task { await retryLaunch() }
    }

    /// Opens the owner's identity in the Keychain, then starts the Core. Without an identity the Core is not started, onboarding cannot complete and no composer is shown; "Try again" comes back here.
    func retryLaunch() async {
        let resolved = LaunchState.resolveIdentity { try KeyStore.identity() }
        client = resolved.identity.map { CoreClient(socketPath: socket, signer: $0.signer, clientID: $0.id) }
        if let blocked = resolved.state {
            launch = blocked
            return
        }
        await startCoreThenRefresh()
    }

    /// What the app can really show: the Library appears once something is enabled to search. No domain is listed that has no surface yet.
    var availability: Availability { Availability(library: !scope.isEmpty, lifeAreas: (editsAvailable ? OwnDomain.allCases.map { $0.title } : []) + (financeServed ? [SourceNames.title("finance")] : []) + (healthServed ? [SourceNames.title("health")] : []) + (connectionsServed ? ["Connections"] : []) + (webServed ? ["Web"] : [])) }

    /// The source types the owner has enabled, in words and as Core names (what is in scope for a question).
    var scope: [String] { grants.compactMap { $0["source_type"] as? String } }
    var scopeLine: String {
        let names = scope.map { Catalogue.shared.sourceKinds[$0] ?? $0.capitalized }
        return names.isEmpty ? "No sources are enabled." : "Searching: " + names.joined(separator: ", ")
    }

    func select(_ destination: Destination) {
        selection = destination
        UserDefaults.standard.set(destination.restorationKey, forKey: Self.selectionKey)
    }

    // MARK: launch and consent

    func startCoreThenRefresh() async {
        launch = .startingCore
        let dataDir = support.appendingPathComponent("core").path, sock = socket
        do { try await Task.detached { try Launcher.shared.start(dataDir: dataDir, socket: sock) }.value } catch {
            if case .local(let text)? = error as? AtlasError { launch = LaunchState.from(launchError: text) } else { launch = .coreUnavailable(UnavailableReason.coreUnreachable.message) }
            return
        }
        launch = .ready
        await refreshConsent()
        await loadSettings()
        await loadHistory()
    }

    func refreshConsent() async {
        guard let client else { return }
        let token = generation.token()
        do {
            let state = try await Task.detached { try client.consent() }.value
            guard generation.isCurrent(token) else { return }
            let active = ((state["grants"] as? [[String: Any]]) ?? []).filter { ($0["revoked"] as? Bool) == false }
            grants = active
            needsGetStarted = GetStartedFlow.needsGetStarted(completedOnce: UserDefaults.standard.bool(forKey: Self.completedKey), activeGrants: active.count)
        } catch AtlasError.core(let code) where code == "unauthenticated" {
            // First run: the Core does not know this client yet. Enrol it as the owner client (accepted once, over the owner-only socket), then ask again.
            do { try await Task.detached { try client.enrolSelf(bootstrapCode: Launcher.bootstrapCode) }.value; Launcher.shared.forgetCode(); await refreshConsent() } catch { failure = (error as? AtlasError)?.message }
        } catch { launch = .coreUnavailable(UnavailableReason.coreUnreachable.message) }
    }

    /// The owner's first-run choice. Nothing chosen means no request to the Core and so no grant; the choice (even an empty one) is remembered so Get Started is not shown again.
    func complete(_ choice: GetStartedChoice) async {
        failure = nil
        if let sources = GetStartedFlow.request(for: choice) {
            guard let client else { return }
            do { _ = try await Task.detached { try client.enable(sources) }.value } catch { failure = (error as? AtlasError)?.message; return }
        }
        UserDefaults.standard.set(true, forKey: Self.completedKey)
        needsGetStarted = false
        await refreshConsent()
        await loadSettings()
    }

    // MARK: finance and turning sources on

    func loadFinance() async {
        guard let client else { return }
        finance = .loading
        do {
            let response = try await Task.detached { try client.financeSummary() }.value
            financeServed = true
            finance = FinanceOutcome.from(response)
        } catch AtlasError.core(let code) where code == "not_found" {
            financeServed = false
            finance = .unavailable(.notAvailableYet)
        } catch { finance = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    func loadHealth() async {
        guard let client else { return }
        health = .loading
        do {
            let response = try await Task.detached { try client.healthSummary() }.value
            healthServed = true
            health = HealthOutcome.from(response)
        } catch AtlasError.core(let code) where code == "not_found" {
            healthServed = false
            health = .unavailable(.notAvailableYet)
        } catch { health = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    func loadWeb() async {
        guard let client else { return }
        do {
            webHosts = WebOutcome.hosts(try await Task.detached { try client.webHosts() }.value)
            webServed = true
        } catch AtlasError.core(let code) where code == "not_found" {
            webServed = false
            webHosts = .idle
        } catch { webHosts = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    func addWebHost(_ host: String) async {
        guard let client else { return }
        webMessage = nil
        let name = host.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        do { _ = try await Task.detached { try client.addWebHost(name) }.value; await loadWeb() } catch AtlasError.core(let code) { webMessage = WebOutcome.message(forCoreCode: code) } catch { webMessage = Catalogue.shared.error("internal_error") }
    }

    func removeWebHost(_ host: String) async {
        guard let client else { return }
        do { _ = try await Task.detached { try client.removeWebHost(host) }.value; await loadWeb() } catch { webMessage = (error as? AtlasError)?.message }
    }

    /// Reads one page on an allowed site. The page is shown as untrusted text; it cannot add a site, change a setting or start anything.
    func readWebPage(_ address: String) async {
        guard let client else { return }
        webMessage = nil
        webPage = nil
        let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
        do { webPage = WebOutcome.page(try await Task.detached { try client.readWebPage(url) }.value) } catch AtlasError.core(let code) { webMessage = WebOutcome.message(forCoreCode: code) } catch { webMessage = Catalogue.shared.error("internal_error") }
    }

    func loadConnections() async {
        guard let client else { return }
        do {
            connections = ConnectionsOutcome.from(try await Task.detached { try client.connectors() }.value)
            connectionsServed = true
        } catch AtlasError.core(let code) where code == "not_found" {
            connectionsServed = false
            connections = .idle
        } catch { connections = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    /// Connect, check or disconnect one integration. The token goes only to the Core, which keeps it in the Keychain; it is never shown again.
    func connect(_ id: String, draft: ConnectDraft) async -> Bool {
        guard let client, draft.problem() == nil else { return false }
        connectionMessage = nil
        let fields = draft.fields
        do {
            let answer = try await Task.detached { try client.connect(connector: id, address: fields["address"] ?? "", token: fields["token"] ?? "") }.value
            await loadConnections()
            guard let view = ConnectionsOutcome.view(from: answer), view.isConnected else {
                connectionMessage = ConnectionsOutcome.problem(answer["problem"] as? String)
                return false
            }
            if case .needsAttention(let why) = view.state { connectionMessage = why }
            return true
        } catch { connectionMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"); return false }
    }

    func checkConnection(_ id: String) async {
        guard let client else { return }
        connectionMessage = nil
        do { _ = try await Task.detached { try client.check(connector: id) }.value; await loadConnections() } catch { connectionMessage = (error as? AtlasError)?.message }
    }

    func disconnect(_ id: String) async {
        guard let client else { return }
        connectionMessage = nil
        do { _ = try await Task.detached { try client.disconnect(connector: id) }.value; await loadConnections() } catch { connectionMessage = (error as? AtlasError)?.message }
    }

    /// Dictation into the composer. The session owns the state and reports each change, which is published here so the button and the message follow along.
    func toggleVoice() {
        voice.onChange = { [weak self] state in self?.voiceState = state }
        voice.toggle()
    }

    /// The highlights are an ordinary question the Core started: wait for it like any answer and show it with its checks and citations. If the model is not available, say so.
    func loadHighlights(_ taskID: String) async {
        guard let client else { return }
        highlights = nil
        highlightsNote = "Writing your summary."
        do {
            while true {
                let state = try await Task.detached { try client.state(taskID) }.value
                let phase = TaskPhase.from(coreState: state)
                if phase.isTerminal || phase == .unknown { break }
                try await Task.sleep(nanoseconds: 500_000_000)
            }
            highlights = AnswerView(try await Task.detached { try client.answer(taskID) }.value)
            highlightsNote = nil
        } catch { highlightsNote = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    /// Reads an answer aloud with the Mac's own voice; pressing again stops it.
    func readAloud(_ answer: AnswerView) {
        aloud.onChange = { [weak self] state in self?.reading = state == .speaking }
        aloud.toggle(AloudText.from(answer))
    }

    func runReview() async {
        guard let client else { return }
        review = .loading
        do {
            review = ReviewOutcome.from(try await Task.detached { try client.review() }.value)
        } catch AtlasError.core(let code) where code == "not_found" { review = .unavailable(.notAvailableYet)
        } catch { review = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    func loadUpdates() async {
        guard let client else { return }
        do {
            updates = UpdateOutcome.status(try await Task.detached { try client.updateStatus() }.value)
        } catch AtlasError.core(let code) where code == "not_found" {
            updates = .idle  // the Core does not manage its own install: the section stays hidden
        } catch { updates = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    func installUpdate(from folder: String) async {
        guard let client else { return }
        updateMessage = nil
        do {
            let response = try await Task.detached { try client.installUpdate(folder: folder) }.value
            updateMessage = UpdateOutcome.result(response).message
            await loadUpdates()
        } catch { updateMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    /// Backups (UC-L15): the Core holds the destination, schedule and retention; this only asks and shows its answer in words.
    func loadBackups() async {
        guard let client else { return }
        do {
            backups = BackupOutcome.status(try await Task.detached { try client.backupStatus() }.value)
        } catch AtlasError.core(let code) where code == "not_found" {
            backups = .idle  // the Core has no backup engine: the section stays hidden
        } catch { backups = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    func setBackup(_ settings: [String: Any]) async {
        guard let client else { return }
        backupMessage = nil
        do {
            let response = try await Task.detached { try client.setBackup(settings) }.value
            backupMessage = BackupOutcome.settingsMessage(response)
            backups = BackupOutcome.status(response)
        } catch { backupMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    func backUpNow(verifyOnly: Bool = false) async {
        guard let client else { return }
        backupMessage = nil
        do {
            let response = try await Task.detached { try verifyOnly ? client.verifyBackupNow() : client.backupNow() }.value
            backups = BackupOutcome.status(response)
            if case .loaded(let view) = backups { backupMessage = view.lastLine }
        } catch { backupMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    func rollBackUpdate() async {
        guard let client else { return }
        updateMessage = nil
        do {
            let response = try await Task.detached { try client.rollbackUpdate() }.value
            updateMessage = UpdateOutcome.result(response).message
            await loadUpdates()
        } catch { updateMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    /// Sources the owner could still turn on, from what the Core offers; each is a deliberate step and nothing is preselected.
    func enable(sourceType: String) async {
        guard let client else { return }
        failure = nil
        do { _ = try await Task.detached { try client.enable([sourceType]) }.value } catch { failure = (error as? AtlasError)?.message; return }
        await refreshConsent()
        await loadSettings()
        if sourceType == "finance" { await loadFinance() }
        if sourceType == "health" { await loadHealth() }
    }

    // MARK: own records

    func previewBulk(_ domain: OwnDomain, kind: BulkKind, selected: Set<String>, change: [String: String]) async throws -> BulkPreview {
        guard let client else { throw AtlasError.local(UnavailableReason.coreUnreachable.message) }
        let raw = try await Task.detached { try client.bulkPreview(domain: domain, kind: kind, ids: selected.sorted(), change: change) }.value
        guard let preview = BulkPreview.from(raw), preview.matches(domain: domain, kind: kind, selected: selected) else {
            throw AtlasError.local("Atlas received a preview for a different selection. Refresh and try again.")
        }
        return preview
    }

    func executeBulk(_ preview: BulkPreview) async throws -> (text: String, failedIDs: [String]) {
        guard let client else { throw AtlasError.local(UnavailableReason.coreUnreachable.message) }
        let raw = try await Task.detached { try client.bulkExecute(preview) }.value
        let summary = BulkChange.summary(raw, domain: preview.domain)
        if let id = summary.bulkID {
            bulkUndoIDs[preview.domain] = id
            bulkUndoMessages[preview.domain] = nil
        }
        await loadRecords(preview.domain)
        await loadAttention()
        return (summary.text, summary.failedIDs)
    }

    func undoBulk(_ domain: OwnDomain) async {
        guard let client, let id = bulkUndoIDs[domain], bulkUndoInProgress.insert(domain).inserted else { return }
        defer { bulkUndoInProgress.remove(domain) }
        do {
            let raw = try await Task.detached { try client.bulkUndo(bulkID: id) }.value
            guard bulkUndoIDs[domain] == id else { return }
            bulkUndoMessages[domain] = BulkChange.undoSummary(raw, domain: domain)
            if raw["status"] as? String == "done" || ["already_undone", "unknown_bulk"].contains(raw["code"] as? String ?? "") {
                bulkUndoIDs[domain] = nil
            }
            await loadRecords(domain)
            await loadAttention()
        } catch {
            guard bulkUndoIDs[domain] == id else { return }
            bulkUndoMessages[domain] = "Atlas could not confirm the undo. Try again to check the same change."
        }
    }

    func loadRecords(_ domain: OwnDomain) async {
        guard let client else { return }
        ownRecords[domain] = .loading
        let name = domain.rawValue
        do {
            let response = try await Task.detached { try client.records(name) }.value
            editsAvailable = true
            ownRecords[domain] = RecordsOutcome.from(response)
        } catch AtlasError.core(let code) where code == "not_found" {
            editsAvailable = false
            ownRecords[domain] = .unavailable(.notAvailableYet)
        } catch { ownRecords[domain] = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
    }

    /// Does this Core serve the owner's own records at all? Decides whether the Calendar, Contacts and Notes areas are listed.
    func probeOwnRecords() async {
        guard let client else { return }
        editsAvailable = (try? await Task.detached { try client.records("notes") }.value) != nil
    }

    func add(_ draft: RecordDraft) async -> Bool {
        guard let client, let payload = draft.createPayload(id: RecordIdentity.make(domain: draft.domain), now: Date()) else { return false }
        let action = draft.domain.createAction
        do {
            let outcome = try await Task.detached { try client.act(action, payload: payload) }.value
            guard (outcome["status"] as? String) == "done" else { failure = ActionRefusal.message(outcome, fallback: "Atlas could not add that."); return false }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Added “\(draft.title)”."
            undoFailure = nil
            await loadRecords(draft.domain)
            await loadAttention()
            return true
        } catch { failure = (error as? AtlasError)?.message; return false }
    }

    func archive(_ record: OwnRecord, in domain: OwnDomain) async {
        guard let client else { return }
        let action = domain.archiveAction, payload: [String: Any] = ["id": record.id, "expected_version": record.version]
        do {
            let outcome = try await Task.detached { try client.act(action, payload: payload) }.value
            guard (outcome["status"] as? String) == "done" else { failure = ActionRefusal.message(outcome, fallback: "Atlas could not remove that."); return }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Removed “\(record.title)”."
            undoFailure = nil
            await loadRecords(domain)
            await loadAttention()
        } catch { failure = (error as? AtlasError)?.message }
    }

    func undoLast(domain: OwnDomain) async {
        guard let client, let id = undoActionID else { return }
        do {
            let outcome = try await Task.detached { try client.undo(actionID: id) }.value
            guard UndoConfirmation.isConfirmed(outcome) else {
                undoFailure = UndoConfirmation.failureMessage(outcome)
                if !UndoConfirmation.isRetryable(outcome) { undoActionID = nil }  // the Core will refuse it again: no Undo that cannot work
                return
            }
            undoActionID = nil
            undoLabel = nil
            undoFailure = nil
            await loadRecords(domain)
            await loadAttention()
        } catch {
            undoFailure = UndoConfirmation.failureMessage(nil)  // no answer: the handle is kept so the owner can retry
        }
    }

    func dismissUndo() { undoLabel = nil; undoActionID = nil; undoFailure = nil }

    // MARK: library

    func searchLibrary() async {
        let text = libraryQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client, !text.isEmpty else { library = .idle; return }
        guard !scope.isEmpty else { library = .denied("Atlas is not allowed to search that. Turn on a source in Settings."); return }
        library = .loading
        libraryFilter = nil
        let sources = scope
        await Guarded.run(  // access changed while it ran: neither the result nor an error is shown (MAC-20)
            generation,
            work: { try await Task.detached { try client.librarySearch(text, scope: sources) }.value },
            deliver: { response in library = Withdrawal.library(LibraryOutcome.from(response), withdrawn: Set(sources).subtracting(scope)) },
            failed: { error in library = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) },
            stale: { library = .failed(Withdrawal.staleNotice) }
        )
    }

    // MARK: conversation

    func calculate(_ expression: String) async throws -> Calculation {
        guard let client else { throw AtlasError.local("Atlas Core is unavailable.") }
        return try await Task.detached { try client.calculate(expression) }.value
    }

    func ask() async {
        let text = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client, !text.isEmpty, !scope.isEmpty, gate.begin() else { return }  // a second submission while one runs is ignored here, not just by the button
        busy = true; failure = nil; closeEvidence()
        tracker = PhaseTracker()
        let turn = Turn(question: text, answer: nil, phase: .received, failure: nil, taskID: nil)
        turns.append(turn)
        func turnIndex() -> Int? { turns.firstIndex { $0.id == turn.id } }
        let sources = scope
        defer { busy = false; gate.end() }
        // The flow lives in AtlasKit (QuestionRunner) so its every Stop timing is tested: a cancelled, expired or failed task ends with its own
        // phase and its answer is never fetched, so Stop shows Cancelled, never Failed. Guarded drops a result or an error that returns after the
        // owner changed access while it ran (MAC-20), even if the same source was turned on again since.
        await Guarded.run(
            generation,
            work: {
                try await QuestionRunner.runWithFallback(
                    client: client, question: text, scope: sources, stop: stopSignal,
                    onID: { id in
                        if let index = turnIndex() { turns[index].taskID = id; question = "" }
                    },
                    onState: { state in
                        if let index = turnIndex(), let phase = tracker.update(coreState: state) { turns[index].phase = phase }
                    },
                    onStopFailed: { failure = "Atlas could not stop this task yet." }
                )
            },
            deliver: { result in
                guard let index = turnIndex() else { return }
                switch result.outcome {
                case .answered(let phase, let raw):
                    turns[index].ending = result.ending
                    let view = AnswerView(raw)
                    if Withdrawal.hides(view, withdrawn: Set(sources).subtracting(scope)) {
                        turns[index].failure = Withdrawal.removedNotice  // a source it cites was turned off while it ran
                    } else {
                        turns[index].answer = view
                    }
                    record(task: text, phase: turns[index].phase ?? phase, id: turns[index].taskID ?? turns[index].id.uuidString)
                case .ended(let phase):
                    turns[index].phase = phase
                    turns[index].ending = result.ending  // Stop shows Cancelled and running out of time shows Expired, each with its own words
                    if let found = result.found, Set(sources).isSubset(of: Set(scope)) { turns[index].found = found }  // never shown once a source it searched was turned off
                    record(task: text, phase: phase, id: turns[index].taskID ?? turns[index].id.uuidString)
                }
            },
            failed: { error in
                guard let index = turnIndex() else { return }
                let message = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
                turns[index].failure = message
                turns[index].phase = .failed
                failure = message  // the question stays in the composer so nothing typed is lost
                record(task: text, phase: .failed, id: turns[index].id.uuidString)
            },
            stale: {
                guard let index = turnIndex() else { return }
                turns[index].failure = Withdrawal.staleNotice
                record(task: text, phase: turns[index].phase ?? .failed, id: turns[index].taskID ?? turns[index].id.uuidString)
            }
        )
        await loadHistory()  // the question just asked is now in the Core's history
    }

    // MARK: conversation history

    func loadHistory() async {
        guard let client else { return }
        let request = UUID()
        historyRequest = request
        history = .loading
        let result = await HistoryRunner.load(client: client, query: historyQuery, scope: historyScope)
        if historyRequest == request { history = result }
    }

    func changeHistory(_ entry: HistoryEntry, _ change: HistoryChange) async {
        guard let client, case .loaded(let page) = history else { return }
        historyMessage = nil
        let token = historyGeneration.token()
        do {
            if change == .delete {
                try await HistoryRunner.delete(client: client, entry: entry)
                historyGeneration.advance()
                turns.removeAll { $0.taskID == entry.id }
                activity.removeAll { $0.kind == .task && $0.id == entry.id }
                closeEvidence()
                await loadHistory()
                return
            }
            _ = try await HistoryRunner.change(client: client, entry: entry, change: change, page: page, scope: historyScope)
            if historyGeneration.isCurrent(token) { await loadHistory() }
        } catch {
            historyMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
        }
    }

    func openHistory(_ entry: HistoryEntry) async {
        guard let client else { return }
        if entry.answer == .pending {
            await resumeHistory(entry, client: client)
            return
        }
        let token = generation.token()
        let historyToken = historyGeneration.token()
        let result = await HistoryRunner.open(client: client, entry: entry)
        guard generation.isCurrent(token), historyGeneration.isCurrent(historyToken) else { return }
        switch result {
        case .answer(let view):
            turns.append(Turn(question: entry.question, answer: view, phase: TaskPhase.from(coreState: entry.state), failure: nil, taskID: entry.id))
        case .notice(let text):
            turns.append(Turn(question: entry.question, answer: nil, phase: nil, failure: nil, taskID: entry.id, note: text))
        }
    }

    private func resumeHistory(_ entry: HistoryEntry, client: CoreClient) async {
        guard gate.begin() else { return }
        busy = true
        failure = nil
        closeEvidence()
        defer { busy = false; gate.end() }

        let token = generation.token()
        let historyToken = historyGeneration.token()
        let turn = Turn(question: entry.question, answer: nil, phase: TaskPhase.from(coreState: entry.state), failure: nil, taskID: entry.id)
        if let existing = turns.firstIndex(where: { $0.taskID == entry.id }) {
            turns[existing] = turn
        } else {
            turns.append(turn)
        }
        func index() -> Int? { turns.firstIndex { $0.id == turn.id } }
        func isCurrent() -> Bool { generation.isCurrent(token) && historyGeneration.isCurrent(historyToken) }

        do {
            let result = try await QuestionRunner.resume(client: client, id: entry.id, stop: stopSignal) { state in
                if isCurrent(), let i = index() { turns[i].phase = TaskPhase.from(coreState: state) }
            }
            if isCurrent(), let i = index() {
                switch result {
                case .answered(let phase, let raw):
                    turns[i].phase = phase
                    if (raw["limitations"] as? [String] ?? []).contains("answer_withheld") {
                        turns[i].note = Withdrawal.removedNotice
                    } else {
                        turns[i].answer = AnswerView(raw)
                    }
                case .ended(let phase):
                    turns[i].phase = phase
                }
            }
        } catch {
            if isCurrent(), let i = index() {
                turns[i].phase = nil
                turns[i].note = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
            }
        }
        if !isCurrent(), let i = index() {
            turns[i].phase = nil
            turns[i].note = Withdrawal.staleNotice
        }
        await loadHistory()
    }

    private func record(task text: String, phase: TaskPhase, id: String) {
        activity.append(ActivityItem(id: id, kind: .task, title: text, detail: phase.label, date: Date(), needsAttention: phase == .failed || phase == .completedWithLimitations))
    }

    func cancel() async {
        guard let client, busy else { return }
        do { try await QuestionRunner.stop(client: client, signal: stopSignal) }  // before the ID is known, run() applies it when the ID arrives
        catch { failure = "Atlas could not stop this task yet." }
    }

    func showEvidence(turn: Turn, citation: CitationView) async {
        guard let client, let id = turn.taskID else { return }
        let request = UUID()
        evidenceRequest = request
        selectedCitation = citation
        evidence = .loading
        let access = generation.token()
        let inspection = await CitationInspector.load(client: client, taskID: id, index: citation.id)
        guard evidenceRequest == request else { return }
        guard generation.isCurrent(access) else { closeEvidence(); return }
        evidence = inspection
    }

    func closeEvidence() {
        evidenceRequest = nil
        selectedCitation = nil
        evidence = .idle
    }

    // MARK: approvals (exact action, exact payload; the owner decides)

    /// Propose a typed action as the owner. If it needs approval the sheet shows the exact payload; nothing runs until the owner approves.
    func propose(action: String, payload: [String: Any]) async {
        guard let client else { return }
        do {
            let outcome = try await Task.detached { try client.act(action, payload: payload) }.value
            guard (outcome["status"] as? String) == "needs_approval", let approvalID = outcome["approval_id"] as? String, let category = outcome["category"] as? Int,
                  let exact = outcome["exact_payload"] as? [String: Any], let summary = ApprovalDescriber.describe(approvalID: approvalID, action: action, payload: exact, category: category) else {
                if (outcome["status"] as? String) == "done" { activity.append(ActivityItem(id: UUID().uuidString, kind: .action, title: action, detail: "Done", date: Date())) }
                return
            }
            approvalPayload = exact
            approval = ApprovalFlow(summary: summary, expiresAt: Date().addingTimeInterval(540))
            activity.append(ActivityItem(id: "approval-" + approvalID, kind: .decision, title: summary.title, detail: "Waiting for your approval", date: Date(), needsAttention: true))
        } catch { failure = (error as? AtlasError)?.message }
    }

    /// UC-L12, from the Connections screen: propose one connector action that asks first. The approval sheet shows the exact payload the Core returned;
    /// nothing runs until the owner approves. Returns whether the proposal reached the Core (so the details form can close).
    func proposeConnector(_ draft: ConnectorActionDraft) async -> Bool {
        guard let client else { return false }
        connectionMessage = nil
        do {
            switch try await ProposalRunner.propose(client: client, draft: draft) {
            case .needsApproval(let flow, let exact):
                approvalPayload = exact
                approval = flow
                activity.append(ActivityItem(id: "approval-" + flow.summary.approvalID, kind: .decision, title: flow.summary.title, detail: "Waiting for your approval", date: Date(), needsAttention: true))
                return true
            case .done:
                activity.append(ActivityItem(id: UUID().uuidString, kind: .action, title: draft.change.title, detail: "Done", date: Date()))
                return true
            case .refused(let why):
                connectionMessage = why
                return false
            }
        } catch { connectionMessage = (error as? AtlasError)?.message; return false }
    }

    /// The owner edited the details after the preview: the approval no longer applies.
    func connectorDetailsChanged(_ draft: ConnectorActionDraft) {
        guard var flow = approval, flow.summary.action == draft.action else { return }
        ProposalRunner.detailsChanged(&flow, to: draft)
        approval = flow
    }

    func approveCurrent(_ approvalID: String) async {
        guard let client, var flow = approval, flow.summary.approvalID == approvalID else { return }
        let exactPayload = approvalPayload
        let now = Date()
        var submitting = flow
        guard submitting.approved(now: now) else { return }
        approval = submitting
        await ProposalRunner.approve(client: client, flow: &flow, exactPayload: exactPayload, now: now) {
            self.approval == submitting
        }
        if approval == submitting { approval = flow }
    }

    func declineCurrent(_ approvalID: String) {
        guard var flow = approval, flow.summary.approvalID == approvalID else { return }
        flow.declined()
        approval = flow
    }
    func dismissApproval() { approval = nil }

    // MARK: governed memory

    func loadMemories(query: String) async {
        guard let client else { return }
        let request = UUID()
        memoryRequest = request
        memories = .loading
        memoryAudit = []
        do {
            let items = try await MemoryRunner.load(client: client, query: query)
            guard memoryRequest == request else { return }
            memories = items
        } catch {
            if memoryRequest == request { memories = .failed(MemoryOutcome.errorMessage(error)) }
            return
        }
        do {
            let audit = try await MemoryRunner.deletions(client: client)
            if memoryRequest == request { memoryAudit = audit }
        } catch {
            if memoryRequest == request { memoryAudit = ["The deletion history is unavailable."] }
        }
    }

    func changeMemory(_ change: MemoryChange, query: String) async -> Bool {
        guard let client, !savingMemory else { return false }
        savingMemory = true
        memoryMessage = nil
        defer { savingMemory = false }
        do {
            memoryMessage = try await MemoryRunner.apply(client: client, change: change)
            await loadMemories(query: query)
            return true
        } catch {
            if case .delete = change { await loadMemories(query: query) }
            memoryMessage = MemoryOutcome.errorMessage(error)
            return false
        }
    }

    // MARK: settings

    func loadLatestBriefing() async {
        guard let client else {
            latestBriefing = .unavailable(.coreUnreachable)
            return
        }
        let request = UUID()
        briefingRequest = request
        latestBriefing = .loading
        do {
            let briefing = try await Task.detached { try client.latestBriefing() }.value
            guard !Task.isCancelled, briefingRequest == request, self.client === client else { return }
            latestBriefing = briefing.map { .loaded($0) } ?? .empty
        } catch {
            guard !Task.isCancelled, briefingRequest == request, self.client === client else { return }
            latestBriefing = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    func clearLatestBriefing() {
        briefingRequest = nil
        latestBriefing = .idle
    }

    func loadChangesPage(after cursor: String? = nil, acknowledging page: ChangePage? = nil) async {
        guard let client else {
            changesPage = .unavailable(.coreUnreachable)
            return
        }
        let request = UUID()
        changesRequest = request
        changesMessage = nil
        changesPage = .loading
        do {
            if let page {
                _ = try await Task.detached { try client.acknowledgeChanges(page) }.value
                guard !Task.isCancelled, changesRequest == request, self.client === client else { return }
                changesMessage = "Marked the report as seen."
            }
            let result = try await Task.detached { try client.changesPage(after: cursor) }.value
            guard !Task.isCancelled, changesRequest == request, self.client === client else { return }
            changesPage = .loaded(result)
        } catch {
            guard !Task.isCancelled, changesRequest == request, self.client === client else { return }
            if case AtlasError.core("conflict") = error {
                changesPage = .failed("The report changed. Start again to review the latest report.")
            } else {
                changesPage = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
            }
        }
    }

    func loadUnreadableFiles() async {
        clearUnreadableFiles()
        guard let client else {
            unreadableFiles = .unavailable(.coreUnreachable)
            return
        }
        let request = UUID()
        unreadableRequest = request
        unreadableFiles = .loading
        do {
            let listing = try await Task.detached { try client.unreadableFiles() }.value
            guard !Task.isCancelled, unreadableRequest == request, self.client === client else { return }
            unreadableFiles = .loaded(listing)
        } catch {
            guard !Task.isCancelled, unreadableRequest == request, self.client === client else { return }
            unreadableFiles = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    func identifyUnreadableFile(_ item: UnreadableFileRow) async {
        guard let client, case .loaded(let listing) = unreadableFiles, listing.files.contains(where: { $0.id == item.id }) else { return }
        let request = UUID()
        unreadableRequest = request
        let id = item.id
        unreadableLocation = (id, "Finding this file…")
        do {
            let location = try await Task.detached { try client.identifyUnreadableFile(id) }.value
            guard !Task.isCancelled, unreadableRequest == request, self.client === client else { return }
            unreadableLocation = (id, location == "." ? "Designated Documents folder" : location)
        } catch {
            guard !Task.isCancelled, unreadableRequest == request, self.client === client else { return }
            unreadableLocation = (id, "Atlas can no longer identify this item. Refresh the list.")
        }
    }

    func clearUnreadableFiles() {
        unreadableRequest = nil
        unreadableLocation = nil
        unreadableFiles = .idle
    }

    func clearChangesPage() {
        changesRequest = nil
        changesPage = .idle
        changesMessage = nil
    }

    func loadBriefingSchedule() async {
        guard !savingBriefingSchedule else { return }
        guard let client else {
            briefingSchedule = .unavailable(.coreUnreachable)
            return
        }
        briefingSchedule = .loading
        do {
            let status = try await Task.detached { try client.briefingSchedule() }.value
            guard !Task.isCancelled, self.client === client else { return }
            briefingSchedule = .loaded(status)
        } catch {
            guard !Task.isCancelled, self.client === client else { return }
            briefingSchedule = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    func setBriefingSchedule(_ schedule: BriefingSchedule?) async {
        guard let client, !savingBriefingSchedule else { return }
        savingBriefingSchedule = true
        briefingScheduleMessage = nil
        defer { savingBriefingSchedule = false }
        do {
            let status = try await Task.detached { try client.setBriefingSchedule(schedule) }.value
            guard self.client === client else { return }
            briefingSchedule = .loaded(status)
            briefingScheduleMessage = schedule == nil ? "Scheduled briefings are off." : "Briefing schedule saved."
        } catch {
            guard self.client === client else { return }
            briefingScheduleMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
        }
    }

    func loadSourceWatchers() async {
        guard let client else {
            sourceWatchers = .unavailable(.coreUnreachable)
            return
        }
        let request = UUID()
        watcherRequest = request
        sourceWatchers = .loading
        do {
            let watchers = try await Task.detached { try client.sourceWatchers() }.value
            guard !Task.isCancelled, watcherRequest == request, self.client === client else { return }
            sourceWatchers = watchers.isEmpty ? .empty : .loaded(watchers)
        } catch {
            guard !Task.isCancelled, watcherRequest == request, self.client === client else { return }
            sourceWatchers = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    func updateSourceWatcher(_ watcher: SourceWatcher, change: SourceWatcherChange) async {
        guard let client, !savingWatcher else { return }
        savingWatcher = true
        watcherMessage = nil
        let request = UUID()
        watcherRequest = request
        defer { savingWatcher = false }
        do {
            let watchers = try await Task.detached { try client.updateSourceWatcher(watcher.id, change: change) }.value
            guard watcherRequest == request, self.client === client else { return }
            sourceWatchers = .loaded(watchers)
            watcherMessage = "Watcher settings saved."
        } catch {
            guard watcherRequest == request, self.client === client else { return }
            watcherMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
            await loadSourceWatchers()
        }
    }

    func loadSettings() async {
        guard let client else { return }
        let token = generation.token()
        do {
            let state = try await Task.detached { try client.consent() }.value
            guard generation.isCurrent(token) else { return }
            grants = (state["grants"] as? [[String: Any]] ?? []).filter { ($0["revoked"] as? Bool) == false }
            let enabled = Set(grants.compactMap { $0["source_type"] as? String })
            offeredSources = (state["sources"] as? [[String: Any]] ?? []).compactMap { $0["source_type"] as? String }.filter { !enabled.contains($0) }
            let status = try await Task.detached { try client.indexStatus() }.value
            research = (try await Task.detached { try client.mode() }.value) == "research"
            indexLine = IndexStatusLine.text(status)  // plain words, never the state's code; says when the disk is nearly full (S4-X05)
            await loadDevices()
            await loadAttention()
            await loadStorage()
            await loadKeptNotifications()
            await loadCapabilities()
            await probeOwnRecords()
            await loadFinance()
            await loadHealth()
            await loadConnections()
            await loadWeb()
            await loadUpdates()
            await loadBackups()
        } catch { failure = (error as? AtlasError)?.message }
    }

    /// What needs the owner's attention, from the Core (computed by code from the owner's own records). If the Core has none or cannot say, the group stays hidden.
    func loadAttention() async {
        guard let client else { return }
        let raw = (try? await Task.detached { try client.attention() }.value) ?? []
        attention = raw.compactMap { ActivityItem.fromAttention($0, now: Date()) }
        await deliverNotifications()
    }

    /// The storage view: AtlasKit turns the Core's report into words; this only fetches it. When the Core cannot say, the section stays hidden.
    func loadStorage() async {
        guard let client else { return }
        let raw = try? await Task.detached { try client.storage() }.value
        storage = raw.flatMap { StorageSummary.view($0) }
    }

    /// The Core's kept notifications and category switches. A Core that does not keep them leaves both empty.
    func loadKeptNotifications() async { await applyNotifications { try $0.notifications() } }
    func dismissNotification(_ id: String) async { await applyNotifications { try $0.dismissNotification(id) } }
    func readNotification(_ id: String) async { await applyNotifications { try $0.readNotification(id) } }
    func setNotificationCategory(_ category: String, on: Bool) async { await applyNotifications { try $0.setNotificationCategory(category, on: on) } }

    private func applyNotifications(_ call: @escaping @Sendable (CoreClient) throws -> [String: Any]) async {
        guard let client else { return }
        let raw = try? await Task.detached(operation: { try call(client) }).value
        guard let raw, let parsed = KeptNotifications.from(raw) else { return }
        keptNotifications = parsed.items
        notificationCategories = parsed.categories
    }

    /// What Atlas can do now, as the Core computes it; nothing is assumed when the Core cannot say.
    func loadCapabilities() async {
        guard let client else { return }
        do { capabilities = Capabilities.from(try await Task.detached { try client.capabilities() }.value) } catch { capabilities = .unavailable(.unknownState) }
    }

    /// Opt-in: the owner turns it on in Settings, and macOS asks once. Off by default; nothing is preselected.
    func setNotifications(_ on: Bool) async {
        if on {
            let granted = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert])) ?? false
            notificationsOn = granted
            if !granted { failure = "Notifications are off in macOS. You can allow them in System Settings." }
        } else { notificationsOn = false }
        UserDefaults.standard.set(notificationsOn, forKey: Self.notifyKey)
        await deliverNotifications()
    }

    /// Content-free notifications for items that need attention, once each.
    private func deliverNotifications() async {
        let plans = NotificationPlanner.plans(for: attention, alreadyNotified: notified, enabled: notificationsOn)
        for plan in plans {
            notified.insert(plan.id)
            let content = UNMutableNotificationContent()
            content.title = plan.title
            content.body = plan.body
            try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: plan.id, content: content, trigger: nil))
        }
    }

    /// Opens a pairing offer on the Core and builds the invite a phone reads. The address is where the owner's phone reaches this Mac (a private network name or a relay they run); it is remembered for next time.
    func showPairingInvite(address: String) async {
        guard let client else { return }
        UserDefaults.standard.set(address, forKey: "atlas.phoneAddress")
        pairingMessage = nil
        do {
            let offer = try await Task.detached { try client.openPairingOffer() }.value
            guard let invite = PairingInvite.make(offer: offer, address: address) else {
                pairingInvite = nil
                pairingMessage = "Enter the address your phone will use to reach this Mac. It starts with https, or http for your own home network."
                return
            }
            pairingInvite = invite.text
            pairingMessage = "The code works once and for five minutes."
        } catch { pairingMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    func loadDevices() async {
        guard let client else { return }
        let rows = (try? await Task.detached { try client.devices() }.value) ?? []
        devices = rows.map { DeviceRow(id: $0["device_id"] as? String ?? "", label: ($0["label"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Unnamed device", revoked: !($0["revoked_at"] is NSNull) && $0["revoked_at"] != nil) }
    }

    func revoke(device: DeviceRow) async {
        guard let client else { return }
        do { _ = try await Task.detached { try client.revokeDevice(device.id) }.value; await loadDevices() } catch { failure = (error as? AtlasError)?.message }
    }

    /// Research mode lets Atlas use the larger, slower model for harder questions. Only the owner chooses it; it switches off again when Atlas restarts.
    func setResearch(_ on: Bool) async {
        guard let client else { return }
        do { research = (try await Task.detached { try client.setMode(on ? "research" : "default") }.value) == "research" } catch { failure = (error as? AtlasError)?.message }
    }

    func withdraw(_ grantID: String) async {
        guard let client else { return }
        do {
            let state = try await Task.detached { try client.withdraw(grantID: grantID) }.value
            applyWithdrawal(grantID, state: state)
            await loadSettings()
        } catch { failure = (error as? AtlasError)?.message }
    }

    private func applyWithdrawal(_ grantID: String, state: [String: Any]) {
        let before = Set(scope)
        let active = Set(((state["grants"] as? [[String: Any]]) ?? []).compactMap { grant in
            (grant["revoked"] as? Bool) == false ? grant["grant_id"] as? String : nil
        })
        // Apply the successful response immediately. A response from an overlapping
        // withdrawal may be older, so it can only remove local grants.
        generation.advance()
        grants.removeAll { grant in
            guard let id = grant["grant_id"] as? String else { return true }
            return id == grantID || !active.contains(id)
        }

        let withdrawn = before.subtracting(scope)
        library = Withdrawal.library(library, withdrawn: withdrawn)
        memoryRequest = nil
        memories = .idle
        memoryAudit = []
        clearLatestBriefing()
        clearChangesPage()
        clearUnreadableFiles()
        watcherRequest = nil
        sourceWatchers = .idle
        watcherMessage = nil
        closeEvidence()
        for index in turns.indices {
            if let answer = turns[index].answer, Withdrawal.hides(answer, withdrawn: withdrawn) {
                turns[index].answer = nil
                turns[index].failure = Withdrawal.removedNotice
            }
            if let found = turns[index].found, Withdrawal.hides(found, withdrawn: withdrawn) {
                turns[index].found = nil
                turns[index].failure = Withdrawal.removedNotice
            }
        }
    }
}

#if DEBUG
/// UI-test diagnostics only (ATLAS_UI_TEST_PROBE): the onboarding paragraph the audit flags, alone in a plain window with the system's own
/// background and text colour, so the audit result can be compared with the real first-run screen in the same hosted job.
struct UITestProbeView: View {
    /// ATLAS_UI_TEST_PROBE_VARIANT adds the real first-run screen's modifiers one at a time (architect review 6095905696: bisect the Dark-only
    /// difference): plain, primary (.foregroundStyle(.primary)), fixed (.fixedSize), container (an accessibility container with a label and
    /// identifier), theme (Atlas's background), all (every one of them); intro is "all" with the real screen's large introduction style
    /// (TextStyle.intro), so the same job shows whether the style alone changes the audit's result on the probe.
    private let variant = ProcessInfo.processInfo.environment["ATLAS_UI_TEST_PROBE_VARIANT"] ?? "plain"
    @Environment(\.colorScheme) private var scheme

    private func has(_ name: String) -> Bool { variant == name || variant == "all" || variant == "intro" }

    var body: some View {
        let plain = Text("Atlas answers from your own documents and mail, on this Mac. Nothing leaves your computer.")
        let text = variant == "intro" ? plain.font(TextStyle.intro) : plain
        let styled = Group {
            if has("primary") { text.foregroundStyle(.primary) } else { text }
        }
        let sized = Group {
            if has("fixed") { styled.fixedSize(horizontal: false, vertical: true) } else { styled }
        }
        let stack = VStack(alignment: .leading, spacing: 12) { sized }.padding(40).frame(maxWidth: .infinity, maxHeight: .infinity)
        let contained = Group {
            if has("container") {
                stack.accessibilityElement(children: .contain).accessibilityLabel("Welcome to Atlas. Choose what Atlas may read.").accessibilityIdentifier("probe-container")
            } else {
                stack
            }
        }
        return Group {
            if has("theme") { contained.background(Theme(scheme).background) } else { contained }
        }
    }
}
#endif
