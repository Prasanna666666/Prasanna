import AppKit
import AtlasKit
import Combine
import CryptoKit
import Darwin
import Security
import SwiftUI
import UserNotifications

/// The app owns the Core it starts. Quit, logout and shutdown stop it. Closing the last window also quits by default; an explicit host preference keeps it running without a window.
/// If the app crashes instead, the Core stops by itself (it watches its parent) and the next launch reaps anything left behind (`CoreLauncher.reapLeftovers`).
final class AppDelegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    /// Test-scoped appearance: only the UI tests set ATLAS_UI_TEST_APPEARANCE, so the accessibility audit can run in a known, verified
    /// Light or Dark appearance. Without it the app follows the system, as always.
    func applicationWillFinishLaunching(_ notification: Notification) {
        UNUserNotificationCenter.current().delegate = self
        #if DEBUG  // the UI tests run a Debug build; a release build carries no test seam at all
        switch ProcessInfo.processInfo.environment["ATLAS_UI_TEST_APPEARANCE"] {
        case "Dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        case "Light": NSApp.appearance = NSAppearance(named: .aqua)
        default: break
        }
        let statePath = ProcessInfo.processInfo.environment["ATLAS_UI_TEST_STATE_FILE"]
        // UI-test diagnostics only (architect review 6094872675, MAC-08 option iii): the app's own record of whether it is active and which
        // window is key, written to the file the test names, so an accessibility tree that reports the window as Disabled can be explained.
        let names: [Notification.Name] = [NSApplication.didBecomeActiveNotification, NSApplication.didResignActiveNotification, NSWindow.didBecomeKeyNotification, NSWindow.didResignKeyNotification, NSWindow.didBecomeMainNotification, NSWindow.didChangeOcclusionStateNotification]
        if let statePath {
            for name in names {
                stateObservers.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { _ in MainActor.assumeIsolated { Self.recordState(name.rawValue, to: statePath) } })
            }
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
                    if let statePath { Self.recordState("made-key", to: statePath) }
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

    @MainActor func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        (Launcher.modelPackInProgress || Launcher.replacementRestoreInProgress) ? .terminateCancel : .terminateNow
    }

    @MainActor private var onBannerOpened: ((String) -> Void)?
    @MainActor private var unopenedBanner: String?

    @MainActor func connectBannerNavigation(_ open: @escaping (String) -> Void) {
        onBannerOpened = open
        if let unopenedBanner {
            self.unopenedBanner = nil
            open(unopenedBanner)
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier else { return }
        let id = response.notification.request.identifier
        await MainActor.run {
            if let open = self.onBannerOpened { open(id) }
            else { self.unopenedBanner = id }
        }
    }

    @MainActor var lastWindowClosed: (() -> Void)?

    @MainActor func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        let keepHosting = UserDefaults.standard.bool(forKey: BackgroundHostPolicy.preferenceKey)
        if keepHosting { lastWindowClosed?() }
        return BackgroundHostPolicy.shouldQuitAfterClosingLastWindow(keepHosting: keepHosting)
    }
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
                    .onAppear {
                        model.resumeWindowNotificationPolling()
                        delegate.lastWindowClosed = { model.clearClosedWindowPreviews() }
                        delegate.connectBannerNavigation { model.receiveBannerOpen($0) }
                    }
            }
            #else
            RootView(model: model).frame(minWidth: 520, minHeight: 420)
                    .onAppear {
                        model.resumeWindowNotificationPolling()
                        delegate.lastWindowClosed = { model.clearClosedWindowPreviews() }
                        delegate.connectBannerNavigation { model.receiveBannerOpen($0) }
                    }
            #endif
        }
        .commands {
            CommandMenu("Go") {
                Button("Quick question") { model.quickCapture() }
                    .keyboardShortcut("k", modifiers: [.command, .shift])
                    .disabled(!model.canNavigateWorkspace || model.busy)
                Button("Focus the question field") { model.quickCapture() }
                    .keyboardShortcut("l", modifiers: [.command, .shift])
                    .disabled(!model.canNavigateWorkspace || model.busy)
                Divider()
                ForEach(Sidebar.destinations(model.availability), id: \.self) { destination in
                    let go = Button(destination.title) { model.navigateWorkspace(destination) }.disabled(!model.canNavigateWorkspace)
                    if let number = Sidebar.shortcut(for: destination, in: model.availability) {
                        go.keyboardShortcut(KeyEquivalent(Character("\(number)")), modifiers: .command)
                    } else { go }
                }
            }
        }
    }
}

/// The owner client's identity lives in the Keychain: a random client id and an Ed25519 key, both generated once on first run. The public key is enrolled with the Core as the owner
/// client by `CoreClient.enrolSelf()` the first time the Core says it does not know this client (see `ConversationModel.refreshConsent`).
enum KeyStore {
    private static func read(_ service: String, allowInteraction: Bool = true) throws -> Data? {
        var query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecReturnData as String: true]
        if !allowInteraction { query[kSecUseAuthenticationUI as String] = kSecUseAuthenticationUIFail }
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecItemNotFound { return nil }
        if status == errSecInteractionNotAllowed { throw AtlasError.local("keychain_interaction_required") }
        guard status == errSecSuccess, let data = item as? Data else { throw AtlasError.local("keychain") }
        return data
    }

    private static func write(_ service: String, _ data: Data) throws {
        let add: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecValueData as String: data,
                                  kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
        let status = SecItemAdd(add as CFDictionary, nil)
        if status == errSecInteractionNotAllowed { throw AtlasError.local("keychain_interaction_required") }
        guard status == errSecSuccess else { throw AtlasError.local("keychain") }
    }

    private static let photoArchiveService = "atlas-photo-archive-topics-v1"

    static func photoArchiveKey(grant: String) throws -> (key: Data, replaced: Bool) {
        let scope = Data(SHA256.hash(data: Data(grant.utf8)))
        if let prior = try read(photoArchiveService, allowInteraction: false), prior.count == 64, Data(prior.prefix(32)) == scope {
            return (Data(prior.suffix(32)), false)
        }
        guard deletePhotoArchiveKey() else { throw AtlasError.local("keychain") }
        let key = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
        try write(photoArchiveService, scope + key)
        return (key, true)
    }

    static func deletePhotoArchiveKey() -> Bool {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: photoArchiveService,
                                   kSecUseAuthenticationUI as String: kSecUseAuthenticationUIFail]
        let status = SecItemDelete(query as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }

    private static let appleContextService = "atlas-apple-account-context-v1"

    private static func appleContextFingerprint() throws -> Data {
        let current = FileManager.default.ubiquityIdentityToken
        let archive: Data
        if let current {
            // Only Foundation's opaque value is archived in memory. Nothing is unarchived, logged, or stored as a raw account identifier.
            archive = try NSKeyedArchiver.archivedData(withRootObject: current, requiringSecureCoding: false)
        } else {
            archive = Data("atlas-no-icloud-account-v1".utf8)
        }
        return Data(SHA256.hash(data: archive))
    }

    static func shouldReviewAppleAccount(existingSetup: Bool) -> Bool {
        do {
            let previous = try read(appleContextService)
            let current = try appleContextFingerprint()
            let review = AppleAccountContext.requiresReview(previous: previous, current: current, existingSetup: existingSetup)
            if !review && previous == nil { try write(appleContextService, current) }
            return review
        } catch { return true }
    }

    static func confirmAppleAccountBaseline() throws {
        let fingerprint = try appleContextFingerprint()
        let selector: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: appleContextService]
        let status = SecItemUpdate(selector as CFDictionary, [kSecValueData as String: fingerprint] as CFDictionary)
        if status == errSecItemNotFound {
            try write(appleContextService, fingerprint)
        } else if status != errSecSuccess {
            throw AtlasError.local("keychain")
        }
    }

    static func hasNoOwnerIdentity() -> Bool {
        do {
            let key = try read("atlas-owner-client", allowInteraction: false)
            let identifier = try read("atlas-owner-client-id", allowInteraction: false)
            return key == nil && identifier == nil
        } catch { return false }
    }

    static func identity(allowProvisioning: Bool = true) throws -> (id: String, signer: Curve25519.Signing.PrivateKey) {
        let savedKey = try read("atlas-owner-client", allowInteraction: allowProvisioning)
        let savedID = try read("atlas-owner-client-id", allowInteraction: allowProvisioning)
        if !allowProvisioning && (savedID == nil || savedKey == nil) {
            throw AtlasError.local("keychain_interaction_required")
        }
        if let savedID {
            guard let savedKey, let id = String(data: savedID, encoding: .utf8),
                  id.range(of: "^owner-[a-f0-9]{16}$", options: .regularExpression) != nil else {
                throw AtlasError.local("keychain")
            }
            return (id, try Curve25519.Signing.PrivateKey(rawRepresentation: savedKey))
        }
        let signer: Curve25519.Signing.PrivateKey
        if let savedKey { signer = try Curve25519.Signing.PrivateKey(rawRepresentation: savedKey) }
        else { signer = Curve25519.Signing.PrivateKey(); try write("atlas-owner-client", signer.rawRepresentation) }
        let id = "owner-" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(16)
        try write("atlas-owner-client-id", Data(id.utf8))
        return (id, signer)
    }
}

/// The app owns its Core: it starts it with `CoreLauncher`, which generates a one-time bootstrap code, hands it to the Core over the child's standard input and keeps it in memory
/// here. A Core started any other way has no code and refuses to start on a fresh data folder.
enum Launcher {
    private static let home = FileManager.default.homeDirectoryForCurrentUser
    /// The Python bundled inside the app (`scripts/package_mac.sh`), else the system one for development.
    /// A development and CI override: a Python with `atlas_core` installed, named by the environment of the person running the app. The packaged app never sets it.
    private static let developmentPython: URL? = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"].flatMap { FileManager.default.isExecutableFile(atPath: $0) ? URL(fileURLWithPath: $0) : nil }
    private static let bundledPython = Bundle.main.resourceURL?.appendingPathComponent("python/bin/python3")
    private static let support = home.appendingPathComponent("Library/Application Support/Atlas")
    private static let requiresBundled = (Bundle.main.object(forInfoDictionaryKey: "AtlasRequiresBundledCore") as? Bool) == true
    static let modelPublicKey = Bundle.main.resourceURL?.appendingPathComponent("AtlasModel/manifest.pub")
    @MainActor static var modelPackInProgress = false
    @MainActor static var replacementRestoreInProgress = false

    static var canRestoreReplacement: Bool {
        guard requiresBundled, canInspectBackup, KeyStore.hasNoOwnerIdentity() else { return false }
        let target = support.appendingPathComponent("core")
        if (try? FileManager.default.destinationOfSymbolicLink(atPath: target.path)) != nil { return false }
        if !FileManager.default.fileExists(atPath: target.path) { return true }
        guard let entries = try? FileManager.default.contentsOfDirectory(atPath: target.path) else { return false }
        return entries.allSatisfy { $0 == "core.lock" }
    }

    static func restoreReplacement(folder: URL, phrase: String) -> ReplacementRestoreOutcome {
        guard canRestoreReplacement, let bundledPython, !phrase.isEmpty, BackupInspection.acceptsPhrase(phrase) else { return .notAvailable }
        let scoped = folder.startAccessingSecurityScopedResource()
        defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = bundledPython
        process.arguments = ["-I", "-B", "-m", "atlas_core.maintenance", "restore-replacement", folder.path, support.appendingPathComponent("core").path]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            try? input.fileHandleForReading.close()
            try? output.fileHandleForWriting.close()
            try input.fileHandleForWriting.write(contentsOf: Data((phrase + "\n").utf8))
            try input.fileHandleForWriting.close()
            let bytes = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            return ReplacementRestoreOutcome.parse(status: process.terminationStatus, output: String(decoding: bytes, as: UTF8.self))
        } catch {
            try? input.fileHandleForWriting.close()
            if process.isRunning { process.terminate(); process.waitUntilExit() }
            return .unconfirmed
        }
    }
    static var canImportModelPack: Bool {
        guard requiresBundled, let modelPublicKey else { return false }
        let values = try? modelPublicKey.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        return values?.isRegularFile == true && values?.isSymbolicLink == false && values?.fileSize == 32
    }

    static var offlineModelPack: URL? {
        guard canImportModelPack, let folder = Bundle.main.resourceURL?.appendingPathComponent("AtlasModel/OfflinePack") else { return nil }
        let values = try? folder.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        return values?.isDirectory == true && values?.isSymbolicLink == false ? folder : nil
    }

    /// Identify only the signed manifest and its pinned public key for one-attempt onboarding.
    /// This does not substitute for verifying the model weights or running the offline check.
    static func bundledPackAttemptID(_ pack: URL) -> String? {
        guard pack == offlineModelPack else { return nil }
        return modelPackReviewFingerprint(pack)
    }

    /// Identify the selected signed header; installation later verifies every declared asset.
    static func modelPackReviewFingerprint(_ pack: URL) -> String? {
        guard let modelPublicKey else { return nil }
        let scoped = pack.startAccessingSecurityScopedResource()
        defer { if scoped { pack.stopAccessingSecurityScopedResource() } }
        let identity = try? pack.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard identity?.isDirectory == true, identity?.isSymbolicLink == false else { return nil }
        let manifest = pack.appendingPathComponent("manifest.json")
        let signature = pack.appendingPathComponent("manifest.sig")
        guard let key = try? SelectedFileSnapshot.read(modelPublicKey, maxBytes: 32), key.count == 32,
              let signed = try? SelectedFileSnapshot.read(signature, maxBytes: 64), signed.count == 64,
              let bytes = try? SelectedFileSnapshot.read(manifest, maxBytes: 4 * 1024 * 1024) else { return nil }
        return SHA256.hash(data: key + signed + bytes).map { String(format: "%02x", $0) }.joined()
    }

    static func installModelPack(
        from folder: URL, into dataDir: URL, reviewedFingerprint: String, preflight: Bool = false, replacing: Bool = false
    ) -> ModelPackOutcome {
        guard canImportModelPack, let bundledPython, let modelPublicKey else { return .failed }
        let scoped = folder.startAccessingSecurityScopedResource()
        defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
        let process = Process(), output = Pipe()
        process.executableURL = bundledPython
        let command = preflight ? (replacing ? "check-replacement-model-pack" : "check-model-pack")
                                : (replacing ? "replace-model-pack" : "install-model-pack")
        process.arguments = ["-I", "-B", "-m", "atlas_core.maintenance"] + (preflight
            ? [command, folder.path, modelPublicKey.path, dataDir.path, reviewedFingerprint]
            : [command, dataDir.path, folder.path, modelPublicKey.path, reviewedFingerprint] + strictLocalModelArguments)
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return .failed }
        try? output.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return ModelPackOutcome.parse(status: process.terminationStatus, output: String(decoding: result, as: UTF8.self), preflight: preflight, command: command)
    }

    static func switchModelGeneration(in dataDir: URL) -> ModelPackOutcome {
        guard canImportModelPack, let bundledPython, let modelPublicKey else { return .failed }
        let process = Process(), output = Pipe()
        let command = "switch-model-generation"
        process.executableURL = bundledPython
        process.arguments = ["-I", "-B", "-m", "atlas_core.maintenance", command, dataDir.path, modelPublicKey.path] + strictLocalModelArguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return .failed }
        try? output.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return ModelPackOutcome.parse(status: process.terminationStatus, output: String(decoding: result, as: UTF8.self), command: command)
    }

    static var canInspectBackup: Bool {
        bundledPython.map { FileManager.default.isExecutableFile(atPath: $0.path) } == true
    }

    /// The chosen folder and the phrase go only to the bundled offline backup check, never to the running Core.
    static func inspectBackup(folder: URL, phrase: String, rehearse: Bool) -> BackupInspection {
        guard let bundledPython, canInspectBackup, BackupInspection.acceptsPhrase(phrase), !rehearse || !phrase.isEmpty else { return .unavailable }
        let scoped = folder.startAccessingSecurityScopedResource()
        defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = bundledPython
        process.arguments = ["-I", "-B", "-m", "atlas_core.maintenance", rehearse ? "rehearse" : "verify", folder.path]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            try? input.fileHandleForReading.close()
            try? output.fileHandleForWriting.close()
            try input.fileHandleForWriting.write(contentsOf: Data((phrase + "\n").utf8))
            try input.fileHandleForWriting.close()
            let bytes = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            return BackupInspection.parse(status: process.terminationStatus, output: String(decoding: bytes, as: UTF8.self), usedPhrase: !phrase.isEmpty, rehearse: rehearse)
        } catch {
            try? input.fileHandleForWriting.close()
            if process.isRunning { process.terminate() }
            return .unavailable
        }
    }

    /// Legacy commands stay offline, operate only on picker selections and send the key on stdin.
    static func inspectLegacyExport(file: URL, key: String) -> LegacyInventoryOutcome {
        guard let (status, data) = legacyCommand("inspect-legacy-migration", paths: [file], arguments: [file.path], key: key) else {
            return .unavailable
        }
        return LegacyInventoryOutcome.parse(status: status, data: data)
    }

    static func previewLegacyFinance(_ file: URL, key: String, phrase: String? = nil,
                                     inventory: LegacyInventory) -> LegacyFinancePreview? {
        guard inventory.kind == .finance,
              let (status, data) = legacyCommand(phrase == nil ? "preview-legacy-finance" : "preview-legacy-finance-vault",
                                                 paths: [file], arguments: [file.path], key: key, vaultPhrase: phrase) else { return nil }
        return LegacyFinancePreview.parse(status: status, data: data, expecting: inventory.databaseDigest)
    }

    static func importReviewedLegacyFinance(_ file: URL, key: String, phrase: String? = nil,
                                            preview: LegacyFinancePreview) -> LegacyFinanceImportOutcome {
        let installed = support.appendingPathComponent("core").path
        guard preview.mappingReconciled, preview.mappedRows > 0,
              let (status, data) = legacyCommand(phrase == nil ? "import-finance" : "import-finance-vault", paths: [file],
                                                 arguments: [file.path, installed, preview.databaseDigest],
                                                 key: key, vaultPhrase: phrase) else { return .unavailable }
        return LegacyFinanceImportOutcome.parse(status: status, data: data, preview: preview)
    }

    static func checkLegacyOriginals(file: URL, originals: [URL], collection: String, key: String,
                                     vaultDigest: String? = nil, caseID: Int? = nil) -> LegacyRecoveryCheck? {
        guard caseID == nil || vaultDigest != nil else { return nil }
        let command = vaultDigest == nil ? "check-legacy-batch" : (caseID == nil ? "check-vault-originals" : "check-vault-case-originals")
        let args = [file.path] + (vaultDigest.map { [$0] } ?? []) + [caseID.map { String($0) } ?? collection] + originals.map(\.path)
        guard let (status, data) = legacyCommand(command, paths: [file] + originals, arguments: args,
                                                 key: vaultDigest == nil ? key : "", vaultPhrase: vaultDigest == nil ? nil : key) else { return nil }
        return LegacyRecoveryCheck.parse(status: status, data: data, selected: originals.count, expectedCase: caseID)
    }

    enum LegacyArchiveOutcome: Sendable { case saved, changed, unavailable }

    static func archiveLegacyOriginals(file: URL, originals: [URL], collection: String, folder: URL,
                                       destination: URL, key: String, reviewDigest: String) -> LegacyArchiveOutcome {
        let args = [file.path, destination.path, collection, reviewDigest] + originals.map(\.path)
        guard let (status, data) = legacyCommand("recover-legacy-batch", paths: [file, folder] + originals,
                                                arguments: args, key: key) else { return .unavailable }
        let expected = "recover-legacy-batch: verified archive created with \(originals.count) originals; no source access changed\n"
        if status == 0 && data == Data(expected.utf8) { return .saved }
        let reasons = ["reviewed_recovery_changed", "original_changed", "original_document_changed", "no_exact_match", "missing_original_document"]
        if status == 1 && reasons.contains(where: { data == Data("recover-legacy-batch: refused \($0)\n".utf8) }) { return .changed }
        return .unavailable
    }

    static func recoverLegacyOriginalsFolder(file: URL, originals: [URL], collection: String, folder: URL,
                                             destination: URL, key: String, reviewDigest: String) -> LegacyArchiveOutcome {
        let args = [file.path, destination.path, collection, reviewDigest] + originals.map(\.path)
        guard let (status, data) = legacyCommand("recover-legacy-folder", paths: [file, folder] + originals,
                                                 arguments: args, key: key) else { return .unavailable }
        let expected = "recover-legacy-folder: verified folder created with \(originals.count) originals; no source access changed\n"
        if status == 0 && data == Data(expected.utf8) { return .saved }
        let reasons = ["reviewed_recovery_changed", "original_changed", "original_document_changed", "no_exact_match", "missing_original_document"]
        if status == 1 && reasons.contains(where: { data == Data("recover-legacy-folder: refused \($0)\n".utf8) }) { return .changed }
        return .unavailable
    }

    static func recoverVaultOriginals(file: URL, originals: [URL], collection: String, folder: URL,
                                      destination: URL, phrase: String, vaultDigest: String, reviewDigest: String, zip: Bool,
                                      caseID: Int? = nil) -> LegacyArchiveOutcome {
        let base = caseID == nil ? "recover-vault-originals-" : "recover-vault-case-originals-"
        let command = base + (zip ? "zip" : "folder")
        let args = [file.path, vaultDigest, caseID.map { String($0) } ?? collection, destination.path, reviewDigest] + originals.map(\.path)
        guard let (status, data) = legacyCommand(command, paths: [file, folder] + originals,
                                                arguments: args, key: "", vaultPhrase: phrase) else { return .unavailable }
        let kind = zip ? "archive" : "folder"
        let expected = "\(command): verified \(kind) created with \(originals.count) originals; no source access changed\n"
        if status == 0 && data == Data(expected.utf8) { return .saved }
        let stale = ["vault_changed", "original_changed", "reviewed_recovery_changed", "original_document_changed", "no_exact_match"]
        if status == 1 && stale.contains(where: { data == Data("\(command): refused \($0)\n".utf8) }) { return .changed }
        return .unavailable
    }

    static func exportVaultMediaLabels(file: URL, originals: [URL], folder: URL, destination: URL,
                                       phrase: String, vaultDigest: String, reviewDigest: String,
                                       includeOriginals: Bool = false, originalsAsFolder: Bool = false) -> LegacyArchiveOutcome {
        let command = !includeOriginals ? "export-vault-media-labels"
            : (originalsAsFolder ? "recover-vault-photo-folder" : "recover-vault-photo-bundle")
        let args = [file.path, vaultDigest, destination.path, reviewDigest] + originals.map(\.path)
        guard let (status, data) = legacyCommand(command, paths: [file, folder] + originals,
                                                arguments: args, key: "", vaultPhrase: phrase) else { return .unavailable }
        let description = includeOriginals ? "verified originals and metadata saved" : "verified metadata saved"
        let expected = "\(command): \(description) for \(originals.count) original photos\n"
        if status == 0 && data == Data(expected.utf8) { return .saved }
        let stale = ["vault_changed", "original_changed", "reviewed_recovery_changed", "original_document_changed", "no_exact_match"]
        if status == 1 && stale.contains(where: { data == Data("\(command): refused \($0)\n".utf8) }) { return .changed }
        return .unavailable
    }

    enum LegacyVaultWriteOutcome: Sendable { case saved(LegacyVaultReceipt), changed, unavailable }

    private static func vaultWriteOutcome(_ command: String, status: Int32, data: Data, digest: String,
                                          kind: LegacyInventory.Kind? = nil) -> LegacyVaultWriteOutcome {
        guard status == 0 else {
            return status == 1 && data == Data("\(command): refused vault_review_changed\n".utf8) ? .changed : .unavailable
        }
        guard let receipt = LegacyVaultReceipt.parse(status: status, data: data, expecting: kind), receipt.digest == digest else { return .unavailable }
        return .saved(receipt)
    }

    static func sealLegacyCatalogue(_ file: URL, folder: URL, destination: URL, oldKey: String, phrase: String,
                                    kind: LegacyInventory.Kind, reviewed: String) -> LegacyVaultWriteOutcome {
        guard let (status, data) = legacyCommand("seal-legacy-vault", paths: [file, folder], arguments: [file.path, destination.path, reviewed],
                                                 key: oldKey, vaultPhrase: phrase) else { return .unavailable }
        return vaultWriteOutcome("seal-legacy-vault", status: status, data: data, digest: reviewed, kind: kind)
    }

    static func verifyLegacyVault(_ file: URL, phrase: String) -> LegacyVaultReceipt? {
        guard let (status, data) = legacyCommand("verify-legacy-vault", paths: [file], arguments: [file.path],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyVaultReceipt.parse(status: status, data: data)
    }

    static func inspectLegacyVault(_ file: URL, phrase: String) -> LegacyInventoryOutcome {
        guard let (status, data) = legacyCommand("inspect-legacy-vault", paths: [file], arguments: [file.path],
                                                 key: "", vaultPhrase: phrase) else { return .unavailable }
        return LegacyInventoryOutcome.parse(status: status, data: data)
    }

    static func browseLegacyVault(_ file: URL, phrase: String, table: String, offset: Int, digest: String) -> LegacyVaultPage? {
        guard LegacyVaultPage.tables.contains(table), offset >= 0,
              let (status, data) = legacyCommand("browse-legacy-vault", paths: [file], arguments: [file.path, table, String(offset), digest],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyVaultPage.parse(status: status, data: data, table: table, offset: offset, digest: digest)
    }

    static func searchLegacyVaultTitles(_ file: URL, phrase: String, table: String, kind: LegacyInventory.Kind,
                                         title: String, digest: String) -> LegacyVaultTitleSearch? {
        guard LegacyVaultTitleSearch.tables.contains(table), LegacyVaultTitleSearch.accepts(title),
              let (status, data) = legacyCommand("search-legacy-vault-titles", paths: [file], arguments: [file.path, table, digest],
                                                 key: title, vaultPhrase: phrase) else { return nil }
        return LegacyVaultTitleSearch.parse(status: status, data: data, table: table, kind: kind, digest: digest)
    }

    static func readLegacyFinanceNote(_ file: URL, phrase: String, id: Int, digest: String) -> LegacyFinanceNote? {
        guard id > 0,
              let (status, data) = legacyCommand("read-legacy-finance-note", paths: [file], arguments: [file.path, String(id), digest],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyFinanceNote.parse(status: status, data: data, id: id, digest: digest)
    }

    static func readLegacyLibraryCase(_ file: URL, phrase: String, id: Int, digest: String) -> LegacyFinanceNote? {
        guard id > 0,
              let (status, data) = legacyCommand("read-legacy-library-case", paths: [file], arguments: [file.path, String(id), digest],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyFinanceNote.parse(status: status, data: data, id: id, digest: digest, archiveExcerpt: "library_case")
    }

    static func verifyLegacyLibraryProject(_ file: URL, phrase: String, id: Int, digest: String) -> LegacyLibraryProject? {
        guard id > 0, let (status, data) = legacyCommand("verify-legacy-library-project", paths: [file],
                                                         arguments: [file.path, String(id), digest],
                                                         key: "", vaultPhrase: phrase) else { return nil }
        return LegacyLibraryProject.parse(status: status, data: data, id: id, digest: digest)
    }

    static func previewLegacyFinanceTaskPlan(_ file: URL, phrase: String, digest: String) -> LegacyTaskCopyPlan? {
        guard let (status, data) = legacyCommand("preview-legacy-finance-task-plan", paths: [file],
                                                 arguments: [file.path, digest], key: "", vaultPhrase: phrase) else { return nil }
        return LegacyTaskCopyPlan.parse(status: status, data: data, digest: digest)
    }

    static func verifyLegacyFinanceTask(_ file: URL, phrase: String, expecting item: LegacyTaskProject) -> LegacyTaskProject? {
        guard let (status, data) = legacyCommand("verify-legacy-finance-task", paths: [file],
                                                 arguments: [file.path, String(item.id), item.digest],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyTaskProject.verified(status: status, data: data, expecting: item)
    }

    static func previewLegacyFinanceCommitment(_ file: URL, phrase: String,
                                              selection: LegacyCommitmentTask.Selection) -> LegacyCommitmentTask? {
        guard let (status, data) = legacyCommand("verify-legacy-finance-commitment", paths: [file],
                                                 arguments: [file.path, String(selection.id), selection.digest],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyCommitmentTask.verified(status: status, data: data, expecting: selection)
    }

    static func verifyLegacyFinanceEvent(_ file: URL, phrase: String, expecting item: LegacyCalendarEvent) -> LegacyCalendarEvent? {
        guard let (status, data) = legacyCommand("verify-legacy-finance-event", paths: [file],
                                                 arguments: [file.path, String(item.id), item.digest],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyCalendarEvent.verified(status: status, data: data, expecting: item)
    }

    static func recoverLegacyCatalogue(_ file: URL, folder: URL, destination: URL, phrase: String,
                                       reviewed: String) -> LegacyVaultWriteOutcome {
        guard let (status, data) = legacyCommand("recover-legacy-catalogue", paths: [file, folder], arguments: [file.path, destination.path, reviewed],
                                                 key: "", vaultPhrase: phrase) else { return .unavailable }
        return vaultWriteOutcome("recover-legacy-catalogue", status: status, data: data, digest: reviewed)
    }

    static func previewLegacyCatalogueSet(_ files: [URL], keys: [String]) -> LegacyCatalogueSet? {
        guard files.count == keys.count, LegacyCatalogueSet.range.contains(files.count), Set(files).count == files.count,
              let (status, data) = legacyCommand("preview-legacy-catalogue-set", paths: files, arguments: files.map(\.path),
                                                 key: "", sourceKeys: keys) else { return nil }
        return LegacyCatalogueSet.parse(status: status, data: data, selected: files.count)
    }

    static func rehearseLegacyCatalogueSet(_ files: [URL], keys: [String], review: String) -> LegacyCatalogueSet? {
        guard files.count == keys.count, LegacyCatalogueSet.range.contains(files.count), Set(files).count == files.count,
              LegacyCatalogueSet.acceptsDigest(review),
              let (status, data) = legacyCommand("rehearse-legacy-catalogue-set", paths: files,
                                                 arguments: [review] + files.map(\.path), key: "", sourceKeys: keys),
              let report = LegacyCatalogueSet.parse(status: status, data: data, selected: files.count),
              report.review == review, report.migrationRoutes != nil else { return nil }
        return report
    }

    static func sealLegacyCatalogueSet(_ files: [URL], keys: [String], folder: URL, destination: URL,
                                       phrase: String, review: String) -> LegacyCatalogueSet? {
        guard files.count == keys.count, LegacyCatalogueSet.range.contains(files.count), Set(files).count == files.count,
              LegacyCatalogueSet.acceptsDigest(review),
              let (status, data) = legacyCommand("seal-legacy-catalogue-set", paths: [folder] + files,
                                                 arguments: [destination.path, review] + files.map(\.path), key: "",
                                                 vaultPhrase: phrase, sourceKeys: keys) else { return nil }
        return LegacyCatalogueSet.parse(status: status, data: data, selected: files.count, reviewed: review)
    }

    static func verifyLegacyCatalogueSet(_ file: URL, phrase: String, review: String) -> LegacyCatalogueSet? {
        guard LegacyCatalogueSet.acceptsDigest(review),
              let (status, data) = legacyCommand("verify-legacy-catalogue-set", paths: [file], arguments: [file.path, review],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyCatalogueSet.parse(status: status, data: data, reviewed: review)
    }

    static func recoverLegacyCatalogueSetMember(_ file: URL, folder: URL, destination: URL,
                                                position: Int, phrase: String, review: String) -> LegacyCatalogueSet? {
        guard LegacyCatalogueSet.acceptsDigest(review), (1...LegacyCatalogueSet.range.upperBound).contains(position),
              let (status, data) = legacyCommand("recover-legacy-catalogue-set-member", paths: [file, folder],
                                                 arguments: [file.path, review, String(position), destination.path],
                                                 key: "", vaultPhrase: phrase) else { return nil }
        return LegacyCatalogueSet.parse(status: status, data: data, reviewed: review, position: position)
    }

    static func recoverAllLegacyCatalogues(_ file: URL, folder: URL, destination: URL,
                                            phrase: String, review: String) -> LegacyCatalogueSet? {
        guard LegacyCatalogueSet.acceptsDigest(review),
              let (status, data) = legacyCommand("recover-legacy-catalogue-set-all", paths: [file, folder],
                                                 arguments: [file.path, review, destination.path], key: "",
                                                 vaultPhrase: phrase) else { return nil }
        return LegacyCatalogueSet.parse(status: status, data: data, reviewed: review, allRecovered: true)
    }

    private static func legacyCommand(_ command: String, paths: [URL], arguments: [String], key: String,
                                      vaultPhrase: String? = nil, sourceKeys: [String]? = nil) -> (Int32, Data)? {
        guard let bundledPython, canInspectBackup, BackupInspection.acceptsPhrase(key),
              vaultPhrase.map({ $0.count >= 12 && BackupInspection.acceptsPhrase($0) }) ?? true,
              sourceKeys.map({ LegacyCatalogueSet.range.contains($0.count) && $0.allSatisfy(BackupInspection.acceptsPhrase) }) ?? true else { return nil }
        let secured = paths.filter { $0.startAccessingSecurityScopedResource() }
        defer { for url in secured { url.stopAccessingSecurityScopedResource() } }
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = bundledPython
        process.arguments = ["-I", "-B", "-m", "atlas_core.maintenance", command] + arguments
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            try? input.fileHandleForReading.close()
            try? output.fileHandleForWriting.close()
            let keys = sourceKeys ?? [key]
            let privateInput = (vaultPhrase.map { $0 + "\n" } ?? "") + keys.joined(separator: "\n") + "\n"
            try input.fileHandleForWriting.write(contentsOf: Data(privateInput.utf8))
            try input.fileHandleForWriting.close()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            guard process.terminationReason == .exit else { return nil }
            return (process.terminationStatus, data)
        } catch {
            try? input.fileHandleForWriting.close()
            if process.isRunning { process.terminate(); process.waitUntilExit() }
            return nil
        }
    }

    /// The update screen exists only when the release-signing public key is installed: without it the Core is not told about updates and the section stays hidden.
    /// The phone channel is off unless the owner saved a private address for it in Settings; the Core refuses anything that is not private again.
    static var relayTLSDirectory: URL { support.appendingPathComponent("Phone TLS", isDirectory: true) }

    private static var relayArguments: [String] {
        let defaults = UserDefaults.standard
        return RelayBind.launchArguments(address: defaults.string(forKey: "atlas.relayBind"),
                                         requireTLS: defaults.bool(forKey: RelayBind.requiresTLSKey), tlsDirectory: relayTLSDirectory)
    }

    private static var updateArguments: [String] {
        // Managed updates remain opt-in. The Core independently checks the owner-installed release key.
        let key = support.appendingPathComponent("release.pub")
        guard let values = try? key.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
              values.isRegularFile == true, values.isSymbolicLink != true, values.fileSize == 32 else { return [] }
        let managed = ["--update-root", support.appendingPathComponent("app").path, "--update-pubkey", key.path]
        if !requiresBundled { return managed }
        guard let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
              UpdateOutcome.acceptsVersion(version) else { return [] }
        return managed + ["--running-release-version", version]
    }
    static func selectedUpdateForFinder(_ version: String) -> URL? {
        guard UpdateOutcome.acceptsVersion(version) else { return nil }
        let root = support.appendingPathComponent("app", isDirectory: true).standardizedFileURL
        let target = root.appendingPathComponent("versions", isDirectory: true)
            .appendingPathComponent(version, isDirectory: true).appendingPathComponent("Atlas.app", isDirectory: true)
        let pointer = root.appendingPathComponent("current", isDirectory: true)
        guard root.resolvingSymlinksInPath().path == root.path,
              target.resolvingSymlinksInPath().path == target.path,
              pointer.resolvingSymlinksInPath().path == target.deletingLastPathComponent().path,
              FileManager.default.isExecutableFile(atPath: target.appendingPathComponent("Contents/MacOS/Atlas").path) else { return nil }
        return target
    }

    static var canUseAutomaticDocumentOCR: Bool {
        guard Bundle.main.object(forInfoDictionaryKey: "AtlasDocumentOCRQualified") as? Bool == true,
              let helper = Bundle.main.executableURL?.deletingLastPathComponent().appendingPathComponent("AtlasDocumentOCR")
        else { return false }
        let path = helper.standardizedFileURL
        return path.resolvingSymlinksInPath().path == path.path && FileManager.default.isExecutableFile(atPath: path.path)
    }

    private static var automaticOCRArguments: [String] {
        guard canUseAutomaticDocumentOCR, UserDefaults.standard.bool(forKey: "atlas.automaticDocumentOCR"),
              let helper = Bundle.main.executableURL?.deletingLastPathComponent().appendingPathComponent("AtlasDocumentOCR")
        else { return [] }
        return ["--document-ocr-helper", helper.path]
    }

    private static var selectedMailReviewArguments: [String] {
        Bundle.main.object(forInfoDictionaryKey: "AtlasMailAttachmentReviewQualified") as? Bool == true
            ? ["--qualified-mail-attachment-review"] : []
    }

    private static var strictLocalModelArguments: [String] {
        requiresBundled && (Bundle.main.object(forInfoDictionaryKey: "AtlasRequiresStrictLocalModel") as? Bool) == true
            ? ["--require-strict-local-model"] : []
    }

    private static var meteredXArguments: [String] {
        UserDefaults.standard.bool(forKey: "atlas.allow-metered-x-reads") ? ["--allow-metered-x-reads"] : []
    }

    private static var directMailArguments: [String] {
        [("AtlasGmailDesktopClientID", "--gmail-desktop-client"), ("AtlasOutlookDesktopClientID", "--outlook-desktop-client")].flatMap { entry -> [String] in
            let (key, flag) = entry
            guard let value = Bundle.main.object(forInfoDictionaryKey: key) as? String, !value.isEmpty else { return [] }
            return [flag, value]
        }
    }

    static let shared: CoreLauncher = {
        prepareBrowser()
        let bundled = bundledPython.flatMap { FileManager.default.isExecutableFile(atPath: $0.path) ? $0 : nil }
        let runtime = CoreLauncher.runtime(requiresBundled: requiresBundled, bundled: bundled, development: developmentPython)
        let modelTrust = CoreLauncher.modelTrustArguments(
            requiresBundled: requiresBundled,
            bundledKey: canImportModelPack ? modelPublicKey : nil,
            developmentKey: support.appendingPathComponent("models/manifest.pub")
        )
        return CoreLauncher(
        executable: runtime.executable,
        arguments: runtime.flags + ["-m", "atlas_core.serve"] + modelTrust + updateArguments + relayArguments + automaticOCRArguments + selectedMailReviewArguments + strictLocalModelArguments + meteredXArguments + directMailArguments)
    }()

    /// The browser for web reading travels inside the app when it was packaged with one; the Core's worker finds it through this variable. Nothing is downloaded at run time.
    private static func prepareBrowser() {
        guard let folder = Bundle.main.resourceURL?.appendingPathComponent("browsers"), FileManager.default.fileExists(atPath: folder.path) else { return }
        setenv("PLAYWRIGHT_BROWSERS_PATH", folder.path, 1)
    }
    static var bootstrapCode: String? { shared.bootstrapCode }
}

/// One finished or running exchange in the Ask Atlas conversation.
struct DirectMailAskDraft: Identifiable {
    let id = UUID()
    let phrase: String
    let localQuestion: String

    init(phrase: String, localQuestion: String = "") {
        self.phrase = phrase
        self.localQuestion = ContextExcerpt.reviewQuestion(localQuestion) ?? ""
    }
}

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
    var requestedSources: Set<String>? = nil  // nil for historical rows whose original search scope is not in the history list
}

struct MemoryRecallRequest: Equatable {
    let id = UUID()
    let topic: String
}

@MainActor
final class AppModel: ObservableObject {
    // Navigation and launch
    @Published var selection: Destination = .home
    @Published var launch: LaunchState = .startingCore
    @Published private(set) var replacementSetupPending = false
    @Published private(set) var replacementSetupBusy = false
    @Published private(set) var replacementSetupOutcome: ReplacementRestoreOutcome?
    @Published private(set) var savingSetup = false
    @Published private(set) var onboardingSources: Set<String> = []
    @Published var needsGetStarted = true
    @Published private(set) var importingModelPack = false
    @Published private(set) var modelPackProgress: String?
    @Published private(set) var modelPackMessage: String?
    var offersModelPackImport: Bool { Launcher.canImportModelPack }
    var localModelSetupState: LocalModelSetupState { .from(capabilities) }
    var hasLocalModel: Bool { localModelSetupState == .installed }

    // Finance and sources the owner could still turn on
    @Published var financeServed = false
    @Published var finance: LoadState<FinanceView> = .idle
    @Published var healthServed = false
    @Published private(set) var healthPeriod = HealthPeriod.all
    private var healthLoadID = UUID()
    @Published var health: LoadState<HealthView> = .idle
    @Published var voiceState: VoiceState = .idle
    private let readingGeneration = ResultGeneration()
    @Published private(set) var voiceConversation: UUID?
    private var voiceAwaitingResume: UUID?
    @Published private(set) var composeFocusRequest: UUID?
    private(set) lazy var voice: VoiceSession = VoiceSession(input: SystemSpeech(), draft: { [unowned self] in self.question }, setDraft: { [unowned self] in self.question = $0 })
    @Published var webServed = false
    @Published var webHosts: LoadState<[String]> = .idle
    @Published var webPage: WebPageView?
    @Published private(set) var webReading = false
    @Published private(set) var webPermissionsBusy = false
    private var webRequest = UUID()
    private var webPermissionsRequest = UUID()
    @Published var webMessage: String?
    @Published var connectionsServed = false
    @Published var connections: LoadState<[ConnectorView]> = .idle
    @Published var connectionMessage: String?
    @Published var reading = false
    private(set) lazy var aloud: AloudSession = AloudSession(speaker: SystemSpeaker())
    @Published var highlights: AnswerView?
    @Published var highlightsNote: String?
    @Published var review: LoadState<ReviewView> = .idle
    private var reviewRequest = UUID()
    private var highlightsRequest = UUID()
    @Published var updates: LoadState<UpdateView> = .idle
    @Published var updateMessage: String?
    @Published private(set) var changingUpdate = false
    @Published var backups: LoadState<BackupView> = .idle
    @Published var backupMessage: String?
    @Published private(set) var changingBackup = false
    private var backupRequest = UUID()
    @Published private(set) var recallRequest: MemoryRecallRequest?
    @Published private(set) var memoryEpoch = UUID()
    @Published private(set) var memories: LoadState<[MemoryItem]> = .idle
    @Published private(set) var briefingSchedule: LoadState<BriefingScheduleStatus> = .idle
    @Published private(set) var latestBriefing: LoadState<Briefing> = .idle
    private var briefingRequest: UUID?
    @Published var showingChangesFromAsk = false
    @Published var showingContextExcerpt = false
    @Published var directMailAskDraft: DirectMailAskDraft?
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
    @Published private(set) var permissionGuide: [String] = []
    private static let guidedPermissionKey = "atlas.guided-system-permission-loss"
    @Published var offeredSources: [String] = []
    // Own records (Calendar, Contacts, Notes)
    @Published private(set) var servedRecordDomains: Set<OwnDomain> = []
    var editsAvailable: Bool { !servedRecordDomains.isEmpty }
    @Published var ownRecords: [OwnDomain: LoadState<[OwnRecord]>] = [:]
    @Published private(set) var bulkUndoIDs: [OwnDomain: String] = [:]
    @Published private(set) var bulkUndoMessages: [OwnDomain: String] = [:]
    @Published private(set) var bulkUndoInProgress: Set<OwnDomain> = []
    @Published var undoLabel: String?
    @Published var undoFailure: String?
    private(set) var undoActionID: String?
    // Library
    @Published var library: LoadState<LibraryPage> = .idle
    @Published var libraryQuery = "" {
        didSet {
            guard libraryQuery != oldValue else { return }
            libraryRequest = nil
            library = .idle
            libraryFilter = nil
        }
    }
    @Published private(set) var libraryReceiptOnly = false
    @Published private(set) var libraryOfflineDraft = false
    private var libraryRequest: UUID?
    @Published private var librarySources = AskSources()
    @Published var librarySort = LibrarySort.bestMatch
    @Published var libraryFilter: String?
    // Conversation
    @Published var question = ""
    @Published var turns: [Turn] = []
    @Published var busy = false
    @Published private var foregroundTurnID: UUID?
    private static let stopUnconfirmed = "Atlas could not stop this task yet."
    private static let stopPending = "Stop requested. Waiting for Atlas to confirm."
    @Published private(set) var stopNotice: String?
    @Published var failure: String?
    // Conversation history: read from the Core's durable store, so past questions survive a restart (the logic is HistoryRunner in AtlasKit)
    @Published var history: LoadState<HistoryPage> = .idle
    @Published private(set) var backgroundQuestions: [HistoryEntry] = []
    @Published private(set) var backgroundQuestionNotice: String?
    private var backgroundRequest: UUID?
    @Published var historyQuery = ""
    @Published var historyExpanded = false
    @Published var historyScope = HistoryScope.active
    @Published private(set) var reopenedTurnID: UUID?
    @Published private var spaceOrigin: (turn: UUID, destination: Destination, generation: Int)?
    private var spaceReturnFocus: UUID?

    private var openingHistory: Set<String> = []
    @Published var historyMessage: String?
    private var historyRequest: UUID?
    private let historyGeneration = ResultGeneration()
    @Published var selectedCitation: CitationView?
    @Published private(set) var evidenceRequest: UUID?
    private(set) var evidenceTaskID: String?
    @Published private(set) var evidenceRevealNotice: String?
    @Published var evidence: LoadState<CitationInspection> = .idle
    // Activity and approvals
    @Published var activity: [ActivityItem] = []
    @Published var attention: [ActivityItem] = []
    @Published private(set) var paperworkDeadlines: PaperworkDeadlineCounts?
    private var attentionTicket: UUID?
    @Published var notificationsOn = UserDefaults.standard.bool(forKey: AppModel.notifyKey)
    @Published private(set) var notificationPermissionPending = false
    @Published private(set) var pendingNotificationCategories: Set<String> = []
    @Published private(set) var withheldNotificationCategories = Set(UserDefaults.standard.stringArray(forKey: AppModel.notificationCategoryBlockKey) ?? [])
    private var notificationIntent = UUID()
    private var notificationDelivery = UUID()
    private var bannerOpenRevision = UUID()
    @Published var keptNotifications: [KeptNotification] = []  // kept by the Core across restarts (UC-L25)
    @Published var notificationCategories: [NotificationCategorySwitch] = []
    @Published var showingCapabilities = false
    private var capabilitiesRequest: UUID?
    @Published var capabilities: LoadState<[CapabilityView]> = .idle  // what Atlas can do now, from the Core (UC-032)
    private var notified = UserDefaults.standard.stringArray(forKey: AppModel.bannerReceiptKey) ?? []
    private var notificationRequest: UUID?
    private var deliveringBanners = false
    private var windowlessBannerTask: Task<Void, Never>?
    private static let bannerReceiptKey = "atlas.notifications.accepted"
    private static let notificationEpochKey = "atlas.notifications.enabledSince"
    private static let notificationCategoryBlockKey = "atlas.notifications.ownerMutedCategories"
    static let notifyKey = "atlas.notify"
    @Published var approval: ApprovalFlow?
    private var approvalRequest: UUID?
    private var approvalClient: CoreClient?
    private var pendingConnectorDraft: ConnectorActionDraft?
    private var approvalPayload: [String: Any] = [:]  // the exact payload the Core asked approval for: it is what runs, never a rebuilt copy
    // Settings
    @Published var grants: [[String: Any]] = []
    private static let withdrawalHoldKey = "atlas.sourceWithdrawalHold"
    @Published private var durableWithdrawalIDs = WithdrawalHold.ids(UserDefaults.standard.stringArray(forKey: AppModel.withdrawalHoldKey) ?? [])
    @Published private(set) var withheldGrantIDs = WithdrawalHold.ids(UserDefaults.standard.stringArray(forKey: AppModel.withdrawalHoldKey) ?? [])
    private var withdrawingGrantIDs: Set<String> = []
    @Published var indexLine = ""
    @Published private(set) var indexProgress: [IndexSourceProgress] = []
    @Published private(set) var readingIndexProgress = false
    @Published private(set) var indexProgressNotice: String?
    private var indexProgressRequest: UUID?
    @Published private(set) var unreadableFiles: LoadState<UnreadableFileList> = .idle
    @Published private(set) var unreadableLocation: (id: String, text: String)?
    private var unreadableRequest: UUID?
    private let hostResources = HostResourceMonitor()
    private var resourcePressure = HostResourceMonitor.Level.normal
    private var resourceReportInFlight = false
    @Published private(set) var appliedResourcePressure: String?
    @Published var rebuildMessage: String?
    @Published var rebuildRequested = false
    @Published var storage: StorageView?  // what Atlas keeps on this Mac, in plain words (UC-044, UC-L24); nil when the Core cannot say
    @Published var research = false
    @Published private(set) var deviceAccess: LoadState<[PairedDeviceAccess]> = .idle
    @Published private(set) var deviceAccessMessage: String?
    @Published private(set) var removingDevice = false
    private var deviceRequest: UUID?
    var devices: [PairedDeviceAccess] {
        if case .loaded(let items) = deviceAccess { return items }
        return []
    }
    @Published private(set) var pairingInvite: String?
    @Published private(set) var pairingExpiry: Date?
    private var pairingRequest: UUID?
    @Published var pairingMessage: String?

    private var gate = SubmissionGate()
    private var retryingLaunch = false
    private var tracker = PhaseTracker()
    private let stopSignal = StopSignal()  // the owner's Stop for the running question (QuestionRunner applies it at any timing)
    private let generation = ResultGeneration()  // MAC-20: results that come back after a withdrawal are discarded
    @Published private(set) var privateSnapshotEpoch = UUID()
    private var client: CoreClient?
    private let support = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Atlas")
    private var photoCacheBoundaryObserved = false
    private var photoCacheDirectory: URL { support.appendingPathComponent("photo-topic-index", isDirectory: true) }
    private var socket: String { support.appendingPathComponent("run/core.sock").path }
    static let completedKey = "atlas.getStartedCompleted"
    static let bundledModelAttemptKey = "atlas.bundledModelSetupAttemptedManifest"
    static let selectionKey = "atlas.selection"

    private var pendingWorkspaceKey: String?

    init() {
        #if DEBUG
        if ProcessInfo.processInfo.environment["ATLAS_UI_TEST_PROBE"] == "1" { return }
        #endif
        pendingWorkspaceKey = UserDefaults.standard.string(forKey: Self.selectionKey)
        appleAccountObservation = NotificationCenter.default.publisher(for: .NSUbiquityIdentityDidChange).sink { [weak self] _ in
            Task { @MainActor [weak self] in self?.checkAppleAccountContext() }
        }
        replacementSetupPending = NSEvent.modifierFlags.contains(.option) && Launcher.canRestoreReplacement
        if !replacementSetupPending { Task { await retryLaunch() } }
    }

    func continueWithoutReplacementRestore() async {
        guard replacementSetupPending, !replacementSetupBusy, replacementSetupOutcome?.needsRecoveryReview != true else { return }
        replacementSetupPending = false
        await retryLaunch()
    }

    func restoreOnReplacementMac(folder: URL, phrase: String) async {
        guard replacementSetupPending, !replacementSetupBusy, replacementSetupOutcome?.needsRecoveryReview != true,
              !phrase.isEmpty, BackupInspection.acceptsPhrase(phrase) else { return }
        replacementSetupBusy = true
        replacementSetupOutcome = nil
        Launcher.replacementRestoreInProgress = true
        let result = await Task.detached(priority: .userInitiated) { Launcher.restoreReplacement(folder: folder, phrase: phrase) }.value
        replacementSetupBusy = false
        Launcher.replacementRestoreInProgress = false
        replacementSetupOutcome = result
        if result == .restored {
            replacementSetupPending = false
            await retryLaunch()  // normal pipe-protected first owner setup on the restored Core
        }
    }

    /// Opens the owner's identity in the Keychain, then starts the Core. Without an identity the Core is not started, onboarding cannot complete and no composer is shown; "Try again" comes back here.
    func retryLaunch() async {
        await resolveLaunch(allowProvisioning: true)
    }

    /// Session activation is a retry hint, not proof the Keychain unlocked. An automatic retry
    /// may reuse only the existing identity; it must not prompt for access or provision a new key.
    func resumeAfterLocalSessionUnlock() async {
        guard launch == .needsOwnerSignIn, !importingModelPack else { return }
        await resolveLaunch(allowProvisioning: false)
    }

    private func resolveLaunch(allowProvisioning: Bool) async {
        guard !retryingLaunch, !replacementSetupPending else { return }
        retryingLaunch = true
        defer { retryingLaunch = false }
        let resolved = LaunchState.resolveIdentity { try KeyStore.identity(allowProvisioning: allowProvisioning) }
        client = resolved.identity.map { CoreClient(socketPath: socket, signer: $0.signer, clientID: $0.id) }
        if let blocked = resolved.state {
            launch = blocked
            return
        }
        checkAppleAccountContext()
        await startCoreThenRefresh()
    }

    var availability: Availability { Availability(library: !scope.isEmpty, lifeAreas: OwnDomain.allCases.filter { servedRecordDomains.contains($0) }.map { $0.title } + (financeServed ? [SourceNames.title("finance")] : []) + (healthServed ? [SourceNames.title("health")] : []) + (connectionsServed ? ["Connections"] : []) + (webServed ? ["Web"] : []) + (photoGrantID == nil ? [] : [SourceNames.title("photos")])) }

    /// The source types the owner has enabled, in words and as Core names (what is in scope for a question).
    @Published private(set) var platformPermissions: [String: SourcePermission] = [:]
    private var usableGrants: [[String: Any]] {
        SourcePermission.usable(visibleGrants(grants, withholding: withheldGrantIDs), within: platformPermissions)
    }

    private func visibleGrants(_ rows: [[String: Any]], withholding ids: Set<String>) -> [[String: Any]] {
        rows.filter { row in
            guard let id = row["grant_id"] as? String else { return false }
            return !ids.contains(id)
        }
    }
    var scope: [String] { usableGrants.compactMap { $0["source_type"] as? String } }

    func permission(for source: String) -> SourcePermission { platformPermissions[source] ?? .unknown }
    @Published private(set) var reviewingAdminLetter = false

    @Published private var askSources = AskSources()
    @Published private var privateAskBindings: [String: PrivateAskBinding] = [:]

    private func composerGrantID(_ source: String) -> String? {
        let matches = usableGrants.filter { $0["source_type"] as? String == source }
        guard matches.count == 1 else { return nil }
        return matches[0]["grant_id"] as? String
    }

    func pickedDomainGrant(_ domain: PickedDomain) -> String? {
        guard privateSnapshotsAvailable else { return nil }
        return composerGrantID(domain.rawValue)
    }

    var composerSources: [String] {
        askSources.selected(within: scope, documentReview: reviewingAdminLetter).filter { source in
            !AskSources.isPrivateType(source) || privateAskBindings[source]?.permits(draft: question, grantID: composerGrantID(source)) == true
        }
    }

    var canChoosePrivateAskScope: Bool { !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    func clearPrivateAskScope() {
        guard !privateAskBindings.isEmpty else { return }
        privateAskBindings.removeAll()
    }

    func privateAskDraftDidChange() {
        privateAskBindings = privateAskBindings.filter { key, binding in
            binding.permits(draft: question, grantID: composerGrantID(key))
        }
    }

    var composerScopeLine: String {
        let names = composerSources.map { Catalogue.shared.sourceKinds[$0] ?? $0.capitalized }
        return names.isEmpty ? "No sources selected for this question." : "This question: " + names.joined(separator: ", ")
    }

    func setComposerSource(_ source: String, included: Bool) {
        guard !busy, !reviewingAdminLetter else { return }
        if AskSources.isPrivateType(source) {
            if included {
                guard let binding = PrivateAskBinding(draft: question, grantID: composerGrantID(source)) else { return }
                privateAskBindings[source] = binding
            } else {
                privateAskBindings.removeValue(forKey: source)
            }
        }
        askSources.set(source, included: included, within: scope)
    }

    var hasAdminReviewSources: Bool { scope.contains { ["documents", "mail"].contains($0) } }

    @Published private(set) var spaceWorkEpoch = UUID()
    @Published private(set) var spaceWorkNotice: String?

    private var canShowSpaceWork: Bool {
        NSApplication.shared.isActive && !sourceWithdrawalPending && !appleAccountReviewPending
    }

    func readSpaceWork(_ space: ContextSpace) async throws -> SpaceWorkContext {
        guard let client, canShowSpaceWork, space.isAvailable(in: availability), space.askSource != nil else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let result = try await Task.detached { try client.spaceItems(space) }.value
        guard generation.isCurrent(access), canShowSpaceWork, self.client === client, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    private func saveSpaceWork(_ payload: [String: Any]) async -> Bool {
        guard let client, canShowSpaceWork else { return false }
        let access = generation.token()
        do {
            let saved = try await Task.detached { try client.saveSpaceItem(payload) }.value
            guard saved, generation.isCurrent(access), canShowSpaceWork, self.client === client, !Task.isCancelled else { return false }
            spaceWorkEpoch = UUID()
            spaceWorkNotice = "Saved a private link in your Space."
            return true
        } catch { if canShowSpaceWork, generation.isCurrent(access) { spaceWorkNotice = "Atlas couldn’t save that Space link." }; return false }
    }

    func pinOwnedSpaceRecord(_ row: OwnRecord, domain: OwnDomain) async {
        guard selection == .lifeArea(domain.title), domain == .projects || domain == .travel else { return }
        let space: ContextSpace = domain == .projects ? .projects : .travel
        _ = await saveSpaceWork(["space": space.rawValue, "kind": "record", "reference": row.id, "version": row.version])
    }

    var evidenceSpaceTitle: String? {
        guard case .loaded = evidence, let task = evidenceTaskID,
              let turn = turns.first(where: { $0.taskID == task }), let space = spaceForAnswer(turn) else { return nil }
        return space.title
    }

    func pinSpaceEvidence(request: UUID) async -> Bool {
        guard evidenceRequest == request, let task = evidenceTaskID, let selectedCitation,
              case .loaded(let proof) = evidence, let turn = turns.first(where: { $0.taskID == task }),
              let space = spaceForAnswer(turn) else { return false }
        let saved = await saveSpaceWork(["space": space.rawValue, "kind": "answer", "reference": task,
                                         "citation_index": selectedCitation.id, "expected_version": proof.sourceVersionSHA256])
        return saved && evidenceRequest == request && canShowSpaceWork
    }

    func removeSavedSpaceWork(_ space: ContextSpace, item: String) async -> Bool {
        guard let client, canShowSpaceWork else { return false }
        let access = generation.token()
        do {
            let removed = try await Task.detached { try client.removeSpaceItem(space, item: item) }.value
            guard generation.isCurrent(access), self.client === client, canShowSpaceWork, !Task.isCancelled else { return false }
            if removed { spaceWorkEpoch = UUID() }
            return removed
        } catch { return false }
    }

    func previewSpaceRecord(_ space: ContextSpace, reference: String, version: Int) async throws -> SpaceRecordSnippet {
        guard let client, canShowSpaceWork else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let row = try await Task.detached { try client.previewSpaceRecord(space, reference: reference, version: version) }.value
        guard generation.isCurrent(access), canShowSpaceWork, self.client === client, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return row
    }

    func openSavedSpaceAnswer(_ space: ContextSpace, item id: String) async -> Bool {
        guard let client, canShowSpaceWork, selection == .home, !busy, let source = space.askSource, scope.contains(source) else { return false }
        let access = generation.token()
        do {
            let item = try await Task.detached { try client.openSpaceItem(space, item: id) }.value
            guard item.id == id, item.available, item.kind == "answer", let task = item.reference,
                  let title = item.title, let index = item.citationIndex, let fingerprint = item.expectedVersion else { return false }
            let reply = try await Task.detached { (try client.state(task), try client.answer(task)) }.value
            let answer = AnswerView(reply.1)
            guard self.client === client, generation.isCurrent(access), canShowSpaceWork, selection == .home, !busy,
                  !Task.isCancelled, answer.sourceTypes == Set([source]),
                  let cited = answer.citations.first(where: { $0.id == index && $0.sourceVersionSHA256 == fingerprint }) else { return false }
            let turn = Turn(question: title, answer: answer, phase: TaskPhase.from(coreState: reply.0),
                            failure: nil, taskID: task, requestedSources: Set([source]))
            select(.ask)
            presentHistory(turn)
            if let visible = turns.first(where: { $0.taskID == task }) {
                Task { @MainActor [weak self] in
                    guard let self, self.selection == .ask, self.generation.isCurrent(access) else { return }
                    await self.showEvidence(turn: visible, citation: cited)
                }
            }
            return true
        } catch { return false }
    }

    func canDraftFromSpace(_ space: ContextSpace) -> Bool {
        guard selection == .home, !busy, !reviewingAdminLetter, !voiceState.isListening, voiceState != .asking,
              !voiceState.needsReview, AskDraft.trimmed(question).isEmpty,
              space.isAvailable(in: availability), let source = space.askSource else { return false }
        return space.askPrompt != nil && scope.contains(source)
    }

    func draftFromSpace(_ space: ContextSpace) {
        guard NSApplication.shared.isActive, canDraftFromSpace(space), let source = space.askSource,
              let prompt = space.askPrompt else { return }
        clearPrivateAskScope()
        askSources = AskSources(only: AskSources.isPrivateType(source) ? [] : [source])
        question = prompt
        select(.ask)
    }

    func prepareRecordReview(_ record: OwnRecord, domain: OwnDomain) {
        guard !busy, question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, hasAdminReviewSources else { return }
        question = domain == .projects ? ProjectReview.question(for: record) : AdminCorrespondence.question(for: record)
        reviewingAdminLetter = true
        select(.ask)
    }

    func clearAdminReview() {
        guard !busy else { return }
        reviewingAdminLetter = false
        question = ""
    }

    var scopeLine: String {
        let names = scope.map { Catalogue.shared.sourceKinds[$0] ?? $0.capitalized }
        return names.isEmpty ? "No sources are enabled." : "Searching: " + names.joined(separator: ", ")
    }

    func spaceForAnswer(_ turn: Turn) -> ContextSpace? {
        guard selection == .ask, turn.phase?.isTerminal == true, let answer = turn.answer,
              let original = turn.requestedSources, !answer.citations.isEmpty, answer.sourceTypes == original else { return nil }
        return ContextSpace.forAnswer(scope: original, current: Set(scope), availability: availability)
    }

    func openAnswerSpace(_ turn: Turn) {
        guard NSApplication.shared.isActive, let current = turns.first(where: { $0.id == turn.id }),
              let space = spaceForAnswer(current), let destination = space.destination else { return }
        select(destination)
        spaceOrigin = (turn.id, destination, generation.token())
    }

    var canReturnToSpaceQuestion: Bool {
        guard let origin = spaceOrigin, selection == origin.destination, generation.isCurrent(origin.generation) else { return false }
        return turns.contains { turn in
            turn.id == origin.turn && turn.answer != nil && turn.requestedSources?.isSubset(of: Set(scope)) == true
        }
    }

    func returnToSpaceQuestion() {
        guard canReturnToSpaceQuestion, let origin = spaceOrigin else { return }
        spaceReturnFocus = origin.turn
        select(.ask)
    }

    func takeSpaceReturnFocus() -> UUID? {
        defer { spaceReturnFocus = nil }
        return spaceReturnFocus
    }

    var canNavigateWorkspace: Bool {
        launch == .ready && !needsGetStarted && !replacementSetupPending && !importingModelPack
            && !sourceWithdrawalPending && !appleAccountReviewPending && approval == nil
    }

    func navigateWorkspace(_ destination: Destination) {
        guard canNavigateWorkspace, Sidebar.destinations(availability).contains(destination) else { return }
        select(destination)
    }

    func select(_ destination: Destination) {
        pendingWorkspaceKey = nil  // an explicit navigation beats an in-flight launch restore
        if spaceOrigin?.destination != destination { spaceOrigin = nil }
        if destination != .ask { spaceReturnFocus = nil }
        selection = destination
        UserDefaults.standard.set(destination.restorationKey, forKey: Self.selectionKey)
    }

    /// Reopen only a surface present after live capability and permission discovery on this installation.
    private func settleLaunchWorkspace() {
        guard canNavigateWorkspace, let key = pendingWorkspaceKey else { return }
        select(Sidebar.restored(key, in: availability))
    }

    /// Access can disappear while a window is open. Do not retain a stale pane or reopen it when permissions return.
    func reconcileWorkspaceNavigation() {
        guard canNavigateWorkspace, !Sidebar.destinations(availability).contains(selection) else { return }
        closeEvidence()
        select(.home)
    }

    func openPastQuestionsFromHome() {
        guard selection == .home else { return }
        historyExpanded = true
        select(.ask)
    }

    var homeContinuityAvailable: Bool {
        selection == .home && canNavigateWorkspace && NSApplication.shared.isActive
    }

    var homeContinuityStamp: [String] {
        guard homeContinuityAvailable else { return [] }
        return ["current"] + scope.sorted().compactMap(composerGrantID)
    }

    private func readHomeConversations() async -> HistoryPage? {
        guard let client, homeContinuityAvailable else { return nil }
        let access = generation.token(), historyAccess = historyGeneration.token()
        let result = await HistoryRunner.load(client: client, query: "", scope: .active)
        guard !Task.isCancelled, self.client === client, homeContinuityAvailable,
              generation.isCurrent(access), historyGeneration.isCurrent(historyAccess),
              case .loaded(let page) = result else { return nil }
        return page
    }

    func homeContinuity() async -> [HistoryEntry] {
        guard let page = await readHomeConversations() else { return [] }
        return HomeContinuity.entries(page, permitted: Set(scope))
    }

    func reopenFromHome(_ selected: HistoryEntry) async -> Bool {
        guard !busy, let page = await readHomeConversations(), !busy, homeContinuityAvailable,
              let current = HomeContinuity.entries(page, permitted: Set(scope)).first(where: { $0.id == selected.id }),
              current.question == selected.question else { return false }
        select(.ask)
        await openHistory(current)
        return true
    }

    /// The dashboard sees a count, never an action payload or draft title.
    func homePendingApprovalCount() async throws -> Int {
        guard let client, selection == .home, !appleAccountReviewPending, !sourceWithdrawalPending else {
            throw AtlasError.core(code: "source_denied")
        }
        let access = generation.token()
        let found = try await Task.detached { try client.pendingApprovals() }.value
        guard self.client === client, selection == .home, generation.isCurrent(access), !appleAccountReviewPending,
              !sourceWithdrawalPending, NSApplication.shared.isActive, !Task.isCancelled else {
            throw AtlasError.core(code: "source_denied")
        }
        return found.items.filter { $0.expiresAt > .now }.count
    }

    // MARK: launch and consent

    func startCoreThenRefresh() async {
        launch = .startingCore
        let dataDir = support.appendingPathComponent("core").path, sock = socket
        let holdAppleSources = appleAccountReviewPending
        do { try await Task.detached { try Launcher.shared.start(dataDir: dataDir, socket: sock, holdAppleSources: holdAppleSources) }.value } catch {
            if case .local(let text)? = error as? AtlasError { launch = LaunchState.from(launchError: text) } else { launch = .coreUnavailable(UnavailableReason.coreUnreachable.message) }
            return
        }
        guard await refreshConsent(allowBootstrap: true) else { return }
        await restoreAppleAccountReview()
        launch = .ready
        await loadCapabilities()
        if await prepareBundledModelOnFirstLaunch() { return }
        monitorHostResources()
        await loadSettings()
        guard launch == .ready, !Task.isCancelled else { return }
        settleLaunchWorkspace()
        await loadHistory()
        await loadBackgroundQuestions()
        await openQueuedBanner()
    }

    @discardableResult
    func refreshConsent(allowBootstrap: Bool = false) async -> Bool {
        guard let client else { return false }
        let token = generation.token()
        let code = allowBootstrap ? Launcher.bootstrapCode : nil
        do {
            let state = try await LaunchState.readOwnerConsent(canEnrol: code != nil, read: {
                try await Task.detached { try client.consent() }.value
            }, enrol: {
                try await Task.detached { try client.enrolSelf(bootstrapCode: code) }.value
                Launcher.shared.forgetCode()
            })
            guard generation.isCurrent(token), self.client === client else { return false }
            guard let rows = state["grants"] as? [[String: Any]] else { throw AtlasError.core(code: "internal_error") }
            reconcileStoredWithdrawals(rows)
            let active = rows.filter { ($0["revoked"] as? Bool) == false }
            reconcileGrants(active, platform: SourcePermission.states(in: state))
            recordPermissionGuide(state)
            onboardingSources = Set(((state["sources"] as? [[String: Any]]) ?? []).compactMap { $0["source_type"] as? String })
            needsGetStarted = GetStartedFlow.needsGetStarted(completedOnce: UserDefaults.standard.bool(forKey: Self.completedKey))
            return true
        } catch {
            guard generation.isCurrent(token), self.client === client else { return false }
            let message: String
            if case .core(let reason)? = error as? AtlasError, ["unauthenticated", "forbidden"].contains(reason) {
                lockAfterOwnerRefusal()
                return false
            } else {
                message = UnavailableReason.coreUnreachable.message
            }
            launch = .coreUnavailable(message)
            return false
        }
    }

    /// A clean profile may set up its signed offline model once per recently shipped manifest.
    /// An interrupted attempt stays manual for the same pack; a repaired bundle may retry automatically.
    private func prepareBundledModelOnFirstLaunch() async -> Bool {
        guard needsGetStarted, localModelSetupState == .noneInstalled, !importingModelPack, !savingSetup,
              !busy, approval == nil, !appleAccountReviewPending, !sourceWithdrawalPending,
              let pack = Launcher.offlineModelPack, let attempt = Launcher.bundledPackAttemptID(pack) else { return false }
        let attempted = UserDefaults.standard.stringArray(forKey: Self.bundledModelAttemptKey) ?? []
        guard !attempted.contains(attempt) else { return false }
        UserDefaults.standard.set(Array((attempted + [attempt]).suffix(64)), forKey: Self.bundledModelAttemptKey)
        await importModelPack(from: pack)
        // Import restarts Core only after preflight; the reserved manifest ID prevents re-entry on that restart.
        return hasLocalModel
    }

    func dismissModelPackMessage() { modelPackMessage = nil }

    var offersModelGenerationSwitch: Bool {
        guard Launcher.canImportModelPack else { return false }
        let path = support.appendingPathComponent("core/models.recovery")
        let values = try? path.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        return values?.isDirectory == true && values?.isSymbolicLink == false
    }

    func importModelPack(from folder: URL, replacing: Bool = false) async {
        let suitable = replacing ? (localModelSetupState == .installed || localModelSetupState == .otherModelOnly)
                                 : localModelSetupState == .noneInstalled
        guard offersModelPackImport, launch == .ready, !busy, approval == nil, !importingModelPack, !savingSetup,
              !appleAccountReviewPending, !sourceWithdrawalPending, suitable, let client else { return }
        let access = generation.token()
        importingModelPack = true
        Launcher.modelPackInProgress = true
        modelPackMessage = nil
        modelPackProgress = "Checking the signed model and available storage…"
        defer {
            modelPackProgress = nil
            Launcher.modelPackInProgress = false
            importingModelPack = false
        }
        let dataDir = support.appendingPathComponent("core")
        let (preflight, reviewed) = await Task.detached { () -> (ModelPackOutcome, String?) in
            guard let review = Launcher.modelPackReviewFingerprint(folder) else { return (.invalidPack, nil) }
            return (Launcher.installModelPack(from: folder, into: dataDir, reviewedFingerprint: review, preflight: true, replacing: replacing), review)
        }.value
        guard self.client === client, generation.isCurrent(access), !Task.isCancelled,
              !busy, approval == nil, !appleAccountReviewPending, !sourceWithdrawalPending else { return }
        guard preflight == .eligible, let reviewed else {
            modelPackMessage = preflight.message(visibleAfterRestart: false)
            return
        }
        modelPackProgress = "Checking that this model can answer locally before enabling it…"
        let current = await Task.detached { Launcher.modelPackReviewFingerprint(folder) }.value
        guard self.client === client, generation.isCurrent(access), !Task.isCancelled,
              !busy, approval == nil, !appleAccountReviewPending, !sourceWithdrawalPending else { return }
        guard current == reviewed else {
            modelPackMessage = ModelPackOutcome.reviewedPackChanged.message(visibleAfterRestart: false)
            return
        }
        let outcome = await Task.detached {
            Launcher.shared.stop()
            return Launcher.installModelPack(from: folder, into: dataDir, reviewedFingerprint: reviewed, replacing: replacing)
        }.value
        modelPackProgress = "Restarting Atlas and checking the model…"
        capabilities = .idle  // never infer readiness from the pre-restart registry
        await startCoreThenRefresh()
        modelPackMessage = outcome.message(visibleAfterRestart: launch == .ready && hasLocalModel)
    }

    func selectAlternateLocalModel() async {
        guard offersModelGenerationSwitch, launch == .ready, !busy, approval == nil, !importingModelPack,
              !savingSetup, !appleAccountReviewPending, !sourceWithdrawalPending else { return }
        importingModelPack = true
        Launcher.modelPackInProgress = true
        modelPackMessage = nil
        modelPackProgress = "Verifying the alternate model before switching…"
        defer {
            modelPackProgress = nil
            Launcher.modelPackInProgress = false
            importingModelPack = false
        }
        let dataDir = support.appendingPathComponent("core")
        let result = await Task.detached {
            Launcher.shared.stop()
            return Launcher.switchModelGeneration(in: dataDir)
        }.value
        modelPackProgress = "Restarting Atlas and checking the active model…"
        capabilities = .idle
        await startCoreThenRefresh()
        modelPackMessage = result == .installed && launch == .ready && hasLocalModel
            ? "Atlas is using the other verified model generation." : result.message(visibleAfterRestart: false)
    }

    var onboardingEnabled: Set<String> {
        Set(grants.compactMap { row in
            row["revoked"] as? Bool == false ? row["source_type"] as? String : nil
        })
    }

    /// The owner's first-run choice. Nothing chosen means no request to the Core and so no grant; the choice (even an empty one) is remembered so Get Started is not shown again.
    func complete(_ choice: GetStartedChoice) async {
        guard let client, launch == .ready, needsGetStarted, !savingSetup, !importingModelPack else { return }
        savingSetup = true
        defer { savingSetup = false }
        failure = nil
        if let sources = GetStartedFlow.request(for: choice, alreadyEnabled: onboardingEnabled) {
            guard Set(sources).isSubset(of: onboardingSources) else {
                failure = "One of the selected sources is no longer available. Review your choices and try again."
                return
            }
            do {
                _ = try await Task.detached { try client.enable(sources) }.value
            } catch {
                guard self.client === client else { return }
                failure = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
                return
            }
        }
        // Persist completion only after a signed read confirms this Core is still the owner's.
        guard self.client === client, await refreshConsent(), self.client === client else { return }
        UserDefaults.standard.set(true, forKey: Self.completedKey)
        needsGetStarted = false
        await loadSettings()
    }

    // MARK: finance and turning sources on

    func readFinanceEvidence(month: String, currency: String, cursor: String?, grant: String) async throws -> FinanceMonthEvidence? {
        guard let client, financeGrantID == grant, FinanceMonthEvidence.matches(month: month, currency: currency) else { return nil }
        let token = generation.token()
        let raw = try await Task.detached { try client.financeMonthEvidence(month: month, currency: currency, cursor: cursor) }.value
        guard generation.isCurrent(token), self.client === client, financeGrantID == grant, !Task.isCancelled else { return nil }
        return FinanceMonthEvidence.decode(raw, month: month, currency: currency)
    }

    func readFinanceArchive(_ archive: FinanceArchiveKind, cursor: String?, grant: String) async throws -> FinanceArchivePage? {
        guard let client, financeGrantID == grant, NSApplication.shared.isActive,
              !sourceWithdrawalPending, !appleAccountReviewPending else { return nil }
        let access = generation.token()
        let raw = try await Task.detached { try client.financeArchive(archive, cursor: cursor) }.value
        guard generation.isCurrent(access), self.client === client, financeGrantID == grant, NSApplication.shared.isActive,
              !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled else { return nil }
        return FinanceArchivePage.decode(raw, expecting: archive, cursor: cursor)
    }

    func loadFinance() async {
        guard let client else { return }
        let token = generation.token()
        finance = .loading
        do {
            let response = try await Task.detached { try client.financeSummary() }.value
            guard generation.isCurrent(token), self.client === client else { return }
            financeServed = true
            finance = FinanceOutcome.from(response)
        } catch AtlasError.core(let code) where code == "not_found" {
            guard generation.isCurrent(token), self.client === client else { return }
            financeServed = false
            finance = .unavailable(.notAvailableYet)
        } catch {
            guard generation.isCurrent(token), self.client === client else { return }
            finance = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    func selectHealthPeriod(_ period: HealthPeriod) {
        guard period != healthPeriod else { return }
        healthPeriod = period
        healthLoadID = UUID()
        health = .loading
        Task { await loadHealth() }
    }

    func loadHealth() async {
        guard let client else { return }
        let token = generation.token(), request = UUID(), period = healthPeriod
        healthLoadID = request
        health = .loading
        do {
            let response = try await Task.detached { try client.healthSummary(period: period) }.value
            guard generation.isCurrent(token), self.client === client, healthLoadID == request else { return }
            healthServed = true
            health = HealthOutcome.from(response, requested: period)
        } catch AtlasError.core(let code) where code == "not_found" {
            guard generation.isCurrent(token), self.client === client, healthLoadID == request else { return }
            healthServed = false
            health = .unavailable(.notAvailableYet)
        } catch {
            guard generation.isCurrent(token), self.client === client, healthLoadID == request else { return }
            health = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    func loadWeb() async {
        guard let client, !webPermissionsBusy else { return }
        let ticket = UUID(), access = generation.token()
        webPermissionsRequest = ticket
        func current() -> Bool { self.client === client && webPermissionsRequest == ticket && generation.isCurrent(access) && !Task.isCancelled }
        do {
            let raw = try await Task.detached { try client.webHosts() }.value
            guard current() else { return }
            webHosts = WebOutcome.hosts(raw)
            webServed = true
        } catch AtlasError.core(let code) where code == "not_found" {
            guard current() else { return }
            webServed = false
            webHosts = .idle
        } catch {
            if current() { webHosts = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
        }
    }

    func addWebHost(_ host: String) async -> Bool {
        await changeWebHost(host, remove: false)
    }

    func removeWebHost(_ host: String) async {
        _ = await changeWebHost(host, remove: true)
    }

    private func changeWebHost(_ host: String, remove: Bool) async -> Bool {
        guard let client, canReadPublicResult(in: .lifeArea("Web")), !webPermissionsBusy, WebOutcome.hostProblem(host) == nil else { return false }
        clearWebRead()
        let name = host.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let ticket = UUID(), access = generation.token()
        webPermissionsRequest = ticket
        webPermissionsBusy = true
        defer { if webPermissionsRequest == ticket { webPermissionsBusy = false } }
        func current() -> Bool {
            self.client === client && webPermissionsRequest == ticket && generation.isCurrent(access)
                && canReadPublicResult(in: .lifeArea("Web")) && !Task.isCancelled
        }
        do {
            let raw = try await Task.detached {
                if remove { return try client.removeWebHost(name) }
                return try client.addWebHost(name)
            }.value
            guard current(), let hosts = raw["hosts"] as? [String], hosts.contains(name) != remove else { return false }
            webHosts = WebOutcome.hosts(raw)
            return true
        } catch {
            if current() {
                if case .core(let code)? = error as? AtlasError { webMessage = WebOutcome.message(forCoreCode: code) }
                else { webMessage = Catalogue.shared.error("internal_error") }
            }
            return false
        }
    }

    func clearWebRead() {
        webRequest = UUID()
        webReading = false
        webPage = nil
        webMessage = nil
    }

    /// One explicitly requested page. Late replies cannot repopulate the view after navigation, editing or a permission change.
    func readWebPage(_ address: String) async {
        guard let client, canReadPublicResult(in: .lifeArea("Web")), !webReading, !webPermissionsBusy else { return }
        clearWebRead()
        let id = webRequest, access = generation.token()
        webReading = true
        let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
        defer { if webRequest == id { webReading = false } }
        do {
            let raw = try await Task.detached { try client.readWebPage(url, includeFormOutline: true) }.value
            guard webRequest == id, self.client === client, generation.isCurrent(access), canReadPublicResult(in: .lifeArea("Web")) else { return }
            guard let host = URLComponents(string: url)?.host?.lowercased() else { return }
            webPage = WebOutcome.page(raw, expectedHost: host)
            if webPage == nil { webMessage = "Atlas couldn’t read a usable page." }
        } catch {
            guard webRequest == id, self.client === client, generation.isCurrent(access), canReadPublicResult(in: .lifeArea("Web")) else { return }
            if case .core(let code)? = error as? AtlasError { webMessage = WebOutcome.message(forCoreCode: code) }
            else { webMessage = Catalogue.shared.error("internal_error") }
        }
    }

    func searchWikipedia(_ exact: WikipediaSearchReview, request: UUID) async throws -> WebPageView {
        guard let client, canReadPublicResult(in: .lifeArea("Web")), !webPermissionsBusy, !Task.isCancelled,
              case .loaded(let hosts) = webHosts, WikipediaSearchReview(exact.query, hosts: hosts) == exact else {
            throw AtlasError.core(code: "forbidden")
        }
        let access = generation.token(), permission = webPermissionsRequest
        let raw = try await Task.detached { try client.searchWikipedia(query: exact.query, requestID: request) }.value
        guard self.client === client, generation.isCurrent(access), webPermissionsRequest == permission,
              canReadPublicResult(in: .lifeArea("Web")), !Task.isCancelled else { throw AtlasError.core(code: "forbidden") }
        guard let result = WebOutcome.page(raw, expectedHost: WikipediaSearchReview.host) else {
            throw AtlasError.core(code: "internal_error")
        }
        return result
    }

    func stopWikipedia(_ request: UUID) async {
        guard let client else { return }
        _ = try? await Task.detached { try client.stopWikipedia(requestID: request) }.value
    }

    func readWebComparisonPage(_ address: String) async throws -> WebPageView {
        guard let client, canReadPublicResult(in: .lifeArea("Web")), !webPermissionsBusy, !Task.isCancelled,
              case .loaded(let hosts) = webHosts, WebOutcome.problem(address: address, hosts: hosts) == nil,
              let host = URLComponents(string: address)?.host?.lowercased() else {
            throw AtlasError.core(code: "forbidden")
        }
        let access = generation.token(), permission = webPermissionsRequest
        let raw = try await Task.detached { try client.readWebPage(address) }.value
        guard self.client === client, generation.isCurrent(access), webPermissionsRequest == permission,
              canReadPublicResult(in: .lifeArea("Web")), !Task.isCancelled else {
            throw AtlasError.core(code: "forbidden")
        }
        guard let page = WebOutcome.page(raw, expectedHost: host) else { throw AtlasError.core(code: "internal_error") }
        return page
    }

    func resolveLocalTime(_ minute: String, zone: String) async throws -> LocalTimePreview {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        return try await Task.detached { try client.resolveLocalTime(minute, zone: zone) }.value
    }

    func saveHealthReading(_ reading: [String: String]) async -> String? {
        guard let client, scope.contains("health") else { return "Turn on Health before saving a reading." }
        do {
            let response = try await Task.detached { try client.saveHealthReading(reading) }.value
            guard ["saved", "already_saved"].contains(response["status"] as? String ?? ""),
                  response["id"] as? String == reading["id"] else { return "Atlas couldn’t confirm the reading was saved." }
            await loadHealth()
            return nil
        } catch {
            return (error as? AtlasError)?.message ?? "Atlas couldn’t confirm the reading was saved."
        }
    }

    var photoGrantID: String? {
        usableGrants.first(where: { ($0["source_type"] as? String) == "photos" })?["grant_id"] as? String
    }

    func readPhotoTimeline(month: String, kind: String, favourites: Bool) async throws -> PhotoTimeline {
        try await readPhotoPage(month: month, kind: kind, favourites: favourites, cursor: nil)
    }

    func readPhotoPage(month: String, kind: String, favourites: Bool, cursor: String?) async throws -> PhotoTimeline {
        try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: cursor, item: nil)
    }

    private func readPhotoSlice(month: String, kind: String, favourites: Bool, cursor: String?, item: String?, takenAt: Date? = nil) async throws -> PhotoTimeline {
        guard let client, let grant = photoGrantID else { throw AtlasError.core(code: "source_denied") }
        let raw = try await Task.detached { try client.photoTimeline(month: month, kind: kind, favourites: favourites, cursor: cursor, item: item, takenAt: takenAt) }.value
        guard self.client === client, photoGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        let timeline = try PhotoTimeline.decode(raw)
        guard timeline.matches(month: month, kind: kind, favourites: favourites),
              item == nil || timeline.rows.allSatisfy({ $0.id == item && (takenAt == nil || $0.takenAt == takenAt) }) else {
            throw AtlasError.core(code: "internal_error")
        }
        return timeline
    }

    func readLocalPhotoPreview(row: PhotoTimeline.Row, month: String, kind: String, favourites: Bool, fullSize: Bool, unadjusted: Bool) async throws -> NSImage? {
        guard let grant = photoGrantID else { throw AtlasError.core(code: "source_denied") }
        let before = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        guard before.rows.contains(row), photoGrantID == grant, !Task.isCancelled else { return nil }
        let worker = Task.detached(priority: .userInitiated) { LocalPhotoPreview.image(for: row, fullSize: fullSize, unadjusted: unadjusted) }
        let image = await withTaskCancellationHandler { await worker.value } onCancel: { worker.cancel() }
        guard let image, !Task.isCancelled, photoGrantID == grant else { return nil }
        let after = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        return after.rows.contains(row) && photoGrantID == grant && LocalPhotoPreview.allowed && !Task.isCancelled ? image : nil
    }

    func describeLocalPhoto(row: PhotoTimeline.Row, month: String, kind: String, favourites: Bool) async throws -> [IngredientPhoto.VisualTopic]? {
        guard let grant = photoGrantID, row.kind == "photo" else { return nil }
        let before = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        guard before.rows.contains(row), photoGrantID == grant, !Task.isCancelled else { return nil }
        let worker = Task.detached(priority: .userInitiated) { try LocalPhotoPreview.topics(for: row) }
        let topics = try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
        guard let topics, !Task.isCancelled, photoGrantID == grant else { return nil }
        let after = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        return after.rows.contains(row) && photoGrantID == grant && LocalPhotoPreview.allowed && !Task.isCancelled ? topics : nil
    }

    func prepareOriginalPhoto(row: PhotoTimeline.Row, month: String, kind: String, favourites: Bool) async throws -> (original: LocalPhotoPreview.OriginalPhoto, grantID: String)? {
        guard let grant = photoGrantID, row.kind == "photo" else { return nil }
        let before = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        guard before.rows.contains(row), photoGrantID == grant, !Task.isCancelled else { return nil }
        let worker = Task.detached(priority: .userInitiated) { LocalPhotoPreview.original(for: row) }
        let original = await withTaskCancellationHandler { await worker.value } onCancel: { worker.cancel() }
        guard let original, !Task.isCancelled, photoGrantID == grant else { return nil }
        let after = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        return after.rows.contains(row) && photoGrantID == grant && LocalPhotoPreview.allowed && !Task.isCancelled ? (original, grant) : nil
    }

    func exportPhotoStillAllowed(row: PhotoTimeline.Row, month: String, kind: String, favourites: Bool, expectedGrant: String) async throws -> Bool {
        guard photoGrantID == expectedGrant else { return false }
        let latest = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        return latest.rows.contains(row) && photoGrantID == expectedGrant && LocalPhotoPreview.allowed && !Task.isCancelled
    }

    func readLocalVideo(row: PhotoTimeline.Row, month: String, kind: String, favourites: Bool) async throws -> URL? {
        guard let grant = photoGrantID, row.kind == "video" else { return nil }
        let before = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        guard before.rows.contains(row), photoGrantID == grant, !Task.isCancelled else { return nil }
        let worker = Task.detached(priority: .userInitiated) { await LocalPhotoPreview.videoURL(for: row) }
        let url = await withTaskCancellationHandler { await worker.value } onCancel: { worker.cancel() }
        guard let url, url.isFileURL, !Task.isCancelled, photoGrantID == grant else { return nil }
        let after = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        return after.rows.contains(row) && photoGrantID == grant && LocalPhotoPreview.allowed && !Task.isCancelled ? url : nil
    }

    func checkPhotoRow(_ row: PhotoTimeline.Row, month: String, kind: String, favourites: Bool) async throws -> Bool {
        guard let grant = photoGrantID else { return false }
        let snapshot = try await readPhotoSlice(month: month, kind: kind, favourites: favourites, cursor: nil, item: row.id, takenAt: row.takenAt)
        return snapshot.rows.contains(row) && photoGrantID == grant && LocalPhotoPreview.allowed && !Task.isCancelled
    }

    func clearPhotoTopicIndex() async -> Bool { await PhotoArchiveTopicCache.shared.purge(root: photoCacheDirectory) }

    func scanWholePhotoArchive(
        month: String, favourites: Bool, wanted: PhotoTopicQuery, rememberTopics: Bool, progress: @escaping @MainActor @Sendable (Int, Int) -> Void
    ) async throws -> LocalPhotoPreview.ArchiveReport {
        guard let grant = photoGrantID else { throw AtlasError.core(code: "source_denied") }
        let epoch = generation.token()
        _ = try await readPhotoSlice(month: month, kind: "photo", favourites: favourites, cursor: nil, item: nil)
        func stillAllowed() -> Bool {
            photoGrantID == grant && generation.isCurrent(epoch) && !sourceWithdrawalPending
                && !appleAccountReviewPending && NSApplication.shared.isActive && !Task.isCancelled
        }
        guard stillAllowed() else { throw AtlasError.core(code: "source_denied") }
        let cache = rememberTopics ? (try? await PhotoArchiveTopicCache.shared.begin(root: photoCacheDirectory, grant: grant)) : nil
        guard stillAllowed() else {
            if let cache { await PhotoArchiveTopicCache.shared.finish(cache) }
            throw AtlasError.core(code: "source_denied")
        }
        let authorization: @Sendable () async -> Bool = { [weak self] in
            await self?.photoArchiveAllowed(grant: grant, epoch: epoch) == true
        }
        let worker = Task.detached(priority: .utility) {
            try await LocalPhotoPreview.searchArchive(month: month, favourites: favourites, wanted: wanted, cache: cache,
                authorized: authorization, progress: { checked, total in await progress(checked, total) })
        }
        let result: LocalPhotoPreview.ArchiveReport
        do {
            result = try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
        } catch {
            if let cache { await PhotoArchiveTopicCache.shared.finish(cache) }
            throw error
        }
        if let cache { await PhotoArchiveTopicCache.shared.finish(cache) }
        do {
            _ = try await readPhotoSlice(month: month, kind: "photo", favourites: favourites, cursor: nil, item: nil)
            guard stillAllowed(), result.witness.unchanged, LocalPhotoPreview.allowed else { throw AtlasError.core(code: "source_denied") }
            return result
        } catch {
            result.witness.stop()
            throw error
        }
    }

    private func photoArchiveAllowed(grant: String, epoch: Int) -> Bool {
        photoGrantID == grant && generation.isCurrent(epoch) && !sourceWithdrawalPending
            && !appleAccountReviewPending && NSApplication.shared.isActive && !Task.isCancelled
    }

    var financeGrantID: String? {
        usableGrants.first(where: { ($0["source_type"] as? String) == "finance" })?["grant_id"] as? String
    }

    func saveFinanceEntry(_ entry: [String: String]) async throws {
        guard let client, let grant = financeGrantID else { throw AtlasError.core(code: "source_denied") }
        let receipt = try await Task.detached { try client.saveFinanceEntry(entry) }.value
        guard self.client === client, financeGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        guard receipt["id"] as? String == entry["id"], ["saved", "already_saved"].contains(receipt["status"] as? String ?? "")
        else { throw AtlasError.core(code: "internal_error") }
        await loadFinance()
    }

    func removeFinanceEntry(_ id: String) async throws {
        guard let client, let grant = financeGrantID else { throw AtlasError.core(code: "source_denied") }
        let receipt = try await Task.detached { try client.removeFinanceEntry(id) }.value
        guard self.client === client, financeGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        guard receipt["id"] as? String == id, ["removed", "already_removed"].contains(receipt["status"] as? String ?? "")
        else { throw AtlasError.core(code: "internal_error") }
        await loadFinance()
    }

    func changeBillPayment(_ id: String, review: String, confirm: Bool, expectedGrant: String) async throws {
        guard let client, financeGrantID == expectedGrant else { throw AtlasError.core(code: "source_denied") }
        let receipt = try await Task.detached { try client.changeBillPayment(id, review: review, confirm: confirm) }.value
        guard self.client === client, financeGrantID == expectedGrant else { throw AtlasError.core(code: "source_denied") }
        guard receipt["id"] as? String == id, receipt["payment_state"] as? String == (confirm ? "confirmed" : "not_confirmed")
        else { throw AtlasError.core(code: "internal_error") }
        await loadFinance()
    }

    func removePlannedBill(_ id: String, expectedGrant: String) async throws {
        guard financeGrantID == expectedGrant else { throw AtlasError.core(code: "source_denied") }
        try await removeFinanceEntry(id)
    }

    var healthGrantID: String? {
        usableGrants.first(where: { ($0["source_type"] as? String) == "health" })?["grant_id"] as? String
    }

    func readWellnessPlan() async throws -> WellnessPlan {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let result = try await Task.detached { try client.wellnessPlan() }.value
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func saveWellnessPlan(_ draft: WellnessPlan) async throws -> WellnessPlan {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let result = try await Task.detached { try client.saveWellnessPlan(draft) }.value
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func readMedicationNotes(before: String?) async throws -> MedicationLog {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let response = try await Task.detached { try client.medicationLog(before: before) }.value
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        return try MedicationLog.decode(response)
    }

    func saveMedicationNote(_ entry: [String: String]) async throws {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let response = try await Task.detached { try client.saveMedicationNote(entry) }.value
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        guard response["id"] as? String == entry["id"], ["saved", "already_saved"].contains(response["status"] as? String ?? "")
        else { throw AtlasError.core(code: "internal_error") }
    }

    func removeMedicationNote(_ id: String) async throws {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let response = try await Task.detached { try client.removeMedicationNote(id) }.value
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        guard response["id"] as? String == id, ["removed", "already_removed"].contains(response["status"] as? String ?? "")
        else { throw AtlasError.core(code: "internal_error") }
    }

    func importAppleHealthExport(from url: URL, first: String, last: String) async throws -> AppleHealthImportReceipt {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let receipt = try await Task.detached {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            return try client.importAppleHealthExport(path: url.path, first: first, last: last)
        }.value
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        await loadHealth()
        guard self.client === client, healthGrantID == grant else { throw AtlasError.core(code: "source_denied") }
        return receipt
    }

    func importHealthCSV(from url: URL) async throws -> Int {
        guard let client, let grant = healthGrantID else { throw AtlasError.core(code: "source_denied") }
        let token = generation.token()
        let bytes = try await Task.detached { try SelectedFileSnapshot.read(url, maxBytes: 16_384) }.value
        guard let csv = String(data: bytes, encoding: .utf8) else { throw AtlasError.core(code: "invalid_request") }
        guard self.client === client, healthGrantID == grant, generation.isCurrent(token), !Task.isCancelled
        else { throw AtlasError.core(code: "source_denied") }
        let count = try await Task.detached { try client.importHealthCSV(csv) }.value
        guard self.client === client, healthGrantID == grant, generation.isCurrent(token), !Task.isCancelled
        else { throw AtlasError.core(code: "source_denied") }
        await loadHealth()
        guard self.client === client, healthGrantID == grant, generation.isCurrent(token), !Task.isCancelled
        else { throw AtlasError.core(code: "source_denied") }
        return count
    }

    func checkIngredientLabel(_ label: String, exclusions: [String]) async throws -> IngredientCheck {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        return try await Task.detached { try client.ingredientCheck(label: label, exclusions: exclusions) }.value
    }

    func readPurchasePreview(_ quoteID: String) async throws -> PurchasePreview {
        guard let client else { throw AtlasError.core(code: "not_found") }
        let proposal = try await Task.detached { try client.shoppingPurchasePreview(quoteID) }.value
        guard self.client === client, !Task.isCancelled else { throw AtlasError.core(code: "conflict") }
        return proposal
    }

    func readBookingPreview(_ quoteID: String) async throws -> TravelBookingPreview {
        guard let client else { throw AtlasError.core(code: "not_found") }
        let preview = try await Task.detached { try client.travelBookingPreview(quoteID) }.value
        guard self.client === client else { throw AtlasError.core(code: "not_found") }
        return preview
    }

    func travelBookingPlan(_ plan: TravelBookingPlan, applying review: TravelBookingPlanResult.Review?) async throws -> TravelBookingPlanResult {
        guard let client, !connectorChanges.contains("travel"), !appleAccountReviewPending,
              !sourceWithdrawalPending, NSApp.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token(), epoch = travelConnectionEpoch
        let result = try await Task.detached { try client.travelBookingPlan(plan, applying: review) }.value
        guard self.client === client, generation.isCurrent(access), epoch == travelConnectionEpoch,
              !connectorChanges.contains("travel"), !appleAccountReviewPending, !sourceWithdrawalPending else {
            throw AtlasError.core(code: "source_denied")
        }
        return result
    }

    func closeTravelWorkflowReview(_ id: String) async {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending else { return }
        _ = try? await Task.detached { try client.declineApproval(id) }.value
    }

    func compareTrips(_ quotes: Data) async throws -> TripComparison {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        return try await Task.detached { try client.compareTrips(quotes) }.value
    }

    func previewStatementReconciliation(from url: URL) async throws -> StatementReconciliation {
        guard let client else { throw AtlasError.core(code: "not_found") }
        let token = generation.token()
        let result = try await Task.detached {
            try client.reconcileStatement(SelectedFileSnapshot.read(url, maxBytes: 64 * 1024))
        }.value
        guard self.client === client, generation.isCurrent(token) else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func previewSportsSchedule(from url: URL) async throws -> SportsSchedulePreview {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        let token = generation.token()
        let snapshot = try await Task.detached {
            try client.sportsSchedule(SelectedFileSnapshot.read(url, maxBytes: 64 * 1_024))
        }.value
        guard self.client === client, generation.isCurrent(token), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return snapshot
    }

    func readConnectedPortfolio(expectedGrant: String) async throws -> ConnectedPortfolio {
        guard let client, financeGrantID == expectedGrant, !connectorChanges.contains("brokerage"),
              !appleAccountReviewPending, !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token(), epoch = brokerageConnectionEpoch
        let result = try await Task.detached { try client.connectedPortfolio() }.value
        guard self.client === client, financeGrantID == expectedGrant, generation.isCurrent(access),
              brokerageConnectionEpoch == epoch, !connectorChanges.contains("brokerage"),
              !appleAccountReviewPending, !sourceWithdrawalPending, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func previewPortfolio(from url: URL) async throws -> PortfolioPreview {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        let token = generation.token()
        let result = try await Task.detached {
            try client.portfolioPreview(Self.readSelectedPortfolio(url))
        }.value
        guard self.client === client, generation.isCurrent(token), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    nonisolated private static func readSelectedPortfolio(_ url: URL) throws -> Data {
        try SelectedFileSnapshot.read(url, maxBytes: 64 * 1024)
    }

    func readSavedPortfolio(expectedGrant: String) async throws -> SavedPortfolio {
        try await savedPortfolioOperation(expectedGrant: expectedGrant) { try $0.savedPortfolio() }
    }

    func writeSavedPortfolio(url: URL, revision: Int, review: String, expectedGrant: String) async throws -> SavedPortfolio {
        try await savedPortfolioOperation(expectedGrant: expectedGrant) { client in
            try client.savePortfolio(Self.readSelectedPortfolio(url), revision: revision, review: review)
        }
    }

    func clearSavedPortfolio(revision: Int, expectedGrant: String) async throws -> SavedPortfolio {
        try await savedPortfolioOperation(expectedGrant: expectedGrant) { try $0.clearSavedPortfolio(revision: revision) }
    }

    private func savedPortfolioOperation(
        expectedGrant: String, operation: @escaping @Sendable (CoreClient) throws -> SavedPortfolio
    ) async throws -> SavedPortfolio {
        guard let client, financeGrantID == expectedGrant else { throw AtlasError.core(code: "source_denied") }
        let token = generation.token()
        let result = try await Task.detached { try operation(client) }.value
        guard self.client === client, generation.isCurrent(token), financeGrantID == expectedGrant, !Task.isCancelled
        else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    @Published private(set) var homeEnergyEpoch = UUID()
    @Published private(set) var workProjectsEpoch = UUID()
    private var homeConnectionChanging = false

    var goalPreviewAccessStamp: [String] {
        usableGrants.compactMap { row in
            guard let source = row["source_type"] as? String, let id = row["grant_id"] as? String else { return nil }
            return "\(source):\(id)"
        }.sorted()
    }

    func planCalendar(starts: Date, ends: Date, minutes: Int, apple: Bool) async throws -> CalendarWindows {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let plan = try await Task.detached {
            try client.calendarWindows(starts: starts, ends: ends, minutes: minutes, appleCalendar: apple)
        }.value
        guard self.client === client, generation.isCurrent(access), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return plan
    }

    func readNativeLocalCalendars() async -> LocalCalendarTargets? {
        guard NSApplication.shared.isActive, let client,
              !sourceWithdrawalPending, !appleAccountReviewPending else { return nil }
        let access = generation.token()
        guard let choices = try? await Task.detached(operation: { try client.nativeLocalCalendars() }).value,
              self.client === client, generation.isCurrent(access), NSApplication.shared.isActive else { return nil }
        return choices
    }

    func addNativeCalendarBlock(calendar: String, grant: String, title: String, start: Date, end: Date, request: UUID) async -> Bool {
        guard NSApplication.shared.isActive, let client,
              !sourceWithdrawalPending, !appleAccountReviewPending else { return false }
        let access = generation.token()
        guard let outcome = try? await Task.detached(operation: {
            try client.addNativeCalendarBlock(calendar: calendar, grant: grant, title: title, start: start, end: end, request: request)
        }).value, self.client === client, generation.isCurrent(access), NSApplication.shared.isActive,
              outcome["status"] as? String == "done", let action = outcome["action_id"] as? String else { return false }
        undoActionID = action
        undoLabel = "Saved to the local Apple calendar."
        undoFailure = nil
        await loadAttention()
        return true
    }

    func prepareLocalGoal(_ goal: String, scope: [String], document: (text: String, digest: String)? = nil, financeGrantID: String? = nil,
                          photo: (text: String, digest: String)? = nil) async throws -> LocalGoalPreview {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let raw = try await Task.detached { try client.localGoalPreview(goal: goal, scope: scope, document: document, financeGrantID: financeGrantID, photo: photo) }.value
        guard self.client === client, generation.isCurrent(access), !Task.isCancelled,
              !sourceWithdrawalPending, !appleAccountReviewPending,
              financeGrantID.map({ pickedDomainGrant(.finance) == $0 }) ?? true else { throw AtlasError.core(code: "source_denied") }
        var repliedScope = document == nil ? Set(scope) : Set(scope).union(["documents"])
        if photo != nil { repliedScope.insert("photos") }
        return try LocalGoalPreview.decode(raw, scoped: repliedScope)
    }

    func reversibleWritePolicy(_ allow: Bool?) async throws -> Bool {
        guard let client, !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        let result = try await Task.detached { try client.reversibleWritePolicy(allow) }.value
        guard self.client === client, !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func readGitHubWorkIssues() async throws -> GitHubIssueReport {
        guard let client, !connectorChanges.contains("github_work"), !sourceWithdrawalPending,
              !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        let epoch = workProjectsEpoch, access = generation.token()
        let raw = try await Task.detached { try client.githubWorkIssues() }.value
        guard self.client === client, workProjectsEpoch == epoch, generation.isCurrent(access), !connectorChanges.contains("github_work"),
              !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled
        else { throw AtlasError.core(code: "source_denied") }
        return try GitHubIssueReport.decode(raw)
    }

    func readConnectedWorkProjects() async throws -> ConnectedWorkProjects {
        guard let client, !connectorChanges.contains("work"), !appleAccountReviewPending, !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let epoch = workProjectsEpoch, access = generation.token()
        let payload = try await Task.detached { try client.connectedWorkProjects() }.value
        guard self.client === client, workProjectsEpoch == epoch, generation.isCurrent(access), !connectorChanges.contains("work"),
              !appleAccountReviewPending, !sourceWithdrawalPending, !Task.isCancelled
        else { throw AtlasError.core(code: "source_denied") }
        return try ConnectedWorkProjects.decode(payload)
    }

    func readHomeDevices() async throws -> HomeDeviceReport {
        guard let client, !homeConnectionChanging, !appleAccountReviewPending, !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let epoch = homeEnergyEpoch, access = generation.token()
        let raw = try await Task.detached { try client.homeDevices() }.value
        guard self.client === client, homeEnergyEpoch == epoch, generation.isCurrent(access), !homeConnectionChanging,
              !appleAccountReviewPending, !sourceWithdrawalPending, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return try HomeDeviceReport.parse(raw)
    }

    func readHeatingSchedule() async throws -> HomeScheduleStatus {
        try await heatingProgramOperation(requiresBridge: false) { try $0.heatingSchedule() }
    }

    func armHeatingSchedule(_ plan: HeatingPlan, device: HomeDeviceReport.Device) async throws -> HomeScheduleStatus {
        try await heatingProgramOperation { try $0.armHeatingSchedule(plan, device: device) }
    }

    func stopHeatingSchedule(_ id: String) async throws -> HomeScheduleStatus {
        try await heatingProgramOperation(requiresBridge: false) { try $0.stopHeatingSchedule(id) }
    }

    private func heatingProgramOperation(
        requiresBridge: Bool = true, _ operation: @escaping @Sendable (CoreClient) throws -> HomeScheduleStatus
    ) async throws -> HomeScheduleStatus {
        guard let client, (!requiresBridge || !homeConnectionChanging), !appleAccountReviewPending, !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let epoch = homeEnergyEpoch, access = generation.token()
        let result = try await Task.detached { try operation(client) }.value
        guard self.client === client, generation.isCurrent(access),
              (!requiresBridge || (homeEnergyEpoch == epoch && !homeConnectionChanging)),
              !appleAccountReviewPending, !sourceWithdrawalPending, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func setHomeHeating(_ row: HomeDeviceReport.Device, target: Int) async throws -> String {
        guard let client, !homeConnectionChanging, !appleAccountReviewPending,
              let payload = row.payload(target: target, now: Date()) else { throw AtlasError.core(code: "invalid_request") }
        let epoch = homeEnergyEpoch
        let result = try await Task.detached { try client.act("home.set_heating_target", payload: payload) }.value
        guard self.client === client, homeEnergyEpoch == epoch, !homeConnectionChanging,
              result["status"] as? String == "done", let action = result["action_id"] as? String
        else { throw AtlasError.core(code: "conflict") }
        return action
    }

    func undoHomeHeating(_ action: String) async throws {
        guard let client, !homeConnectionChanging, !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        let epoch = homeEnergyEpoch
        let result = try await Task.detached { try client.undo(actionID: action) }.value
        guard self.client === client, homeEnergyEpoch == epoch, !homeConnectionChanging, result["status"] as? String == "done", result["code"] as? String == "undone"
        else { throw AtlasError.core(code: "conflict") }
    }

    func readHomeEnergy(changeAt: Date?) async -> HomeEnergyOutcome {
        guard let client, !homeConnectionChanging, !appleAccountReviewPending, !sourceWithdrawalPending else { return .unavailable }
        let epoch = homeEnergyEpoch, access = generation.token()
        do {
            let raw = try await Task.detached { try client.homeEnergy(changeAt: changeAt) }.value
            guard self.client === client, homeEnergyEpoch == epoch, generation.isCurrent(access),
                  !homeConnectionChanging, !appleAccountReviewPending, !sourceWithdrawalPending, !Task.isCancelled else { return .unavailable }
            return HomeEnergyOutcome.parse(raw)
        } catch { return .unavailable }
    }

    @Published private(set) var travelConnectionEpoch = UUID()
    @Published private(set) var brokerageConnectionEpoch = UUID()
    @Published private(set) var sportsConnectionEpoch = UUID()

    private func beginHomeConnectionChange(_ id: String) {
        if id == "travel" { travelConnectionEpoch = UUID() }
        if id == "brokerage" { brokerageConnectionEpoch = UUID() }
        if id == "sports_feed" { sportsConnectionEpoch = UUID() }
        if id == "home" { homeConnectionChanging = true; homeEnergyEpoch = UUID() }
        if id == "work" || id == "github_work" { workProjectsEpoch = UUID() }
    }

    private func endHomeConnectionChange(_ id: String) {
        if id == "home" { homeConnectionChanging = false }
    }

    @Published private(set) var connectorChanges: Set<String> = []
    private var connectionRead: UUID?

    func loadConnections() async {
        guard let client else { connections = .unavailable(.coreUnreachable); return }
        let ticket = UUID(), access = generation.token()
        guard connectionIsCurrent(client, access) else { return }
        connectionRead = ticket
        do {
            let raw = try await Task.detached { try client.connectors() }.value
            guard connectionRead == ticket, connectionIsCurrent(client, access) else { return }
            connections = ConnectionsOutcome.from(raw)
            connectionsServed = true
        } catch AtlasError.core(let code) where code == "not_found" {
            guard connectionRead == ticket, connectionIsCurrent(client, access) else { return }
            connectionsServed = false
            connections = .unavailable(.notAvailableYet)
        } catch {
            guard connectionRead == ticket, connectionIsCurrent(client, access) else { return }
            connections = .failed("Atlas could not check which services are linked.")
        }
    }

    private func connectionIsCurrent(_ client: CoreClient, _ access: Int) -> Bool {
        self.client === client && generation.isCurrent(access) && !appleAccountReviewPending
            && !sourceWithdrawalPending && !Task.isCancelled
    }

    var privateSnapshotsAvailable: Bool {
        client != nil && !sourceWithdrawalPending && !appleAccountReviewPending
    }

    func privateSnapshotOperation<T: Sendable>(_ operation: @escaping @Sendable (CoreClient) throws -> T) async -> T? {
        guard let result = await privateSnapshotResult(operation) else { return nil }
        return try? result.get()
    }

    /// Keep a typed refusal only as long as the original owner session is still current.
    func privateSnapshotResult<T: Sendable>(_ operation: @escaping @Sendable (CoreClient) throws -> T) async -> Result<T, AtlasError>? {
        guard let client, privateSnapshotsAvailable, NSApp.isActive else { return nil }
        let access = generation.token()
        guard connectionIsCurrent(client, access) else { return nil }
        let result: Result<T, AtlasError>
        do { result = .success(try await Task.detached { try operation(client) }.value) }
        catch let error as AtlasError { result = .failure(error) }
        catch { result = .failure(.local("private_snapshot_unavailable")) }
        return connectionIsCurrent(client, access) && NSApp.isActive ? result : nil
    }

    private func beginConnectorUpdate(_ id: String) -> Bool {
        guard connectorChanges.insert(id).inserted else { return false }
        connectionRead = nil
        beginHomeConnectionChange(id)
        return true
    }

    private func endConnectorUpdate(_ id: String) {
        connectorChanges.remove(id)
        endHomeConnectionChange(id)
    }

    /// Connect, check or disconnect one integration. The token goes only to the Core, which keeps it in the Keychain; it is never shown again.
    func connect(_ id: String, draft: ConnectDraft) async -> Bool {
        guard let client, draft.problem(for: id) == nil else { return false }
        let access = generation.token()
        guard connectionIsCurrent(client, access), beginConnectorUpdate(id) else { return false }
        defer { endConnectorUpdate(id) }
        connectionMessage = nil
        let fields = draft.fields
        do {
            let answer = try await Task.detached { try client.connect(connector: id, address: fields["address"] ?? "", token: fields["token"] ?? "") }.value
            guard connectionIsCurrent(client, access) else { return false }
            await loadConnections()
            guard connectionIsCurrent(client, access) else { return false }
            guard let view = ConnectionsOutcome.view(from: answer), view.id == id, view.isConnected else {
                connectionMessage = ConnectionsOutcome.problem(answer["problem"] as? String)
                return false
            }
            if case .needsAttention(let why) = view.state { connectionMessage = why }
            return true
        } catch {
            if connectionIsCurrent(client, access) { connectionMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
            return false
        }
    }

    func protectConnection(_ id: String, destination: URL, phrase: String) async -> Bool {
        guard let client else { return false }
        let access = generation.token()
        guard connectionIsCurrent(client, access), beginConnectorUpdate(id) else { return false }
        defer { endConnectorUpdate(id) }
        let path = destination.path
        guard let raw = try? await Task.detached(operation: { try client.protectConnection(id, path: path, phrase: phrase) }).value,
              connectionIsCurrent(client, access),
              ProtectedConnectionPreview.parse(raw, inspection: false)?.connector == id else { return false }
        return true
    }

    func inspectProtectedConnection(_ file: URL, phrase: String) async -> ProtectedConnectionPreview? {
        guard let client else { return nil }
        let access = generation.token(), path = file.path
        guard connectionIsCurrent(client, access),
              let raw = try? await Task.detached(operation: { try client.inspectProtectedConnection(path: path, phrase: phrase) }).value,
              connectionIsCurrent(client, access) else { return nil }
        return ProtectedConnectionPreview.parse(raw, inspection: true)
    }

    func reconnectProtectedConnection(_ file: URL, phrase: String, preview: ProtectedConnectionPreview, address: String) async -> Bool {
        guard let client, preview.acceptsEnteredAddress(address) else { return false }
        let access = generation.token(), id = preview.connector, path = file.path
        guard connectionIsCurrent(client, access), beginConnectorUpdate(id) else { return false }
        defer { endConnectorUpdate(id) }
        let review = preview.review
        guard let raw = try? await Task.detached(operation: {
            try client.reconnectProtectedConnection(path: path, phrase: phrase, review: review, expectedAddress: address)
        }).value, connectionIsCurrent(client, access) else { return false }
        await loadConnections()
        return connectionIsCurrent(client, access) && raw["id"] as? String == id && raw["state"] as? String == "connected"
    }

    func checkConnection(_ id: String) async {
        guard let client else { return }
        let access = generation.token()
        guard connectionIsCurrent(client, access), beginConnectorUpdate(id) else { return }
        defer { endConnectorUpdate(id) }
        connectionMessage = nil
        do { _ = try await Task.detached { try client.check(connector: id) }.value }
        catch {
            if connectionIsCurrent(client, access) { connectionMessage = (error as? AtlasError)?.message ?? "Atlas could not check this connection." }
        }
        if connectionIsCurrent(client, access) { await loadConnections() }
    }

    func disconnect(_ id: String) async {
        guard let client else { return }
        let access = generation.token()
        guard connectionIsCurrent(client, access), beginConnectorUpdate(id) else { return }
        defer { endConnectorUpdate(id) }
        connectionMessage = nil
        do {
            let receipt = try await Task.detached { try client.disconnect(connector: id) }.value
            guard connectionIsCurrent(client, access) else { return }
            guard receipt["id"] as? String == id, receipt["state"] as? String == "not_connected"
            else { throw AtlasError.core(code: "internal_error") }
            connectionMessage = "Disconnected from Atlas. The provider may still have the original token."
        } catch {
            if connectionIsCurrent(client, access) { connectionMessage = "Atlas could not confirm the disconnection. Refresh before trying again." }
        }
        if connectionIsCurrent(client, access) { await loadConnections() }
    }

    func quickCapture() {
        guard canNavigateWorkspace, !busy else { return }
        select(.ask)
        composeFocusRequest = UUID()
    }

    func consumeComposeFocus(_ request: UUID) -> Bool {
        guard composeFocusRequest == request, selection == .ask, launch == .ready else { return false }
        composeFocusRequest = nil
        return true
    }

    func startVoiceConversation() {
        guard launch == .ready, selection == .ask, NSApp.isActive, !busy, voice.availability.isAvailable,
              voiceConversation == nil, !voiceState.isListening, !voiceState.needsReview, voiceState != .asking else { return }
        voiceConversation = UUID()
        toggleVoice()
    }

    func stopVoiceConversation() {
        voiceConversation = nil
        voiceAwaitingResume = nil
        voice.cancel()
        stopVoiceOutput()
    }

    private func resumeVoiceWhenReady() {
        guard let id = voiceAwaitingResume, id == voiceConversation, !busy else { return }
        voiceAwaitingResume = nil
        guard launch == .ready, selection == .ask, NSApp.isActive, question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              voiceState == .idle, voice.availability.isAvailable else { return }
        toggleVoice()
    }

    /// Dictation into the composer. The session owns the state and reports each change, which is published here so the button and the message follow along.
    func toggleVoice() {
        guard launch == .ready, !busy else { return }
        if !voiceState.isListening { stopVoiceOutput() }
        voice.onChange = { [weak self] state in self?.voiceState = state }
        voice.toggle()
    }

    /// The highlights are an ordinary question the Core started: wait for it like any answer and show it with its checks and citations. If the model is not available, say so.
    func loadHighlights(_ taskID: String) async {
        guard let client, selection == .home else { return }
        switch review {
        case .loaded(let result), .partial(let result, _):
            guard result.sections.contains(where: { $0.taskID == taskID }) else { return }
        default: return
        }
        let token = generation.token(), reviewID = reviewRequest, request = UUID()
        highlightsRequest = request
        func isCurrent() -> Bool {
            !Task.isCancelled && generation.isCurrent(token) && self.client === client
                && selection == .home && reviewRequest == reviewID && highlightsRequest == request
        }
        highlights = nil
        highlightsNote = "Writing your summary."
        do {
            while true {
                let state = try await Task.detached { try client.state(taskID) }.value
                guard isCurrent() else { return }
                let phase = TaskPhase.from(coreState: state)
                if phase.isTerminal || phase == .unknown { break }
                try await Task.sleep(nanoseconds: 500_000_000)
            }
            let answer = try await Task.detached { try client.answer(taskID) }.value
            guard isCurrent() else { return }
            highlights = AnswerView(answer)
            highlightsNote = nil
        } catch {
            guard isCurrent() else { return }
            highlightsNote = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
        }
    }

    func stopVoiceOutput() {
        voiceAwaitingResume = nil
        readingGeneration.advance()
        aloud.stop()
    }

    /// Reads an answer aloud with the Mac's own voice; pressing again stops it.
    func readAloud(_ answer: AnswerView, continuing conversation: UUID? = nil) {
        guard !voiceState.isListening, voiceState != .asking else { return }
        aloud.onChange = { [weak self] state in self?.reading = state == .speaking }
        aloud.toggle(AloudText.from(answer)) { [weak self] in
            guard let self, let conversation, self.voiceConversation == conversation else { return }
            self.voiceAwaitingResume = conversation
            self.resumeVoiceWhenReady()
        }
    }

    func clearReview() {
        reviewRequest = UUID()
        highlightsRequest = UUID()
        review = .idle
        highlights = nil
        highlightsNote = nil
    }

    func runReview() async {
        guard let client, selection == .home else { return }
        clearReview()
        let token = generation.token(), request = reviewRequest
        func isCurrent() -> Bool {
            !Task.isCancelled && generation.isCurrent(token) && self.client === client
                && selection == .home && reviewRequest == request
        }
        review = .loading
        do {
            let response = try await Task.detached { try client.review() }.value
            guard isCurrent() else { return }
            review = ReviewOutcome.from(response)
        } catch AtlasError.core(let code) where code == "not_found" {
            if isCurrent() { review = .unavailable(.notAvailableYet) }
        } catch {
            if isCurrent() { review = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
        }
    }

    func loadUpdates() async {
        guard let client else { return }
        let status: LoadState<UpdateView>
        do {
            status = UpdateOutcome.status(try await Task.detached { try client.updateStatus() }.value)
        } catch AtlasError.core(let code) where code == "not_found" {
            status = .idle  // the Core does not manage its own install: the section stays hidden
        } catch { status = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")) }
        if self.client === client { updates = status }
    }

    var canQuitForSelectedUpdate: Bool {
        !busy && !changingUpdate && !importingModelPack && !Launcher.replacementRestoreInProgress && approval == nil
    }

    func revealSelectedUpdate(_ version: String, quitAfterReveal: Bool = false) async {
        guard let client, !changingUpdate, !quitAfterReveal || canQuitForSelectedUpdate else { return }
        changingUpdate = true
        defer { changingUpdate = false }
        let token = generation.token()
        do {
            let response = try await Task.detached { try client.locateSelectedUpdate(version: version) }.value
            guard self.client === client, generation.isCurrent(token), !Task.isCancelled else { return }
            if let code = response["refused"] as? String { updateMessage = UpdateOutcome.refusal(code); return }
            guard response["installed"] as? String == version, response["restart_needed"] as? Bool == true,
                  let target = Launcher.selectedUpdateForFinder(version) else {
                updateMessage = UpdateOutcome.unknownOutcome
                return
            }
            let running = Bundle.main.bundleURL.standardizedFileURL.resolvingSymlinksInPath()
            guard running.path != target.path else {
                updateMessage = "The verified selected version is already open."
                return
            }
            NSWorkspace.shared.activateFileViewerSelecting([target])
            if quitAfterReveal && !busy && !importingModelPack && !Launcher.replacementRestoreInProgress && approval == nil {
                // AppDelegate's normal termination reaps this Core before the owner opens the new copy.
                NSApp.terminate(nil)
            }
            updateMessage = "The selected copy is in Finder. Quit this copy of Atlas before opening it. The selected copy hasn’t been launched."
        } catch {
            if self.client === client && generation.isCurrent(token) && !Task.isCancelled {
                updateMessage = UpdateOutcome.unknownOutcome
            }
        }
    }

    func installUpdate(from folder: URL) async {
        guard folder.isFileURL, !folder.path.utf8.contains(0) else { return }
        await changeUpdate { client in
            let scoped = folder.startAccessingSecurityScopedResource()
            defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
            return try client.installUpdate(folder: folder.path)
        }
    }

    private func changeUpdate(_ operation: @escaping @Sendable (CoreClient) throws -> [String: Any]) async {
        guard let client, !changingUpdate else { return }
        changingUpdate = true
        defer { changingUpdate = false }
        updateMessage = nil
        let message: String
        do {
            let response = try await Task.detached { try operation(client) }.value
            message = UpdateOutcome.result(response).message
        } catch {
            // A lost reply is not proof the change failed. Do not retry the write.
            message = UpdateOutcome.unknownOutcome
        }
        guard self.client === client else { return }
        updateMessage = message
        await loadUpdates()
    }

    /// Backups (UC-L15): the Core holds the destination, schedule and retention; this only asks and shows its answer in words.
    func loadBackups() async {
        guard let client, !changingBackup else { return }
        let request = UUID()
        backupRequest = request
        let status: LoadState<BackupView>
        do {
            status = BackupOutcome.status(try await Task.detached { try client.backupStatus() }.value)
        } catch AtlasError.core(let code) where code == "not_found" {
            status = .idle  // the Core has no backup engine: the section stays hidden
        } catch {
            status = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
        if self.client === client, backupRequest == request { backups = status }
    }

    func setBackup(_ settings: [String: Any]) async {
        guard let client, !changingBackup else { return }
        changingBackup = true
        backupRequest = UUID()
        defer { changingBackup = false }
        backupMessage = nil
        do {
            let response = try await Task.detached { try client.setBackup(settings) }.value
            guard self.client === client else { return }
            backupMessage = BackupOutcome.settingsMessage(response)
            backups = BackupOutcome.status(response)
        } catch { backupMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    func backUpNow(verifyOnly: Bool = false) async {
        guard let client, !changingBackup else { return }
        changingBackup = true
        backupRequest = UUID()
        defer { changingBackup = false }
        backupMessage = nil
        do {
            let response = try await Task.detached { try verifyOnly ? client.verifyBackupNow() : client.backupNow() }.value
            guard self.client === client else { return }
            backups = BackupOutcome.status(response)
            if case .loaded(let view) = backups { backupMessage = view.lastLine }
        } catch { backupMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
    }

    func rollBackUpdate() async {
        await changeUpdate { try $0.rollbackUpdate() }
    }

    /// Sources the owner could still turn on, from what the Core offers; each is a deliberate step and nothing is preselected.
    func enable(sourceType: String) async {
        guard !resettingSourceAccess, !isHeldForAccountReview(sourceType) else { return }
        sourceResetMessage = nil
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
        guard let preview = BulkPreview.from(raw), preview.matches(domain: domain, kind: kind, selected: selected, change: change) else {
            throw AtlasError.local("Atlas received a preview for a different selection. Refresh and try again.")
        }
        return preview
    }

    func executeBulk(_ preview: BulkPreview) async throws -> (text: String, failedIDs: [String]) {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending else {
            throw AtlasError.local(UnavailableReason.coreUnreachable.message)
        }
        let access = generation.token()
        func current() -> Bool {
            self.client === client && generation.isCurrent(access) && !Task.isCancelled
                && !appleAccountReviewPending && !sourceWithdrawalPending
        }
        let summary: (text: String, failedIDs: [String], bulkID: String?)
        do {
            let raw = try await Task.detached { try client.bulkExecute(preview) }.value
            summary = BulkChange.summary(raw, domain: preview.domain)
        } catch {
            // Recover only the durable receipt. Never submit the write again on a lost reply.
            guard current(), let raw = try? await Task.detached(operation: { try client.bulkStatus(preview.previewID) }).value,
                  let known = BulkChange.recovered(raw, preview: preview) else { throw error }
            summary = (known.text, [], known.bulkID)
        }
        guard current() else { throw AtlasError.core(code: "source_denied") }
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

    @Published private(set) var recordPages: [OwnDomain: OwnRecordsPage] = [:]
    private var recordPageRequests: [OwnDomain: UUID] = [:]

    func loadRecords(_ domain: OwnDomain, showLoading: Bool = true, cursor: String? = nil) async {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { return }
        let request = UUID(), access = generation.token()
        recordPageRequests[domain] = request
        if showLoading { ownRecords[domain] = .loading }
        let name = domain.rawValue
        do {
            let response = try await Task.detached { try client.records(name, cursor: cursor) }.value
            guard self.client === client, recordPageRequests[domain] == request, generation.isCurrent(access),
                  !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled else { return }
            servedRecordDomains.insert(domain)
            recordPages[domain] = OwnRecordsPage(response)
            ownRecords[domain] = RecordsOutcome.from(response)
        } catch {
            guard self.client === client, recordPageRequests[domain] == request, generation.isCurrent(access),
                  !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled else { return }
            recordPages[domain] = nil
            if case .core(let code)? = error as? AtlasError, code == "not_found", cursor == nil {
                servedRecordDomains.remove(domain)
                ownRecords[domain] = .unavailable(.notAvailableYet)
            } else if cursor != nil {
                ownRecords[domain] = .failed("The records may have changed. Refresh to restart the list.")
            } else {
                ownRecords[domain] = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
            }
        }
    }

    func add(_ draft: RecordDraft, recordID: String? = nil) async -> Bool {
        guard let payload = draft.createPayload(id: recordID ?? RecordIdentity.make(domain: draft.domain), now: Date()) else { return false }
        return await createOwnRecord(draft.domain, title: draft.title, payload: payload)
    }

    func copyLegacyLibraryProject(_ vault: URL, phrase: String, item: LegacyLibraryProject, title: String) async -> Bool {
        guard NSApplication.shared.isActive, let client, !sourceWithdrawalPending, !appleAccountReviewPending,
              let name = item.draft(title: title)?.title, BackupInspection.acceptsPhrase(phrase) else { return false }
        let access = generation.token()
        let secured = vault.startAccessingSecurityScopedResource()
        defer { if secured { vault.stopAccessingSecurityScopedResource() } }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withFullDate]
        let payload: [String: Any] = ["path": vault.path, "phrase": phrase, "database_sha256": item.digest,
                                      "case_id": item.caseID, "catalogue_members": item.catalogueMembers,
                                      "title": name, "date": formatter.string(from: Date())]
        guard let outcome = try? await Task.detached(operation: {
            try client.act("projects.copy_legacy_case_review", payload: payload)
        }).value, self.client === client, generation.isCurrent(access), !sourceWithdrawalPending, !appleAccountReviewPending,
              !Task.isCancelled, NSApplication.shared.isActive, outcome["status"] as? String == "done",
              let receipt = outcome["action_id"] as? String else { return false }
        undoActionID = receipt
        undoLabel = "Copied one Library case reference."
        undoFailure = nil
        await loadRecords(.projects)
        await loadAttention()
        return true
    }

    func copyLegacyProjectBatch(_ vault: URL, phrase: String, items: [LegacyTaskProject]) async -> Bool {
        guard NSApplication.shared.isActive, let client, !sourceWithdrawalPending, !appleAccountReviewPending,
              let checked = LegacyTaskProject.batchPayload(items, now: Date()), BackupInspection.acceptsPhrase(phrase) else { return false }
        let access = generation.token()
        let secured = vault.startAccessingSecurityScopedResource()
        defer { if secured { vault.stopAccessingSecurityScopedResource() } }
        let request = checked.merging(["path": vault.path, "phrase": phrase]) { _, new in new }
        do {
            let outcome = try await Task.detached { try client.act("projects.copy_legacy_review", payload: request) }.value
            guard self.client === client, generation.isCurrent(access), !sourceWithdrawalPending,
                  !appleAccountReviewPending, !Task.isCancelled, NSApplication.shared.isActive,
                  outcome["status"] as? String == "done", let receipt = outcome["action_id"] as? String else { return false }
            undoActionID = receipt
            undoLabel = "Copied \(items.count) reviewed Projects."
            undoFailure = nil
            await loadRecords(.projects)
            await loadAttention()
            return true
        } catch { return false }
    }

    func copyLegacyCalendarEvent(_ item: LegacyCalendarEvent) async -> Bool {
        guard NSApplication.shared.isActive else { return false }
        return await createOwnRecord(.calendar, title: item.title, payload: item.copyPayload)
    }

    private func createOwnRecord(_ domain: OwnDomain, title: String, payload: [String: Any]) async -> Bool {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { return false }
        let action = domain.createAction
        let access = generation.token()
        do {
            let outcome = try await Task.detached { try client.act(action, payload: payload) }.value
            guard self.client === client, generation.isCurrent(access), !sourceWithdrawalPending,
                  !appleAccountReviewPending, !Task.isCancelled else { return false }
            guard (outcome["status"] as? String) == "done" else { failure = ActionRefusal.message(outcome, fallback: "Atlas could not add that."); return false }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Added “\(title)”."
            undoFailure = nil
            await loadRecords(domain)
            await loadAttention()
            return true
        } catch {
            if self.client === client, generation.isCurrent(access) { failure = (error as? AtlasError)?.message }
            return false
        }
    }

    var projectRecords: [OwnRecord] {
        switch ownRecords[.projects] ?? .idle {
        case .loaded(let rows), .partial(let rows, _): return rows
        default: return []
        }
    }

    func editOwnDetail(_ record: OwnRecord, draft: RecordDraft) async -> String? {
        let domain = draft.domain
        let update: [String: Any]?
        switch domain {
        case .admin: update = draft.adminEditPayload(for: record)
        case .projects: update = draft.projectEditPayload(for: record)
        case .commitments: update = draft.commitmentEditPayload(for: record)
        case .groceries: update = draft.groceryEditPayload(for: record)
        default: update = draft.inventoryEditPayload(for: record)
        }
        guard let payload = update else { return "Enter an item name and try again." }
        return await saveOwnDetail(domain: domain, title: draft.title, payload: payload)
    }

    func togglePaperworkStatus(_ record: OwnRecord) async -> String? {
        guard let payload = PaperworkQueue.togglePayload(record) else { return "Atlas couldn’t identify this letter’s current status." }
        return await saveOwnDetail(domain: .admin, title: record.title, payload: payload)
    }

    private func saveOwnDetail(domain: OwnDomain, title: String, payload: [String: Any]) async -> String? {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { return "Atlas couldn’t open your local records." }
        let access = generation.token()
        let uncertain = "Atlas couldn’t confirm the edit for the current desktop session. Reopen the record to check what saved."
        func stillCurrent() -> Bool {
            self.client === client && generation.isCurrent(access) && !sourceWithdrawalPending && !appleAccountReviewPending && !Task.isCancelled
        }
        do {
            let outcome = try await Task.detached { try client.act(domain.editAction, payload: payload) }.value
            guard stillCurrent() else { return uncertain }
            guard (outcome["status"] as? String) == "done" else {
                await loadRecords(domain, showLoading: false)
                return ActionRefusal.message(outcome, fallback: "Atlas did not save this item.")
            }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Updated “\(title)”."
            undoFailure = nil
            await loadRecords(domain, showLoading: false)
            return nil
        } catch {
            guard stillCurrent() else { return uncertain }
            await loadRecords(domain, showLoading: false)
            return (error as? AtlasError)?.message ?? "Atlas couldn’t confirm the edit. Reopen the item to check what saved."
        }
    }

    func saveTripJournal(_ journal: TripJournal, for trip: OwnRecord) async -> String? {
        guard let client, let payload = journal.editPayload(for: trip) else { return "Check the note lengths and try again." }
        do {
            let outcome = try await Task.detached { try client.act(OwnDomain.travel.editAction, payload: payload) }.value
            await loadRecords(.travel, showLoading: false)
            guard (outcome["status"] as? String) == "done" else {
                return ActionRefusal.message(outcome, fallback: "Atlas did not save the journal.")
            }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Updated trip journal."
            undoFailure = nil
            return nil
        } catch {
            return (error as? AtlasError)?.message ?? "Atlas couldn’t confirm the journal was saved."
        }
    }

    func previewLegacyPacking(_ file: URL, place: String, start: String, key: String, sealed: Bool) async throws -> [TripPacking.Item] {
        guard let client else { throw AtlasError.local("Atlas Core is unavailable.") }
        let epoch = generation.token()
        let access = file.startAccessingSecurityScopedResource()
        defer { if access { file.stopAccessingSecurityScopedResource() } }
        let items = try await Task.detached { try client.previewLegacyPacking(path: file.path, place: place, start: start, key: key, sealed: sealed) }.value
        guard generation.isCurrent(epoch), self.client === client, !Task.isCancelled else {
            throw AtlasError.local("Access changed. Choose the export again to review the list.")
        }
        return items
    }

    func saveTripPacking(_ items: [TripPacking.Item], for trip: OwnRecord) async -> String? {
        guard let client, let payload = TripPacking.editPayload(items, for: trip) else { return "Check the packing list and try again." }
        do {
            let outcome = try await Task.detached { try client.act(OwnDomain.travel.editAction, payload: payload) }.value
            guard self.client === client else { return "Connection changed. Reopen the trip to check what saved." }
            guard (outcome["status"] as? String) == "done" else {
                return ActionRefusal.message(outcome, fallback: "Atlas did not save the packing list. Refresh the trip if it was edited elsewhere.")
            }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Updated packing list."
            undoFailure = nil
            await loadRecords(.travel, showLoading: false)
            return nil
        } catch { return (error as? AtlasError)?.message ?? "Atlas couldn’t confirm the packing list was saved." }
    }

    func togglePreparation(_ item: TripPreparation, for trip: OwnRecord) async -> String? {
        guard let client else { return "Atlas Core is unavailable." }
        let payload = item.editPayload(for: trip)
        do {
            let outcome = try await Task.detached { try client.act(OwnDomain.travel.editAction, payload: payload) }.value
            await loadRecords(.travel, showLoading: false)
            guard (outcome["status"] as? String) == "done" else {
                return ActionRefusal.message(outcome, fallback: "Atlas did not save this checkmark.")
            }
            undoActionID = outcome["action_id"] as? String
            undoLabel = "Updated trip preparation."
            undoFailure = nil
            return nil
        } catch {
            await loadRecords(.travel, showLoading: false)
            return (error as? AtlasError)?.message ?? "Atlas could not confirm the change. Check the refreshed trip before retrying."
        }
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

    func readUndoJournal(_ cursor: String? = nil, actionID: String? = nil) async throws -> UndoJournalPage {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        let access = generation.token()
        let page = try await Task.detached { try client.actionReceiptPage(cursor: cursor, actionID: actionID) }.value
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access) else { throw AtlasError.core(code: "internal_error") }
        return page
    }

    func undoJournalEntry(_ entry: UndoJournalEntry) async -> String? {
        guard let client, let actionID = entry.undoActionID else { return "This action can’t be undone here." }
        let access = generation.token()
        guard let fresh = (try? await readUndoJournal(actionID: actionID))?.rows,
              fresh.contains(entry), !Task.isCancelled,
              self.client === client, generation.isCurrent(access) else {
            return "This receipt changed or couldn’t be confirmed. Refresh before deciding whether to undo."
        }
        do {
            let outcome = try await Task.detached { try client.undo(actionID: actionID) }.value
            guard self.client === client else { return "Atlas couldn’t confirm the undo in this session." }
            guard UndoConfirmation.isConfirmed(outcome) else { return UndoConfirmation.failureMessage(outcome) }
            if undoActionID == actionID { dismissUndo() }
            if let domain = entry.domain { await loadRecords(domain, showLoading: false) }
            await loadAttention()
            return nil
        } catch { return UndoConfirmation.failureMessage(nil) }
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

    var selectedLibrarySources: [String] {
        libraryReceiptOnly ? InventoryReceiptLookup.sources(within: scope) : librarySources.selected(within: scope)
    }

    var canSearchLibrary: Bool {
        !libraryQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !selectedLibrarySources.isEmpty
    }

    func setLibrarySource(_ source: String, included: Bool) {
        guard !libraryReceiptOnly, scope.contains(source) else { return }
        libraryRequest = nil
        library = .idle
        libraryFilter = nil
        librarySources.set(source, included: included, within: scope)
    }

    var canDraftReceiptLookup: Bool {
        availability.library && !libraryOfflineDraft && libraryQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !InventoryReceiptLookup.sources(within: scope).isEmpty
    }

    func draftReceiptLookup(_ record: OwnRecord) {
        guard canDraftReceiptLookup, let text = InventoryReceiptLookup.query(for: record) else { return }
        libraryRequest = nil
        library = .idle
        libraryFilter = nil
        libraryReceiptOnly = true
        libraryQuery = text
        select(.library)
    }

    var canDraftOfflineLookup: Bool {
        [.noneInstalled, .otherModelOnly].contains(localModelSetupState)
            && !busy && !voiceState.isListening && voiceState != .asking && !voiceState.needsReview
            && !composerSources.isEmpty
            && !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && libraryQuery.isEmpty && !libraryReceiptOnly && !libraryOfflineDraft
    }

    func draftOfflineLookup() {
        guard canDraftOfflineLookup else { return }
        librarySources = AskSources(only: composerSources)
        libraryOfflineDraft = true
        libraryQuery = question.trimmingCharacters(in: .whitespacesAndNewlines)
        select(.library)
    }

    func clearLibrarySearch() {
        libraryRequest = nil
        library = .idle
        libraryQuery = ""
        libraryFilter = nil
        libraryReceiptOnly = false
        libraryOfflineDraft = false
        librarySources.reset()
    }

    func searchLibrary() async {
        let request = UUID()
        libraryRequest = request
        let text = libraryQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client, !text.isEmpty else { library = .idle; return }
        let sources = selectedLibrarySources
        guard !sources.isEmpty else { library = .denied("Atlas is not allowed to search that. Turn on a source in Settings."); return }
        library = .loading
        libraryFilter = nil
        await Guarded.run(  // A newer search or access change makes this response stale.
            generation,
            work: { try await Task.detached { try client.librarySearch(text, scope: sources) }.value },
            deliver: { response in
                guard libraryRequest == request, self.client === client else { return }
                library = Withdrawal.library(LibraryOutcome.from(response), withdrawn: Set(sources).subtracting(scope))
            },
            failed: { error in
                guard libraryRequest == request, self.client === client else { return }
                library = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
            },
            stale: {
                guard libraryRequest == request, self.client === client else { return }
                library = .failed(Withdrawal.staleNotice)
            }
        )
    }

    // MARK: conversation

    func calculate(_ expression: String) async throws -> Calculation {
        guard let client else { throw AtlasError.local("Atlas Core is unavailable.") }
        return try await Task.detached { try client.calculate(expression) }.value
    }

    func calculateDetailed(_ mode: CalculationMode, args: [String]) async throws -> CalculationDetail {
        guard let client else { throw AtlasError.local("Atlas is unavailable.") }
        guard let result = try await Task.detached(operation: {
            CalculationDetail(try client.compute(kind: mode.rawValue, args: args, explain: true), mode: mode, args: args)
        }).value, self.client === client, !Task.isCancelled else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    func readPublicResearchSettings() async throws -> PublicResearchSettings {
        guard let client else { throw AtlasError.core(code: "not_found") }
        return try await Task.detached { try client.publicResearchSettings() }.value
    }

    func savePublicResearchSettings(_ template: String?) async throws -> PublicResearchSettings {
        guard let client else { throw AtlasError.core(code: "not_found") }
        let state = try await Task.detached { try client.setPublicResearchSettings(template) }.value
        guard self.client === client else { throw AtlasError.core(code: "conflict") }
        await loadCapabilities()
        return state
    }

    func standalonePublicSearch(_ query: String) async throws -> PublicResearch {
        guard let client else { throw AtlasError.core(code: "not_found") }
        let page = try await Task.detached { try client.standalonePublicSearch(query) }.value
        guard self.client === client, !Task.isCancelled else { throw AtlasError.core(code: "conflict") }
        return page
    }

    func publicResearchAvailability() async -> PublicResearchAvailability {
        await publicResearchAvailability(for: .ask)
    }

    func exploreResearchAvailability() async -> PublicResearchAvailability {
        await publicResearchAvailability(for: .explore)
    }

    private func publicResearchAvailability(for destination: Destination) async -> PublicResearchAvailability {
        guard let client, canReadPublicResult(in: destination) else { return .unknown }
        let access = generation.token()
        do {
            let state = try await Task.detached { PublicResearchAvailability(try client.capabilities()) }.value
            return self.client === client && generation.isCurrent(access) && canReadPublicResult(in: destination) && !Task.isCancelled ? state : .unknown
        } catch { return .unknown }
    }

    func previewMeteredXRead(account: String) async -> XLivePreview? {
        guard let client, canReadPublicResult(in: .explore), XLivePreview.acceptsAccount(account),
              UserDefaults.standard.bool(forKey: "atlas.allow-metered-x-reads") else { return nil }
        let access = generation.token()
        guard let raw = try? await Task.detached(operation: { try client.previewMeteredXRead(account: account) }).value,
              self.client === client, generation.isCurrent(access), canReadPublicResult(in: .explore), !Task.isCancelled else { return nil }
        return XLivePreview.parse(raw, account: account)
    }

    func readMeteredXPage(_ preview: XLivePreview, bearer: String) async -> XLiveResult? {
        guard let client, canReadPublicResult(in: .explore), XLivePreview.acceptsBearer(bearer),
              UserDefaults.standard.bool(forKey: "atlas.allow-metered-x-reads") else { return nil }
        let access = generation.token()
        guard let raw = try? await Task.detached(operation: { try client.readMeteredXPage(preview, bearer: bearer) }).value,
              self.client === client, generation.isCurrent(access), canReadPublicResult(in: .explore), !Task.isCancelled else { return nil }
        return XLiveResult.parse(raw, preview: preview)
    }

    func explorePublicSearch(_ query: String) async throws -> PublicResearch {
        guard canReadPublicResult(in: .explore) else { throw AtlasError.core(code: "forbidden") }
        let access = generation.token()
        let result = try await standalonePublicSearch(query)
        guard generation.isCurrent(access), canReadPublicResult(in: .explore) else {
            throw AtlasError.core(code: "forbidden")
        }
        return result
    }

    private func canReadPublicResult(in destination: Destination) -> Bool {
        selection == destination && NSApplication.shared.isActive && !sourceWithdrawalPending && !appleAccountReviewPending
    }

    func publicResearch(taskID: String, query: String) async throws -> PublicResearch {
        guard NSApplication.shared.isActive, selection == .ask,
              turns.contains(where: { $0.taskID == taskID }) else {
            throw AtlasError.local("This question is no longer open.")
        }
        let access = generation.token()
        // The Ask card checks local presentation identity only. The gateway gets only the new public query.
        let result = try await standalonePublicSearch(query)
        guard generation.isCurrent(access), NSApplication.shared.isActive, selection == .ask,
              turns.contains(where: { $0.taskID == taskID }) else {
            throw AtlasError.local("This question is no longer open.")
        }
        return result
    }

    var canSendQuestion: Bool {
        !importingModelPack && !voiceState.needsReview && !voiceState.isListening && voiceState != .asking
            && AskDraft.accepted(question) != nil
            && (!composerSources.isEmpty || (!reviewingAdminLetter
                && (MemoryRecallIntent.topic(from: question) != nil || Capabilities.isCapabilityQuestion(question) || ChangeSummary.isChangeQuestion(question)
                    || ContextExcerpt.isRequest(question) || DirectMailIntent.phrase(from: question) != nil || (financeServed && SavedPortfolioIntent.matches(question)))))
    }

    var canAskSavedFacts: Bool {
        !reviewingAdminLetter && !busy && !savingMemory && !voiceState.needsReview
            && !voiceState.isListening && voiceState != .asking && MemoryRecallIntent.selectedTopic(from: question) != nil
    }

    /// The memory task never enters the ordinary question runner or its persisted history.
    func askSavedFacts() {
        guard canAskSavedFacts, let topic = MemoryRecallIntent.selectedTopic(from: question) else { return }
        question = ""
        recallRequest = MemoryRecallRequest(topic: topic)
    }

    var canAskWithSpecialists: Bool {
        canSendQuestion && !reviewingAdminLetter && !busy && DirectMailIntent.phrase(from: question) == nil
            && (2...31).contains(composerSources.count)
    }

    func readSpecialistReceipt(_ taskID: String) async throws -> SpecialistWork {
        guard let client, selection == .ask, turns.contains(where: { $0.taskID == taskID }) else { throw AtlasError.core(code: "not_found") }
        let access = generation.token()
        let raw = try await Task.detached { try client.specialistReceipt(taskID) }.value
        guard self.client === client, selection == .ask, generation.isCurrent(access), !Task.isCancelled,
              let receipt = SpecialistWork(raw, expectedTask: taskID), receipt.allowed(in: Set(scope)) else {
            throw AtlasError.core(code: "source_denied")
        }
        return receipt
    }

    func ask(readWhenReady: Bool = false, useSpecialists: Bool = false) async {
        if useSpecialists && !canAskWithSpecialists { return }
        guard !importingModelPack, !voiceState.needsReview, !voiceState.isListening, voiceState != .asking else { return }
        guard let text = AskDraft.accepted(question) else { return }
        if !useSpecialists, !reviewingAdminLetter, financeServed, SavedPortfolioIntent.matches(text) {
            guard !busy else { return }
            question = ""
            select(.lifeArea(SourceNames.title("finance")))  // the screen reads the saved snapshot only with the current Finance grant
            return
        }
        if !useSpecialists, !reviewingAdminLetter, let phrase = DirectMailIntent.phrase(from: text) {
            guard !busy, NSApplication.shared.isActive, selection == .ask else { return }
            question = ""
            directMailAskDraft = DirectMailAskDraft(phrase: phrase)
            return
        }
        if !useSpecialists, !reviewingAdminLetter, ContextExcerpt.isRequest(text) {
            guard !busy else { return }
            question = ""
            showingContextExcerpt = true
            return
        }
        if !useSpecialists, !reviewingAdminLetter, ChangeSummary.isChangeQuestion(text) {
            guard !busy else { return }
            question = ""
            showingChangesFromAsk = true
            return
        }
        if !useSpecialists, !reviewingAdminLetter, Capabilities.isCapabilityQuestion(text) {
            guard !busy else { return }
            question = ""
            showingCapabilities = true
            return
        }
        if !useSpecialists, !reviewingAdminLetter, let topic = MemoryRecallIntent.topic(from: text) {
            guard !busy, !savingMemory else { return }
            question = ""
            recallRequest = MemoryRecallRequest(topic: topic)
            return
        }
        guard let client, !text.isEmpty, !composerSources.isEmpty, gate.begin() else { return }  // a second submission while one runs is ignored here, not just by the button
        busy = true; failure = nil; closeEvidence()
        tracker = PhaseTracker()
        let sources = composerSources
        let requestToken = generation.token()
        let readToken = readingGeneration.token()
        let conversation = voiceConversation
        let turn = Turn(question: text, answer: nil, phase: .received, failure: nil, taskID: nil, requestedSources: Set(sources))
        turns.append(turn)
        foregroundTurnID = turn.id
        func turnIndex() -> Int? { turns.firstIndex { $0.id == turn.id } }
        func requestIsCurrent() -> Bool { self.client === client && generation.isCurrent(requestToken) }
        defer { foregroundTurnID = nil; stopNotice = nil; busy = false; gate.end(); resumeVoiceWhenReady() }
        // The flow lives in AtlasKit (QuestionRunner) so its every Stop timing is tested: a cancelled, expired or failed task ends with its own
        // phase and its answer is never fetched, so Stop shows Cancelled, never Failed. Guarded drops a result or an error that returns after the
        // owner changed access while it ran (MAC-20), even if the same source was turned on again since.
        await Guarded.run(
            generation,
            work: {
                try await QuestionRunner.runWithFallback(
                    client: client, question: text, scope: sources, stop: stopSignal, useSpecialists: useSpecialists,
                    onID: { id in
                        if requestIsCurrent(), let index = turnIndex() {
                            turns[index].taskID = id
                            question = ""
                            reviewingAdminLetter = false
                            askSources.reset()
                            clearPrivateAskScope()
                        }
                    },
                    onState: { state in
                        if requestIsCurrent(), let index = turnIndex(), let phase = tracker.update(coreState: state) {
                            turns[index].phase = phase
                            if phase.isTerminal { stopNotice = nil }
                        }
                    },
                    onStopFailed: { if requestIsCurrent() { stopNotice = Self.stopUnconfirmed } }
                )
            },
            deliver: { result in
                guard requestIsCurrent(), let index = turnIndex() else { return }
                switch result.outcome {
                case .answered(let phase, let raw):
                    turns[index].ending = result.ending
                    let view = AnswerView(raw)
                    let withdrawn = Set(sources).subtracting(scope)
                    if (result.ending?.kind == .insufficientEvidence && !withdrawn.isEmpty) || Withdrawal.hides(view, withdrawn: withdrawn) {
                        turns[index].ending = nil
                        turns[index].failure = Withdrawal.removedNotice  // a source it cites was turned off while it ran
                    } else if result.ending?.kind != .insufficientEvidence {
                        turns[index].answer = view
                        let speakingTurn = conversation != nil && conversation == voiceConversation
                        if (readWhenReady || speakingTurn), launch == .ready, selection == .ask, NSApp.isActive, readingGeneration.isCurrent(readToken),
                           !reading, !(raw["limitations"] as? [String] ?? []).contains("answer_withheld") {
                            readAloud(view, continuing: speakingTurn ? conversation : nil)
                        }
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
                guard requestIsCurrent(), let index = turnIndex() else { return }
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
        await loadBackgroundQuestions()
    }

    // MARK: conversation history

    func loadHistory() async {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { return }
        let request = UUID()
        let access = generation.token()
        historyRequest = request
        history = .loading
        let result = await HistoryRunner.load(client: client, query: historyQuery, scope: historyScope)
        guard !Task.isCancelled, self.client === client, historyRequest == request, generation.isCurrent(access) else { return }
        history = result
    }

    var runningQuestion: String? {
        guard let id = foregroundTurnID, runningPhase != nil else { return nil }
        return turns.first(where: { $0.id == id })?.question
    }

    var runningPhase: TaskPhase? {
        guard busy else { return nil }
        guard let id = foregroundTurnID, let phase = turns.first(where: { $0.id == id })?.phase else { return .received }
        return phase.canCancel ? phase : nil
    }

    func loadBackgroundQuestions() async {
        guard !sourceWithdrawalPending, !appleAccountReviewPending else { return }
        let ticket = UUID()
        let access = generation.token()
        backgroundRequest = ticket
        guard let client else {
            backgroundQuestions = []
            backgroundQuestionNotice = "Connect to Atlas to check for questions still running."
            return
        }
        let raw = try? await Task.detached { try client.conversations(query: "", scope: "pending") }.value
        guard !Task.isCancelled, self.client === client, backgroundRequest == ticket, generation.isCurrent(access) else { return }
        guard let raw else {
            backgroundQuestions = []
            backgroundQuestionNotice = "Atlas could not check for background questions. They may still be running."
            return
        }
        let result = HistoryOutcome.from(raw)
        switch result {
        case .loaded(let page), .partial(let page, _):
            let available = Set(scope)
            backgroundQuestions = page.entries.filter {
                $0.answer == .pending && $0.id != stopSignal.taskID && ($0.sourceScope?.isSubset(of: available) ?? false)
            }
            backgroundQuestionNotice = page.more ? "Some background questions are not shown here. Search your conversation history to find an older one." : nil
        case .empty:
            backgroundQuestions = []
            backgroundQuestionNotice = nil
        default:
            backgroundQuestions = []
            backgroundQuestionNotice = "Atlas could not read the background question list."
        }
    }

    func monitorBackgroundQuestions() async {
        while !Task.isCancelled {
            await loadBackgroundQuestions()
            do { try await Task.sleep(for: .seconds(10)) } catch { return }
        }
    }

    func changeHistory(_ entry: HistoryEntry, _ change: HistoryChange) async {
        guard let client, case .loaded(let page) = history else { return }
        historyMessage = nil
        let token = historyGeneration.token()
        do {
            if change == .delete {
                try await HistoryRunner.delete(client: client, entry: entry)
                guard self.client === client else { return }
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
            guard self.client === client, historyGeneration.isCurrent(token) else { return }
            historyMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error")
        }
    }

    func openHistory(_ entry: HistoryEntry) async {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending, openingHistory.insert(entry.id).inserted else { return }
        defer { openingHistory.remove(entry.id) }
        if entry.answer == .pending {
            guard let original = entry.sourceScope, original.isSubset(of: Set(scope)) else {
                let note = entry.sourceScope == nil ? "Atlas couldn’t confirm the original sources. Ask again with sources you choose." : Withdrawal.staleNotice
                presentHistory(Turn(question: entry.question, answer: nil, phase: nil, failure: nil, taskID: entry.id, note: note))
                return
            }
            await resumeHistory(entry, client: client)
            return
        }
        let token = generation.token()
        let historyToken = historyGeneration.token()
        let canHaveContent = entry.answer == .ready || (entry.answer == .noAnswer && TaskPhase.from(coreState: entry.state) == .failed)
        if canHaveContent, let scope = entry.sourceScope, !scope.isSubset(of: Set(self.scope)) {
            presentHistory(Turn(question: entry.question, answer: nil, phase: nil, failure: nil, taskID: entry.id, note: Withdrawal.removedNotice))
            return
        }
        if entry.answer == .noAnswer, TaskPhase.from(coreState: entry.state) == .failed {
            let result = await QuestionRunner.reopenFailure(client: client, id: entry.id)
            guard self.client === client, generation.isCurrent(token), historyGeneration.isCurrent(historyToken) else { return }
            var turn = Turn(question: entry.question, answer: nil, phase: .failed, failure: nil, taskID: entry.id)
            turn.found = result.found
            turn.requestedSources = entry.sourceScope
            turn.ending = result.ending
            presentHistory(turn)
            return
        }
        let result = await HistoryRunner.open(client: client, entry: entry)
        guard self.client === client, generation.isCurrent(token), historyGeneration.isCurrent(historyToken) else { return }
        switch result {
        case .answer(let view):
            presentHistory(Turn(question: entry.question, answer: view, phase: TaskPhase.from(coreState: entry.state), failure: nil, taskID: entry.id, requestedSources: entry.sourceScope))
        case .notice(let text):
            presentHistory(Turn(question: entry.question, answer: nil, phase: nil, failure: nil, taskID: entry.id, note: text))
        }
    }

    private func presentHistory(_ turn: Turn) {
        if let index = turns.firstIndex(where: { $0.taskID == turn.taskID }) {
            guard turns[index].id != foregroundTurnID else { return }
            turns[index] = turn
        } else {
            turns.append(turn)
        }
        reopenedTurnID = turn.id
    }

    private func resumeHistory(_ entry: HistoryEntry, client: CoreClient) async {
        guard gate.begin() else { return }
        busy = true
        failure = nil
        closeEvidence()
        defer { foregroundTurnID = nil; stopNotice = nil; busy = false; gate.end() }

        let token = generation.token()
        let historyToken = historyGeneration.token()
        let turn = Turn(question: entry.question, answer: nil, phase: TaskPhase.from(coreState: entry.state), failure: nil, taskID: entry.id, requestedSources: entry.sourceScope)
        foregroundTurnID = turn.id
        if let existing = turns.firstIndex(where: { $0.taskID == entry.id }) {
            turns[existing] = turn
        } else {
            turns.append(turn)
        }
        reopenedTurnID = turn.id
        func index() -> Int? { turns.firstIndex { $0.id == turn.id } }
        func isCurrent() -> Bool { self.client === client && generation.isCurrent(token) && historyGeneration.isCurrent(historyToken) }

        do {
            let result = try await QuestionRunner.resumeWithFallback(client: client, id: entry.id, stop: stopSignal) { state in
                if isCurrent(), let i = index() {
                    let phase = TaskPhase.from(coreState: state)
                    turns[i].phase = phase
                    if phase.isTerminal { stopNotice = nil }
                }
            }
            if isCurrent(), let i = index() {
                turns[i].ending = result.ending
                let scopeLost = entry.sourceScope.map { !$0.isSubset(of: Set(self.scope)) } ?? false
                switch result.outcome {
                case .answered(let phase, let raw):
                    turns[i].phase = phase
                    if scopeLost || (raw["limitations"] as? [String] ?? []).contains("answer_withheld") {
                        turns[i].ending = nil
                        turns[i].note = Withdrawal.removedNotice
                    } else if result.ending?.kind != .insufficientEvidence {
                        turns[i].answer = AnswerView(raw)
                    }
                case .ended(let phase):
                    turns[i].phase = phase
                    if scopeLost, result.found != nil { turns[i].note = Withdrawal.removedNotice }
                    else { turns[i].found = result.found }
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
        await loadBackgroundQuestions()
    }

    private func record(task text: String, phase: TaskPhase, id: String) {
        activity.append(ActivityItem(id: id, kind: .task, title: text, detail: phase.label, date: Date(), needsAttention: phase == .failed || phase == .completedWithLimitations))
    }

    func cancel() async {
        guard let client, let turn = foregroundTurnID, runningPhase != nil else { return }
        stopNotice = Self.stopPending // a request is not a confirmed cancellation
        do { try await QuestionRunner.stop(client: client, signal: stopSignal) }  // before the ID is known, run() applies it when the ID arrives
        catch { if turn == foregroundTurnID, runningPhase != nil { stopNotice = Self.stopUnconfirmed } }
    }

    func showEvidence(turn: Turn, citation: CitationView) async {
        guard let client, NSApplication.shared.isActive, !sourceWithdrawalPending, !appleAccountReviewPending,
              let id = turn.taskID, let current = turns.first(where: { $0.id == turn.id && $0.taskID == id }),
              let cited = current.answer?.citations.first(where: { $0.refersToSameEvidence(as: citation) }) else { return }
        let request = UUID()
        evidenceRequest = request
        evidenceTaskID = id
        evidenceRevealNotice = nil
        selectedCitation = citation
        evidence = .loading
        let access = generation.token()
        let inspection = await CitationInspector.load(client: client, taskID: id, index: cited.id, expecting: cited)
        guard evidenceRequest == request, self.client === client, !Task.isCancelled else { return }
        guard generation.isCurrent(access), NSApplication.shared.isActive,
              !sourceWithdrawalPending, !appleAccountReviewPending,
              turns.first(where: { $0.id == turn.id && $0.taskID == id })?.answer?.citations.contains(where: { $0.refersToSameEvidence(as: cited) }) == true
        else { closeEvidence(); return }
        evidence = inspection
    }

    func closeEvidence() {
        evidenceRequest = nil
        evidenceTaskID = nil
        evidenceRevealNotice = nil
        selectedCitation = nil
        evidence = .idle
    }

    func revealEvidenceDocument(request: UUID) async {
        guard evidenceRequest == request, NSApplication.shared.isActive,
              let client, let task = evidenceTaskID, let citation = selectedCitation,
              case .loaded(let current) = evidence, let version = current.documentVersion,
              !sourceWithdrawalPending, !appleAccountReviewPending else { return }
        evidenceRevealNotice = nil
        let access = generation.token()
        do {
            let file = try await Task.detached { try client.revealDocument(task: task, citation: citation.id, version: version) }.value
            guard evidenceRequest == request, evidenceTaskID == task, self.client === client, generation.isCurrent(access),
                  NSApplication.shared.isActive, !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled else { return }
            NSWorkspace.shared.activateFileViewerSelecting([file])
        } catch {
            guard evidenceRequest == request, self.client === client, generation.isCurrent(access),
                  NSApplication.shared.isActive, !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled else { return }
            evidenceRevealNotice = "Atlas couldn’t confirm the original is still available under your current access."
        }
    }

    var canManageSelectedMailAttachments: Bool {
        guard case .loaded(let capabilities) = capabilities, !sourceWithdrawalPending, !appleAccountReviewPending else { return false }
        return capabilities.contains { $0.kind == "feature" && $0.code == "selected_mail_attachment_access" && $0.state == "available" }
    }

    func manageSelectedMailAttachments(_ enabled: Bool? = nil) async throws -> SelectedMailAttachmentAccess {
        guard let client, canManageSelectedMailAttachments, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let reply = try await Task.detached { try client.selectedMailAttachmentAccess(enabled) }.value
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access), NSApplication.shared.isActive,
              !sourceWithdrawalPending, !appleAccountReviewPending else { throw AtlasError.core(code: "source_denied") }
        if enabled != nil {
            if !reply.enabled { closeEvidence() }
            await loadCapabilities()
        }
        return reply
    }

    var canSearchMailboxAttachments: Bool {
        guard !sourceWithdrawalPending, !appleAccountReviewPending, case .loaded(let features) = capabilities else { return false }
        return features.contains { $0.kind == "feature" && $0.code == "mailbox_attachment_search" && $0.state == "available" }
    }

    func beginMailboxAttachmentSearch(_ query: String) async throws -> MailboxAttachmentScope {
        guard let client, canSearchMailboxAttachments, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let scope = try await Task.detached { try client.beginMailboxAttachmentSearch(query) }.value
        guard self.client === client, generation.isCurrent(access), canSearchMailboxAttachments,
              NSApplication.shared.isActive, !Task.isCancelled else {
            _ = try? await Task.detached { try client.closeMailboxAttachmentSearch(scope) }.value
            throw AtlasError.core(code: "source_denied")
        }
        return scope
    }

    func pageMailboxAttachmentSearch(_ scope: MailboxAttachmentScope, offset: Int, query: String) async throws -> MailboxAttachmentPage {
        guard let client, canSearchMailboxAttachments, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let result = try await Task.detached { try client.pageMailboxAttachmentSearch(scope, offset: offset, query: query) }.value
        guard self.client === client, generation.isCurrent(access), canSearchMailboxAttachments,
              NSApplication.shared.isActive, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func previewMailboxAttachment(
        _ scope: MailboxAttachmentScope, message: MailboxAttachmentPage.Message, part: SelectedMailAttachmentSearch.Part
    ) async throws -> SelectedMailAttachmentPreview {
        guard let client, canSearchMailboxAttachments, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let exact = try await Task.detached { try client.previewMailboxAttachment(scope, message: message, part: part) }.value
        guard self.client === client, generation.isCurrent(access), canSearchMailboxAttachments,
              NSApplication.shared.isActive, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return exact
    }

    func readMailboxAttachmentScan(
        _ scope: MailboxAttachmentScope, message: MailboxAttachmentPage.Message, part: SelectedMailAttachmentSearch.Part, page: Int?
    ) async throws -> IngredientPhoto.Scan {
        guard let client, canSearchMailboxAttachments, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let worker = Task.detached {
            let input = try client.readMailboxAttachmentScan(scope, message: message, part: part, page: page)
            try Task.checkCancellation()
            if let page = input.page { return try IngredientPhoto.previewAttachmentPDF(input.data, pageNumber: page).scan }
            return try IngredientPhoto.previewAttachmentImage(input.data).scan
        }
        let result = try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
        guard self.client === client, generation.isCurrent(access), canSearchMailboxAttachments,
              NSApplication.shared.isActive, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    var canAskMailboxAttachment: Bool {
        guard canSearchMailboxAttachments, case .loaded(let features) = capabilities else { return false }
        return features.contains { $0.kind == "feature" && $0.code == "mailbox_attachment_ask" && $0.state == "available" }
    }

    func askMailboxAttachment(
        _ scope: MailboxAttachmentScope, message: MailboxAttachmentPage.Message,
        part: SelectedMailAttachmentSearch.Part, question: String
    ) async throws -> MailboxAttachmentAnswer {
        guard let client, canAskMailboxAttachment, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let result = try await Task.detached {
            try client.askMailboxAttachment(scope, message: message, part: part, question: question)
        }.value
        guard self.client === client, generation.isCurrent(access), canAskMailboxAttachment,
              NSApplication.shared.isActive, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func closeMailboxAttachmentSearch(_ scope: MailboxAttachmentScope) async {
        guard let client else { return }
        _ = try? await Task.detached { try client.closeMailboxAttachmentSearch(scope) }.value
    }

    func selectedMailAttachmentControls(request: UUID?) -> SelectedMailAttachmentControls? {
        guard let request, evidenceRequest == request, NSApplication.shared.isActive, let client,
              !sourceWithdrawalPending, !appleAccountReviewPending,
              case .loaded(let shown) = evidence, let target = shown.selectedMailAttachment,
              case .loaded(let features) = capabilities,
              features.contains(where: { $0.kind == "feature" && $0.code == "selected_mail_attachment_review" && $0.state == "available" })
        else { return nil }
        let access = generation.token()
        let current: @MainActor () -> Bool = { [weak self] in
            guard let self, self.client === client, self.evidenceRequest == request, self.generation.isCurrent(access),
                  !self.sourceWithdrawalPending, !self.appleAccountReviewPending, NSApplication.shared.isActive,
                  case .loaded(let now) = self.evidence, now.selectedMailAttachment == target,
                  case .loaded(let features) = self.capabilities
            else { return false }
            return features.contains { $0.kind == "feature" && $0.code == "selected_mail_attachment_review" && $0.state == "available" }
        }
        let close: @MainActor (SelectedMailAttachmentChoices) async -> Void = { review in
            _ = try? await Task.detached { try client.closeSelectedMailAttachmentReview(review) }.value
        }
        let lookup: SelectedMailAttachmentControls.Lookup?
        if features.contains(where: {
            $0.kind == "feature" && $0.code == "selected_mail_attachment_search" && $0.state == "available"
        }) {
            lookup = { review, choices, query in
                guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
                let search = try await Task.detached {
                    try client.searchSelectedMailAttachmentPreviews(review, choices: choices, query: query)
                }.value
                guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
                return search
            }
        } else {
            lookup = nil
        }
        return SelectedMailAttachmentControls(open: {
            guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
            let review = try await Task.detached {
                try client.beginSelectedMailAttachmentReview(sourceID: target.sourceID, expectedBody: target.messageVersion)
            }.value
            guard current(), !Task.isCancelled else {
                await close(review)
                throw AtlasError.core(code: "source_denied")
            }
            return review
        }, preview: { review, choice in
            guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
            let snippet = try await Task.detached { try client.previewSelectedMailAttachment(review, choice: choice) }.value
            guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
            return snippet
        }, readScan: { review, choice, page in
            guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
            let local = Task.detached {
                let input = try client.readSelectedMailAttachmentScan(review, choice: choice, page: page)
                try Task.checkCancellation()
                if let page = input.page { return try IngredientPhoto.previewAttachmentPDF(input.data, pageNumber: page).scan }
                return try IngredientPhoto.previewAttachmentImage(input.data).scan
            }
            let scan = try await withTaskCancellationHandler {
                try await local.value
            } onCancel: { local.cancel() }
            guard current(), !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
            return scan
        }, lookup: lookup, close: close)
    }

    func loadCitationContext(request: UUID) async -> CitationContext? {
        guard evidenceRequest == request, let client, let task = evidenceTaskID, let citation = selectedCitation,
              case .loaded(let current) = evidence, !sourceWithdrawalPending, !appleAccountReviewPending,
              NSApplication.shared.isActive else { return nil }
        let access = generation.token()
        let preview = await CitationInspector.context(client: client, taskID: task, citation: citation, inspection: current)
        guard evidenceRequest == request, self.client === client, generation.isCurrent(access),
              NSApplication.shared.isActive, !Task.isCancelled else { return nil }
        return preview
    }

    func saveCitedMemory(_ text: String, request: UUID) async -> Bool {
        guard evidenceRequest == request, let client, let task = evidenceTaskID, let citation = selectedCitation,
              case .loaded(let current) = evidence, !sourceWithdrawalPending, !appleAccountReviewPending,
              NSApplication.shared.isActive else { return false }
        let access = generation.token()
        let index = citation.id, version = current.sourceVersionSHA256
        do {
            _ = try await Task.detached {
                try client.remember(text, options: [
                    "citation": ["task_id": task, "citation_index": index, "expected_version": version]
                ])
            }.value
            return evidenceRequest == request && self.client === client && generation.isCurrent(access) && !Task.isCancelled
        } catch { return false }
    }

    // MARK: approvals (exact action, exact payload; the owner decides)

    /// Propose a typed action as the owner. If it needs approval the sheet shows the exact payload; nothing runs until the owner approves.
    func propose(action: String, payload: [String: Any]) async {
        guard !appleAccountReviewPending, let client, approvalRequest == nil, approval == nil else { return }
        let request = UUID(), started = Date()
        approvalRequest = request
        defer { if approvalRequest == request { approvalRequest = nil } }
        do {
            let outcome = try await Task.detached { try client.act(action, payload: payload) }.value
            guard self.client === client, approvalRequest == request else { return }
            switch ProposalRunner.step(outcome, action: action, title: nil, now: started) {
            case .needsApproval(let flow, let exact): presentApproval(flow, exact: exact)
            case .done:
                activity.append(ActivityItem(id: UUID().uuidString, kind: .action, title: action, detail: "Done", date: Date()))
            case .refused(let text): failure = text
            }
        } catch { if approvalRequest == request { failure = (error as? AtlasError)?.message } }
    }

    func searchApprovalHistory(_ query: String) async throws -> ApprovalHistoryPage {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let found = try await Task.detached { try client.approvalHistory(query) }.value
        guard self.client === client, generation.isCurrent(access), !appleAccountReviewPending,
              !sourceWithdrawalPending, selection == .activity else { throw AtlasError.core(code: "source_denied") }
        return found
    }

    func readPendingApprovals() async throws -> PendingApprovalPage {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let found = try await Task.detached { try client.pendingApprovals() }.value
        guard self.client === client, generation.isCurrent(access), !appleAccountReviewPending,
              !sourceWithdrawalPending, selection == .activity else { throw AtlasError.core(code: "source_denied") }
        return found
    }

    func reopenPendingApproval(_ entry: PendingApprovalPage.Entry) async -> Bool {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending, selection == .activity,
              approvalRequest == nil, approval == nil, entry.expiresAt > .now else { return false }
        let request = UUID(), access = generation.token()
        approvalRequest = request
        defer { if approvalRequest == request { approvalRequest = nil } }
        do {
            let raw = try await Task.detached { try client.reviewPendingApproval(entry.id) }.value
            guard let action = raw["action"] as? String, action == entry.action,
                  let outcome = raw["outcome"] as? [String: Any], outcome["approval_id"] as? String == entry.id else { return false }
            var title = ApprovalDescriber.standardTitle(action)
            if title == nil {
                let listing = try await Task.detached { try client.connectors() }.value
                if case .loaded(let connectors) = ConnectionsOutcome.from(listing) {
                    title = connectors.filter(\.isConnected).flatMap { connector in
                        connector.changes.filter { $0.asksFirst && connector.id + "." + $0.name == action }
                    }.first?.title
                }
            }
            guard self.client === client, generation.isCurrent(access), approvalRequest == request,
                  !appleAccountReviewPending, !sourceWithdrawalPending, selection == .activity, !Task.isCancelled, NSApplication.shared.isActive,
                  case .needsApproval(let flow, let exact) = ProposalRunner.step(outcome, action: action, title: title, now: .now) else { return false }
            presentApproval(flow, exact: exact)
            return true
        } catch { return false }
    }

    private func presentApproval(_ flow: ApprovalFlow, exact: [String: Any]) {
        approvalClient = client
        approvalPayload = exact
        approval = flow
        updateApprovalActivity(flow, detail: "Waiting for your approval", needsAttention: true)
    }

    private func updateApprovalActivity(_ flow: ApprovalFlow, detail: String, needsAttention: Bool = false) {
        let id = "approval-" + flow.summary.approvalID
        let item = ActivityItem(id: id, kind: .decision, title: flow.summary.title,
                                detail: detail, date: Date(), needsAttention: needsAttention)
        if let index = activity.firstIndex(where: { $0.id == id }) { activity[index] = item }
        else { activity.append(item) }
    }

    /// UC-L12, from the Connections screen: propose one connector action that asks first. The approval sheet shows the exact payload the Core returned;
    /// nothing runs until the owner approves. Returns whether the proposal reached the Core (so the details form can close).
    func proposeConnector(_ draft: ConnectorActionDraft) async -> Bool {
        guard !appleAccountReviewPending, let client, approvalRequest == nil, approval == nil else { return false }
        let request = UUID()
        approvalRequest = request
        pendingConnectorDraft = draft
        connectionMessage = nil
        defer {
            if approvalRequest == request { approvalRequest = nil; pendingConnectorDraft = nil }
        }
        do {
            let step = try await ProposalRunner.propose(client: client, draft: draft)
            guard self.client === client, approvalRequest == request else { return false }
            switch step {
            case .needsApproval(let flow, let exact):
                guard pendingConnectorDraft == draft else {
                    _ = try? await Task.detached { try client.declineApproval(flow.summary.approvalID) }.value
                    if approvalRequest == request { connectionMessage = "The details changed while Atlas prepared the preview. Ask again for the current details." }
                    return false
                }
                presentApproval(flow, exact: exact)
                return true
            case .done:
                activity.append(ActivityItem(id: UUID().uuidString, kind: .action, title: draft.change.title, detail: "Done", date: Date()))
                return pendingConnectorDraft == draft
            case .refused(let why):
                connectionMessage = why
                return false
            }
        } catch {
            if approvalRequest == request { connectionMessage = (error as? AtlasError)?.message }
            return false
        }
    }

    /// The owner edited the details after the preview: the approval no longer applies.
    func connectorDetailsChanged(_ draft: ConnectorActionDraft) {
        if let pending = pendingConnectorDraft, pending.action == draft.action, pending != draft { pendingConnectorDraft = nil }
        guard var flow = approval, flow.summary.action == draft.action else { return }
        ProposalRunner.detailsChanged(&flow, to: draft)
        approval = flow
        if flow.state == .invalidated {
            updateApprovalActivity(flow, detail: "Details changed. This preview can’t be approved.")
            if let client = approvalClient {
                let id = flow.summary.approvalID
                Task.detached { _ = try? client.declineApproval(id) } // invalidate the durable preview too
            }
        }
    }

    private var foregroundApprovalEpoch = UUID()

    func approvalForegroundEnded() {
        foregroundApprovalEpoch = UUID()
    }

    func approveCurrent(_ approvalID: String) async {
        guard !appleAccountReviewPending, !sourceWithdrawalPending, NSApplication.shared.isActive, let client, approvalClient === client, var flow = approval, flow.summary.approvalID == approvalID else { return }
        let exactPayload = approvalPayload, access = generation.token()
        let foreground = foregroundApprovalEpoch
        let now = Date()
        var submitting = flow
        guard submitting.approved(now: now) else { return }
        approval = submitting
        updateApprovalActivity(submitting, detail: "Approved. Waiting for the result.")
        await ProposalRunner.approve(client: client, flow: &flow, exactPayload: exactPayload, now: now) {
            NSApplication.shared.isActive && !self.appleAccountReviewPending && !self.sourceWithdrawalPending && self.generation.isCurrent(access)
                && self.client === client && self.approval == submitting && self.foregroundApprovalEpoch == foreground
        }
        if approval == submitting {
            approval = flow
            switch flow.state {
            case .completed: updateApprovalActivity(flow, detail: "Action completed.")
            case .failed(let reason): updateApprovalActivity(flow, detail: reason)
            default: break
            }
        }
    }

    func declineCurrent(_ approvalID: String) async {
        guard let client, approvalClient === client, var flow = approval, flow.summary.approvalID == approvalID,
              flow.beginDeclining() else { return }
        let submitting = flow
        approval = submitting
        updateApprovalActivity(submitting, detail: "Confirming the decline.")
        let confirmed = (try? await Task.detached { try client.declineApproval(approvalID) }.value) == true
        guard self.client === client, approval == submitting else { return }
        flow.declineFinished(confirmed: confirmed)
        approval = flow
        updateApprovalActivity(flow, detail: confirmed ? "Declined. Atlas won’t use this approval." : "Decline not confirmed.")
    }

    func dismissApproval() {
        guard var flow = approval, flow.state != .approved, flow.state != .declining else { return }
        flow.expireIfDue(now: Date())
        if flow.state == .expired { updateApprovalActivity(flow, detail: "Approval expired.") }
        if flow.state == .pending { updateApprovalActivity(flow, detail: "Preview closed without approval.") }
        approval = nil
        approvalPayload = [:]
        approvalClient = nil
    }

    // MARK: governed memory

    @Published private(set) var memoryShowingLaterPage = false
    private var memoryNextCursor: String?
    private var memoryPageQuery: String?
    private var memoryPageCategory: MemoryCategory?

    func hideMemories() {
        memoryRequest = nil
        memories = .idle
        memoryAudit = []
        memoryNextCursor = nil
        memoryPageQuery = nil
        memoryPageCategory = nil
        memoryShowingLaterPage = false
    }

    func canLoadNextMemoryPage(query: String, category: MemoryCategory?) -> Bool {
        memoryNextCursor != nil && query == memoryPageQuery && category == memoryPageCategory
    }

    func loadNextMemoryPage(query: String, category: MemoryCategory?) async {
        guard canLoadNextMemoryPage(query: query, category: category), let cursor = memoryNextCursor else { return }
        await loadMemories(query: query, category: category, cursor: cursor)
    }

    func loadMemories(query: String, category: MemoryCategory? = nil, cursor: String? = nil) async {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending else { return }
        let request = UUID(), access = generation.token()
        memoryRequest = request
        memories = .loading
        memoryAudit = []
        memoryNextCursor = nil
        memoryShowingLaterPage = false
        func current() -> Bool {
            memoryRequest == request && self.client === client && generation.isCurrent(access) && !Task.isCancelled
                && !appleAccountReviewPending && !sourceWithdrawalPending
        }
        do {
            let raw = try await Task.detached { try client.settingsMemoryPage(query, category: category, cursor: cursor) }.value
            guard current() else { return }
            memoryNextCursor = MemoryOutcome.nextSettingsCursor(raw)
            memoryPageQuery = query
            memoryPageCategory = category
            memoryShowingLaterPage = cursor != nil
            memories = MemoryOutcome.listing(raw)
        } catch AtlasError.core("conflict") where cursor != nil {
            if current() { memories = .failed("Saved memories changed while you were browsing. Search again to start from the first page.") }
            return
        } catch {
            if current() { memories = .failed(MemoryOutcome.errorMessage(error)) }
            return
        }
        do {
            let audit = try await MemoryRunner.deletions(client: client)
            if current() { memoryAudit = audit }
        } catch AtlasError.core(let code) where code == "timeout" {
            if current() { memoryAudit = ["Atlas hasn’t confirmed that local cleanup finished. Check again in a moment."] }
        } catch {
            if current() { memoryAudit = ["The deletion history is unavailable."] }
        }
    }

    func previewSavedMemorySource(_ item: MemoryItem, version: Int) async -> MemorySourceSnippet? {
        guard let client, let request = memoryRequest, let fingerprint = item.sourceVersions[version],
              selection == .settings, !appleAccountReviewPending, !sourceWithdrawalPending,
              NSApplication.shared.isActive, item.expiresAt.map({ $0 > Date() }) ?? true else { return nil }
        let access = generation.token(), id = item.memoryId
        do {
            let raw = try await Task.detached { try client.memorySource(id, version: version) }.value
            guard memoryRequest == request, self.client === client, selection == .settings, generation.isCurrent(access),
                  !appleAccountReviewPending, !sourceWithdrawalPending, NSApplication.shared.isActive,
                  item.expiresAt.map({ $0 > Date() }) ?? true, !Task.isCancelled else { return nil }
            return MemorySourceSnippet(raw, expecting: fingerprint)
        } catch { return nil }
    }

    func previewMemoryContext(_ query: String) async throws -> LoadState<[MemoryItem]> {
        try await lookupCurrentMemory(query, preview: true)
    }

    func loadTaskMemoryContext(_ taskID: String) async throws -> LoadState<[MemoryItem]> {
        guard selection == .ask, turns.last?.taskID == taskID, !savingMemory, let client else {
            return .denied("Saved context for this question is unavailable.")
        }
        let epoch = memoryEpoch
        let ticket = generation.token()
        let raw = try await Task.detached { try client.taskMemoryContext(taskID) }.value
        guard self.client === client, selection == .ask, turns.last?.taskID == taskID,
              memoryEpoch == epoch, generation.isCurrent(ticket), !savingMemory else {
            return .denied(Withdrawal.staleNotice)
        }
        return MemoryOutcome.listing(raw)
    }

    func lookupCurrentMemory(_ query: String) async throws -> LoadState<[MemoryItem]> {
        try await lookupCurrentMemory(query, preview: false)
    }

    private func lookupCurrentMemory(_ query: String, preview: Bool) async throws -> LoadState<[MemoryItem]> {
        guard let client else { throw AtlasError.core(code: "not_found") }
        guard !savingMemory else { return .denied("Memory is being changed. Try this lookup again when the change is finished.") }
        let ticket = generation.token()
        let epoch = memoryEpoch
        let response = try await Task.detached {
            if preview { return try client.previewMemoryContext(query) }
            return try client.searchCurrentMemory(query)
        }.value
        guard generation.isCurrent(ticket), memoryEpoch == epoch, self.client === client else { return .denied(Withdrawal.staleNotice) }
        return MemoryOutcome.listing(response)
    }

    func markBriefingMail(_ item: LibraryResult, include: Bool) async -> Bool {
        guard let client, item.sourceType == "mail", selection == .library,
              scope.contains("mail"), !appleAccountReviewPending, !sourceWithdrawalPending else { return false }
        let access = generation.token()
        let id = item.id
        let confirmed = (try? await Task.detached { try client.markBriefingMail(id, include: include) }.value) == true
        return confirmed && self.client === client && selection == .library && generation.isCurrent(access) && scope.contains("mail")
    }

    func previewMemoryPrivacy(sourceID: String) async throws -> MemoryPrivacyPreview {
        guard let client, !savingMemory else { throw AtlasError.core(code: "conflict") }
        let epoch = memoryEpoch
        let ticket = generation.token()
        let preview = try await Task.detached { try client.previewMemoryPrivacy(sourceID: sourceID) }.value
        guard self.client === client, memoryEpoch == epoch, generation.isCurrent(ticket), !savingMemory else {
            throw AtlasError.core(code: "conflict")
        }
        return preview
    }

    func deletePrivacyMatches(_ preview: MemoryPrivacyPreview) async throws -> String {
        guard let client, !savingMemory, !preview.memoryIDs.isEmpty else { throw AtlasError.core(code: "conflict") }
        savingMemory = true
        memoryEpoch = UUID()
        recallRequest = nil
        hideMemories()
        defer { savingMemory = false }
        let response = try await Task.detached { try client.deleteReviewedMemory(preview) }.value
        guard self.client === client else { throw AtlasError.core(code: "not_found") }
        await loadMemories(query: "")
        return MemoryOutcome.deletionMessage(response)
    }

    func changeMemory(_ change: MemoryChange, query: String, reloadSettings: Bool = true, category: MemoryCategory? = nil) async -> Bool {
        guard let client, !savingMemory else { return false }
        savingMemory = true
        memoryEpoch = UUID()
        recallRequest = nil
        hideMemories()
        memoryMessage = nil
        defer { savingMemory = false }
        do {
            memoryMessage = try await MemoryRunner.apply(client: client, change: change)
            if reloadSettings { await loadMemories(query: query, category: category) }
            return true
        } catch {
            if reloadSettings, case .delete = change { await loadMemories(query: query, category: category) }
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

    func loadUnreadableFiles(source: String? = nil, cursor: String? = nil) async {
        clearUnreadableFiles()
        guard let client else {
            unreadableFiles = .unavailable(.coreUnreachable)
            return
        }
        let request = UUID(), access = generation.token()
        unreadableRequest = request
        unreadableFiles = .loading
        do {
            let listing = try await Task.detached {
                if let source { return try client.unreadablePage(source: source, cursor: cursor) }
                return try client.unreadableFiles()
            }.value
            guard !Task.isCancelled, unreadableRequest == request, self.client === client, generation.isCurrent(access) else { return }
            unreadableFiles = .loaded(listing)
        } catch {
            guard !Task.isCancelled, unreadableRequest == request, self.client === client, generation.isCurrent(access) else { return }
            if case AtlasError.core("conflict") = error {
                unreadableFiles = .failed("The index changed. Refresh to see the first page again.")
            } else {
                unreadableFiles = .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
            }
        }
    }

    var canSearchDocumentOCRDrafts: Bool {
        guard case .loaded(let capabilities) = capabilities, !sourceWithdrawalPending, !appleAccountReviewPending else { return false }
        return capabilities.contains { $0.kind == "feature" && $0.code == "automatic_document_ocr_drafts" && $0.state == "available" }
    }

    func searchDocumentOCRDrafts(_ text: String) async throws -> [DocumentOCRDraft] {
        guard let client, canSearchDocumentOCRDrafts, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let hits = try await Task.detached { try client.searchDocumentOCRDrafts(text) }.value
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access), canSearchDocumentOCRDrafts, NSApplication.shared.isActive
        else { throw AtlasError.core(code: "source_denied") }
        return hits
    }

    func changeDocumentOCRReview(_ file: UnreadableFileRow, page: Int, text: String, reviewed: Bool) async throws {
        guard let client, canSearchDocumentOCRDrafts, NSApplication.shared.isActive, !text.isEmpty
        else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let worker = Task.detached {
            try Task.checkCancellation()
            try client.changeDocumentOCRReview(file, page: page, digest: DocumentOCRDraft.digest(text), reviewed: reviewed)
        }
        try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access), canSearchDocumentOCRDrafts, NSApplication.shared.isActive
        else { throw AtlasError.core(code: "source_denied") }
    }

    func readOCRDraftPage(_ draft: DocumentOCRDraft, language: String?) async throws -> IngredientPhoto.PagePreview {
        guard let client, canSearchDocumentOCRDrafts, NSApplication.shared.isActive else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let file = draft.scanTarget
        let worker = Task.detached {
            let input = try client.readIndexedPDFForLocalScan(file, page: draft.page)
            try Task.checkCancellation()
            if language == nil, !input.draft.isEmpty { return try IngredientPhoto.previewPreparedPDF(input, page: draft.page) }
            return try IngredientPhoto.previewAttachmentPDF(input.data, pageNumber: draft.page, language: language)
        }
        let result = try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access), canSearchDocumentOCRDrafts, NSApplication.shared.isActive
        else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func readIndexedPDFPage(_ file: UnreadableFileRow, page: Int, language: String?) async throws -> IngredientPhoto.PagePreview {
        guard let client, NSApplication.shared.isActive, !sourceWithdrawalPending, !appleAccountReviewPending,
              case .loaded(let files) = unreadableFiles, let version = file.scanVersion,
              files.files.contains(where: { $0.id == file.id && $0.scanVersion == version && $0.reviewPages.contains(page) })
        else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token(), prepare = canSearchDocumentOCRDrafts && language == nil
        let worker = Task.detached {
            let input = try client.readIndexedPDFForLocalScan(file, page: page, prepare: prepare)
            try Task.checkCancellation()
            if language == nil, !input.draft.isEmpty { return try IngredientPhoto.previewPreparedPDF(input, page: page) }
            return try IngredientPhoto.previewAttachmentPDF(input.data, pageNumber: page, language: language)
        }
        let result = try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access), NSApplication.shared.isActive,
              !sourceWithdrawalPending, !appleAccountReviewPending,
              case .loaded(let current) = unreadableFiles, current.files.contains(where: { $0.id == file.id && $0.scanVersion == version })
        else { throw AtlasError.core(code: "source_denied") }
        return result
    }

    func identifyUnreadableFile(_ item: UnreadableFileRow) async {
        guard let client, item.identifiable, case .loaded(let listing) = unreadableFiles,
              listing.files.contains(where: { $0.id == item.id && $0.identifiable }) else { return }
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

    func retryUnreadableFile(_ item: UnreadableFileRow) async -> String? {
        guard let client, item.retryable, case .loaded(let listing) = unreadableFiles,
              listing.files.contains(where: { $0.id == item.id }) else { return "This file is no longer available to retry." }
        let ticket = generation.token()
        do {
            try await Task.detached { try client.retryUnreadableFile(item.id) }.value
            guard generation.isCurrent(ticket), self.client === client else { return Withdrawal.staleNotice }
            await loadUnreadableFiles(source: listing.page?.source)
            return "Queued for indexing again. This doesn’t mean the file has been read."
        } catch {
            return "Atlas couldn’t queue that file. Check access and refresh the list."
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

    var documentScanGrantID: String? { composerGrantID("documents") }

    func documentScanBudget(expectedGrant: String, limit: Int?) async throws -> DocumentScanBudget {
        guard let client, documentScanGrantID == expectedGrant else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let budget = try await Task.detached {
            try client.documentScanBudget(limit: limit, expectedGrant: expectedGrant)
        }.value
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access),
              documentScanGrantID == expectedGrant else { throw AtlasError.core(code: "source_denied") }
        return budget
    }

    func readSourceAccessHistory() async throws -> SourceAccessHistory {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        let raw = try await Task.detached { try client.sourceAccessHistory() }.value
        guard self.client === client else { throw AtlasError.core(code: "internal_error") }
        return try SourceAccessHistory.decode(raw)
    }

    func refreshIndexProgress() async {
        guard let client else {
            indexProgress = []
            indexProgressNotice = "Atlas Core is unavailable."
            return
        }
        let request = UUID(), access = generation.token()
        indexProgressRequest = request
        readingIndexProgress = true
        indexProgressNotice = nil
        defer {
            if indexProgressRequest == request { readingIndexProgress = false; indexProgressRequest = nil }
        }
        do {
            let status = try await Task.detached { try client.indexStatus() }.value
            guard !Task.isCancelled, indexProgressRequest == request, generation.isCurrent(access), self.client === client else { return }
            indexProgress = IndexSourceProgress.rows(status, permitted: Set(scope))
            if status["paused"] as? String == "disk_pressure" { indexProgressNotice = IndexStatusLine.diskPressure }
        } catch {
            guard !Task.isCancelled, indexProgressRequest == request, generation.isCurrent(access), self.client === client else { return }
            indexProgress = []
            indexProgressNotice = "Atlas couldn’t confirm indexing progress."
        }
    }

    func loadSettings() async {
        guard let client else { return }
        let token = generation.token()
        do {
            let state = try await Task.detached { try client.consent() }.value
            guard generation.isCurrent(token), self.client === client else { return }
            guard let rows = state["grants"] as? [[String: Any]] else { throw AtlasError.core(code: "internal_error") }
            reconcileStoredWithdrawals(rows)
            reconcileGrants(rows.filter { ($0["revoked"] as? Bool) == false }, platform: SourcePermission.states(in: state))
            recordPermissionGuide(state)
            let settingsToken = generation.token()
            let enabled = Set(grants.compactMap { $0["source_type"] as? String })
            offeredSources = (state["sources"] as? [[String: Any]] ?? []).compactMap { $0["source_type"] as? String }.filter { !enabled.contains($0) }
            let status = try await Task.detached { try client.indexStatus() }.value
            let mode = try await Task.detached { try client.mode() }.value
            guard generation.isCurrent(settingsToken), self.client === client else { return }
            research = mode == "research"
            indexLine = IndexStatusLine.text(status)  // plain words, never the state's code; says when the disk is nearly full (S4-X05)
            await loadDevices()
            await loadAttention()
            await loadStorage()
            await loadKeptNotifications()
            await loadCapabilities()
            await loadConnections()
            await loadWeb()
            await loadUpdates()
            await loadBackups()
        } catch { failure = (error as? AtlasError)?.message }
    }

    /// What needs the owner's attention, from the Core (computed by code from the owner's own records). If the Core has none or cannot say, the group stays hidden.
    @Published private(set) var hasMoreHomeAttention = false

    func loadAttention() async {
        let request = UUID()
        attentionTicket = request
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else {
            attention = []
            hasMoreHomeAttention = false
            paperworkDeadlines = nil
            return
        }
        let access = generation.token(), zone = TimeZone.current, readAt = Date()
        let result = try? await Task.detached { try client.homeAttention(zone: zone, readAt: readAt) }.value
        guard attentionTicket == request, self.client === client, generation.isCurrent(access),
              !sourceWithdrawalPending, !appleAccountReviewPending, !Task.isCancelled else { return }
        attention = result?.items ?? []
        hasMoreHomeAttention = result?.more ?? false
        let calendar = Calendar.current
        paperworkDeadlines = zone.identifier == TimeZone.current.identifier && calendar.isDate(readAt, inSameDayAs: Date()) ? result?.paperwork : nil
    }

    /// The storage view: AtlasKit turns the Core's report into words; this only fetches it. When the Core cannot say, the section stays hidden.
    func readDiagnostics() async throws -> [DiagnosticRow] {
        guard let client else { throw AtlasError.core(code: "not_found") }
        let response = try await Task.detached { try client.diagnostics() }.value
        guard self.client === client else { throw AtlasError.core(code: "not_found") }
        return try DiagnosticRow.rows(response)
    }

    func monitorHostResources() {
        hostResources.start { [weak self] level in
            guard let self else { return }
            self.resourcePressure = level
            Task { await self.flushHostPressure() }
        }
    }

    private func flushHostPressure() async {
        guard let client, !resourceReportInFlight else { return }
        resourceReportInFlight = true
        defer { resourceReportInFlight = false }
        while self.client === client {
            let level = resourcePressure
            do {
                try await Task.detached { try client.reportHostPressure(level.wire) }.value
                guard self.client === client else { return }
                appliedResourcePressure = level == .normal ? nil : "Atlas is holding back background work because this Mac is low on memory or running hot."
            } catch { return }
            if level == resourcePressure { return }
        }
    }

    func loadStorage() async {
        guard let client else { return }
        let token = generation.token()
        let raw = try? await Task.detached { try client.storage() }.value
        guard generation.isCurrent(token), self.client === client else { return }
        storage = raw.flatMap { StorageSummary.view($0) }
    }

    func rebuildLocalIndex(_ source: String) async {
        guard let client, scope.contains(source), !rebuildRequested else { return }
        let token = generation.token()
        rebuildRequested = true
        rebuildMessage = nil
        defer { rebuildRequested = false }
        do {
            let raw = try await Task.detached { try client.rebuildIndex(source) }.value
            guard generation.isCurrent(token), self.client === client else { return }
            if raw["source_type"] as? String != source || !["queued", "rebuilding"].contains(raw["state"] as? String ?? "") {
                rebuildMessage = "Atlas couldn’t confirm the rebuild was queued."
            }
            await loadStorage()
        } catch {
            if generation.isCurrent(token) && self.client === client { rebuildMessage = (error as? AtlasError)?.message ?? "Atlas couldn’t queue that rebuild." }
        }
    }

    /// The Core's kept notifications and category switches. A Core that does not keep them leaves both empty.
    func loadKeptNotifications() async { _ = await applyNotifications { try $0.notifications() } }
    func dismissNotification(_ id: String) async {
        clearBanner(id)
        _ = await applyNotifications { try $0.dismissNotification(id) }
    }

    func readNotification(_ id: String) async {
        clearBanner(id)
        _ = await applyNotifications { try $0.readNotification(id) }
    }

    private func clearBanner(_ id: String) {
        notificationDelivery = UUID()
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [id])
        center.removeDeliveredNotifications(withIdentifiers: [id])
    }

    func setNotificationCategory(_ category: String, on: Bool) async {
        guard pendingNotificationCategories.insert(category).inserted else { return }
        notificationDelivery = UUID()
        defer { pendingNotificationCategories.remove(category) }
        if !on {
            withheldNotificationCategories.insert(category)
            UserDefaults.standard.set(Array(withheldNotificationCategories).sorted(), forKey: Self.notificationCategoryBlockKey)
            let ids = keptNotifications.filter { $0.kind == category }.map(\.id)
            let center = UNUserNotificationCenter.current()
            center.removePendingNotificationRequests(withIdentifiers: ids)
            center.removeDeliveredNotifications(withIdentifiers: ids)
        }
        let confirmed = await applyNotifications { try $0.setNotificationCategory(category, on: on) }
        if on && confirmed && notificationCategories.contains(where: { $0.id == category && $0.on }) {
            withheldNotificationCategories.remove(category)
            UserDefaults.standard.set(Array(withheldNotificationCategories).sorted(), forKey: Self.notificationCategoryBlockKey)
        }
    }

    @discardableResult
    private func applyNotifications(_ call: @escaping @Sendable (CoreClient) throws -> [String: Any]) async -> Bool {
        guard let client, !sourceWithdrawalPending, !appleAccountReviewPending else { return false }
        let request = UUID(), access = generation.token()
        notificationRequest = request
        let raw = try? await Task.detached(operation: { try call(client) }).value
        guard !Task.isCancelled, notificationRequest == request, self.client === client, generation.isCurrent(access),
              !sourceWithdrawalPending, !appleAccountReviewPending else { return false }
        guard let raw, let parsed = KeptNotifications.from(raw) else {
            keptNotifications = []
            notificationCategories = []
            return false
        }
        keptNotifications = parsed.items
        notificationCategories = parsed.categories
        return true
    }

    func readPublicNewsFeed(_ address: String) async throws -> NewsFilePreview {
        guard let client, canReadPublicResult(in: .explore) else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token()
        let raw = try await Task.detached { try client.readPublicNewsFeed(address) }.value
        guard self.client === client, generation.isCurrent(access), canReadPublicResult(in: .explore), !Task.isCancelled else {
            throw AtlasError.core(code: "source_denied")
        }
        return try NewsFilePreview.decode(raw)
    }

    func previewNewsFile(from url: URL) async throws -> NewsFilePreview {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        let raw = try await Task.detached {
            guard let bytes = try? SelectedFileSnapshot.read(url, maxBytes: 24_000),
                  let text = String(data: bytes, encoding: .utf8) else {
                throw AtlasError.local("Choose a stable UTF-8 RSS or Atom file no larger than 24 KB.")
            }
            return try client.newsFile(text)
        }.value
        guard self.client === client else { throw AtlasError.core(code: "internal_error") }
        return try NewsFilePreview.decode(raw)
    }

    func readNews() async -> NewsBriefing? {
        guard let client else { return nil }
        return try? await Task.detached { try NewsBriefing.decode(client.newsBriefing()) }.value
    }

    func importCricketArchive(_ url: URL) async throws -> CricketImportSummary {
        guard let client, url.isFileURL else { throw AtlasError.core(code: "invalid_request") }
        let path = url.path
        let response = try await Task.detached { try client.importCricketArchive(path: path) }.value
        guard self.client === client, let summary = CricketImportSummary.parse(response) else {
            throw AtlasError.local("Atlas couldn’t confirm the archive import.")
        }
        return summary
    }

    func searchSportsCentre(_ question: String) async throws -> SportsCentreReport {
        guard let client, !connectorChanges.contains("sports_feed"), !appleAccountReviewPending,
              !sourceWithdrawalPending else { throw AtlasError.core(code: "source_denied") }
        let access = generation.token(), epoch = sportsConnectionEpoch
        let report = try await Task.detached { try client.sportsCentre(question) }.value
        guard self.client === client, generation.isCurrent(access), sportsConnectionEpoch == epoch,
              !connectorChanges.contains("sports_feed"), !appleAccountReviewPending, !sourceWithdrawalPending,
              !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return report
    }

    func searchSportsSnapshot(_ question: String, from url: URL) async throws -> SportsCentreReport {
        guard let client, !appleAccountReviewPending, !sourceWithdrawalPending else {
            throw AtlasError.core(code: "source_denied")
        }
        let access = generation.token()
        let report = try await Task.detached {
            guard let data = try? SelectedFileSnapshot.read(url, maxBytes: 48_000) else {
                throw AtlasError.local("Choose a stable, nonempty local JSON file no larger than 48 KB, not a shortcut.")
            }
            return try client.sportsCentre(question, localSnapshot: data)
        }.value
        guard self.client === client, generation.isCurrent(access), !appleAccountReviewPending,
              !sourceWithdrawalPending, !Task.isCancelled else { throw AtlasError.core(code: "source_denied") }
        return report
    }

    func testCricketStats(_ question: String) async -> CricketStatsOutcome {
        guard let client, !appleAccountReviewPending else { return .unavailable }
        let access = generation.token()
        do {
            let response = try await Task.detached { try client.cricketStats(question) }.value
            guard self.client === client, generation.isCurrent(access), !appleAccountReviewPending, !Task.isCancelled else { return .unavailable }
            return CricketStatsOutcome.parse(response)
        } catch { return .unavailable }
    }

    func historicalCricket(_ question: String) async -> CricketHistoryOutcome {
        guard let client, !appleAccountReviewPending else { return .unavailable }
        let access = generation.token()
        do {
            let response = try await Task.detached { try client.cricketHistory(question) }.value
            guard self.client === client, generation.isCurrent(access), !appleAccountReviewPending, !Task.isCancelled else { return .unavailable }
            return CricketHistoryOutcome.parse(response)
        } catch { return .unavailable }
    }

    var availablePreparationRecipes: [PreparationWorkflow.Recipe] {
        guard servedRecordDomains.contains(.notes) else { return [] }
        let options: [(PreparationWorkflow.Recipe, OwnDomain)] = [(.event, .calendar), (.trip, .travel)]
        return options.compactMap { recipe, area in
            servedRecordDomains.contains(area) ? recipe : nil
        }
    }

    func savePreparationWorkflow(_ draft: PreparationWorkflow) async -> PreparationWorkflow.Result {
        guard let client, canNavigateWorkspace, NSApplication.shared.isActive,
              availablePreparationRecipes.contains(draft.recipe),
              draft.followUpOn == nil || servedRecordDomains.contains(.commitments) else { return .refused }
        let access = generation.token()
        do {
            let result = try await Task.detached { try client.savePreparation(draft) }.value
            guard self.client === client, generation.isCurrent(access), !Task.isCancelled else { return .unconfirmed }
            return result
        } catch { return .unconfirmed }
    }

    func stopPreparationWorkflow(_ draft: PreparationWorkflow) async -> PreparationWorkflow.StopResult {
        guard let client, canNavigateWorkspace, NSApplication.shared.isActive else { return .unconfirmed }
        let access = generation.token()
        do {
            let result = try await Task.detached { try client.stopPreparation(draft) }.value
            guard self.client === client, generation.isCurrent(access), !Task.isCancelled else { return .unconfirmed }
            return result
        } catch { return .unconfirmed }
    }

    func readWorkflowActions() async -> [CapabilityView]? {
        guard let client else { return nil }
        let access = generation.token()
        let raw: [String: Any]
        do { raw = try await Task.detached { try client.capabilities() }.value }
        catch { return nil }
        guard !Task.isCancelled, self.client === client, generation.isCurrent(access) else { return nil }
        return Capabilities.workflowActions(from: raw)
    }

    /// What Atlas can do now, as the Core computes it; nothing is assumed when the Core cannot say.
    func loadCapabilities() async {
        guard let client else { capabilities = .unavailable(.coreUnreachable); return }
        let request = UUID(), access = generation.token()
        capabilitiesRequest = request
        capabilities = .loading
        let result: LoadState<[CapabilityView]>
        do { result = Capabilities.from(try await Task.detached { try client.capabilities() }.value) }
        catch { result = .unavailable(.unknownState) }
        guard !Task.isCancelled, capabilitiesRequest == request, self.client === client else { return }
        capabilities = generation.isCurrent(access) ? result : .unavailable(.unknownState)
        let advertised = Capabilities.workspaceRecordCodes(capabilities)
        servedRecordDomains = Set(advertised.compactMap(OwnDomain.init(rawValue:)))
        financeServed = advertised.contains("finance")
        healthServed = advertised.contains("health")
    }

    /// Opt-in: the owner turns it on in Settings, and macOS asks once. Off by default; nothing is preselected.
    func setNotifications(_ on: Bool) async {
        let request = UUID()
        notificationIntent = request
        notificationDelivery = UUID()
        let center = UNUserNotificationCenter.current()
        if on {
            notificationPermissionPending = true
            let granted = (try? await center.requestAuthorization(options: [.alert])) ?? false
            guard notificationIntent == request else { return }
            notificationPermissionPending = false
            guard !Task.isCancelled else { return }
            if granted && !notificationsOn { UserDefaults.standard.set(Date(), forKey: Self.notificationEpochKey) }
            notificationsOn = granted
            if !granted { failure = "Notifications are off in macOS. You can allow them in System Settings." }
        } else {
            notificationPermissionPending = false
            notificationsOn = false
            queuedBannerID = nil
            center.removeAllPendingNotificationRequests()
            center.removeAllDeliveredNotifications()
        }
        UserDefaults.standard.set(notificationsOn, forKey: Self.notifyKey)
    }

    private var queuedBannerID: String?

    func receiveBannerOpen(_ id: String) {
        guard id.range(of: "^[A-Za-z0-9._-]{1,160}$", options: .regularExpression) != nil else { return }
        queuedBannerID = id
        bannerOpenRevision = UUID()
        Task { await openQueuedBanner() }
    }

    private func openQueuedBanner() async {
        guard launch == .ready, let client, let id = queuedBannerID else { return }
        queuedBannerID = nil
        guard notificationsOn, !needsGetStarted, !appleAccountReviewPending, !sourceWithdrawalPending else { return }
        let access = generation.token(), receipt = bannerOpenRevision, delivery = notificationDelivery
        let current = try? await Task.detached { try client.notifications() }.value
        guard let current, let parsed = KeptNotifications.from(current),
              self.client === client, queuedBannerID == nil, !Task.isCancelled, notificationsOn, generation.isCurrent(access),
              bannerOpenRevision == receipt, notificationDelivery == delivery, pendingNotificationCategories.isEmpty,
              !appleAccountReviewPending, !sourceWithdrawalPending,
              parsed.items.contains(where: { item in item.id == id && !withheldNotificationCategories.contains(item.kind) && parsed.categories.contains(where: { $0.id == item.kind && $0.on }) })
        else { return }
        select(.activity) // navigation only; approval, read acknowledgement and actions remain separate taps
    }

    /// The Core is the only source of permission, categories and quiet-hours decisions.
    func pollNotificationBanners() async {
        while notificationsOn && !needsGetStarted && !appleAccountReviewPending && !sourceWithdrawalPending && !Task.isCancelled {
            await loadKeptNotifications()
            await deliverNotificationBanners()
            do { try await Task.sleep(for: .seconds(60)) } catch { return }
        }
    }

    private func deliverNotificationBanners() async {
        guard notificationsOn, !needsGetStarted, !appleAccountReviewPending, !sourceWithdrawalPending,
              pendingNotificationCategories.isEmpty, !deliveringBanners, !Task.isCancelled else { return }
        deliveringBanners = true
        defer { deliveringBanners = false }
        let now = Date(), access = generation.token(), delivery = notificationDelivery
        let defaults = UserDefaults.standard
        let since = (defaults.object(forKey: Self.notificationEpochKey) as? Date) ?? now.addingTimeInterval(-86_400)
        let plans = NotificationPlanner.banners(for: keptNotifications, categories: notificationCategories,
                                                alreadyNotified: Set(notified), enabled: notificationsOn, now: now, since: since)
        func current(_ id: String) -> Bool {
            notificationsOn && !appleAccountReviewPending && !sourceWithdrawalPending && !Task.isCancelled
                && generation.isCurrent(access) && notificationDelivery == delivery && pendingNotificationCategories.isEmpty
                && keptNotifications.contains(where: { item in
                    item.id == id && item.unread && !withheldNotificationCategories.contains(item.kind)
                        && notificationCategories.contains(where: { $0.id == item.kind && $0.on })
                })
        }
        let center = UNUserNotificationCenter.current()
        for plan in plans where current(plan.id) {
            let content = UNMutableNotificationContent()
            content.title = plan.title
            content.body = plan.body
            do {
                try await center.add(UNNotificationRequest(identifier: plan.id, content: content, trigger: nil))
                guard current(plan.id) else {
                    center.removePendingNotificationRequests(withIdentifiers: [plan.id])
                    center.removeDeliveredNotifications(withIdentifiers: [plan.id])
                    continue
                }
                notified = Array((notified + [plan.id]).suffix(500))
                defaults.set(notified, forKey: Self.bannerReceiptKey)
            } catch { continue }  // a rejected banner is still visible in Activity and may be retried
        }
    }

    /// Opens a pairing offer on the Core and builds the invite a phone reads. The address is where the owner's phone reaches this Mac (a private network name or a relay they run); it is remembered for next time.
    func hidePairingInvite() {
        pairingRequest = nil
        pairingInvite = nil
        pairingExpiry = nil
        pairingMessage = nil
    }

    func showPairingInvite(address: String) async {
        guard let client, launch == .ready else { return }
        hidePairingInvite()
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let transport = RemoteHTTP(address: trimmed) else {
            pairingMessage = "Enter the HTTPS address your phone will use, or a private HTTP address on your own encrypted network."
            return
        }
        if UserDefaults.standard.bool(forKey: RelayBind.requiresTLSKey), transport.base.scheme?.lowercased() != "https" {
            pairingMessage = "This Mac is set to require HTTPS. Enter the address that matches its trusted certificate."
            return
        }
        let ticket = UUID()
        let access = generation.token()
        pairingRequest = ticket
        do {
            let offer = try await Task.detached { try client.openPairingOffer() }.value
            guard pairingRequest == ticket, launch == .ready, self.client === client, generation.isCurrent(access) else { return }
            guard let expiry = SourceAccessHistory.date(offer["expires_at"]), expiry > .now,
                  let invite = PairingInvite.make(offer: offer, address: trimmed) else {
                pairingMessage = "Atlas could not confirm a current pairing code. Request a new one."
                return
            }
            UserDefaults.standard.set(trimmed, forKey: "atlas.phoneAddress")
            pairingInvite = invite.text
            pairingExpiry = expiry
            pairingMessage = "Single-use. Expires at " + expiry.formatted(date: .omitted, time: .standard) + "."
        } catch {
            if pairingRequest == ticket { pairingMessage = (error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error") }
        }
    }

    func retirePairingCode(at expiry: Date) {
        guard pairingExpiry == expiry, expiry <= .now else { return }
        hidePairingInvite()
        pairingMessage = "This code expired. Request a new one to pair."
    }

    func shareTaskHandoff(_ id: String, device: PairedDeviceAccess) async throws -> Date {
        guard let client, !device.revoked, devices.contains(where: { $0.id == device.id && !$0.revoked })
        else { throw AtlasError.core(code: "not_found") }
        let receipt = try await Task.detached { try client.shareTaskHandoff(id, device: device.id) }.value
        guard self.client === client, receipt["task_id"] as? String == id,
              let expiry = SourceAccessHistory.date(receipt["expires_at"]) else { throw AtlasError.core(code: "internal_error") }
        return expiry
    }

    func revokeTaskHandoff(_ id: String) async throws {
        guard let client else { throw AtlasError.core(code: "internal_error") }
        let receipt = try await Task.detached { try client.revokeTaskHandoff(id) }.value
        guard self.client === client, receipt["revoked"] as? Bool == true else { throw AtlasError.core(code: "internal_error") }
    }

    func loadDevices() async {
        guard let client else { deviceAccess = .unavailable(.coreUnreachable); return }
        let ticket = UUID()
        deviceRequest = ticket
        deviceAccess = .loading
        do {
            let rows = try await Task.detached { try PairedDeviceAccess.decode(client.devices()) }.value
            guard deviceRequest == ticket, self.client === client else { return }
            deviceAccess = rows.isEmpty ? .empty : .loaded(rows)
        } catch {
            guard deviceRequest == ticket, self.client === client else { return }
            deviceAccess = .failed("Atlas could not check which devices have access.")
        }
    }

    func revoke(device: PairedDeviceAccess) async {
        guard let client, !removingDevice, devices.contains(device), !device.revoked else { return }
        removingDevice = true
        deviceRequest = nil
        deviceAccessMessage = nil
        defer { removingDevice = false }
        do {
            let revoked = try await Task.detached { try client.revokeDevice(device.id) }.value
            guard self.client === client, revoked else { throw AtlasError.core(code: "internal_error") }
            deviceAccessMessage = "Atlas revoked access for \(device.label)."
        } catch {
            deviceAccessMessage = "Atlas could not confirm that access was revoked. Refresh the list before trying again."
        }
        await loadDevices()
    }

    /// Research mode lets Atlas use the larger, slower model for harder questions. Only the owner chooses it; it switches off again when Atlas restarts.
    func setResearch(_ on: Bool) async {
        guard let client else { return }
        do { research = (try await Task.detached { try client.setMode(on ? "research" : "default") }.value) == "research" } catch { failure = (error as? AtlasError)?.message }
    }

    private static let appleAccountReviewKey = "atlas.appleAccountReviewPending"
    private static let accountReviewSources: Set<String> = ["mail", "calendar", "contacts", "notes", "photos"]
    @Published private(set) var appleAccountReviewPending = UserDefaults.standard.bool(forKey: AppModel.appleAccountReviewKey)
    private var appleAccountRevision = UUID()
    private var appleAccountObservation: AnyCancellable?

    private func checkAppleAccountContext() {
        let existingSetup = UserDefaults.standard.bool(forKey: Self.completedKey)
        if KeyStore.shouldReviewAppleAccount(existingSetup: existingSetup) {
            requestAppleAccountReview()
        }
    }

    func isHeldForAccountReview(_ source: String) -> Bool {
        appleAccountReviewPending && Self.accountReviewSources.contains(source)
    }

    /// The OS signal also fires for sync changes. Never identify an account or treat it as a new grant.
    func requestAppleAccountReview() {
        appleAccountRevision = UUID()
        UserDefaults.standard.set(true, forKey: Self.appleAccountReviewKey)
        appleAccountReviewPending = true
        hidePairingInvite()
        approvalRequest = nil
        pendingConnectorDraft = nil
        dismissApproval()
        reconcileGrants(grants)
        if let client, launch == .ready {
            let revision = appleAccountRevision
            Task { @MainActor in
                guard self.client === client, revision == appleAccountRevision else { return }
                if !(await sendAppleAccountHold(client)) && revision == appleAccountRevision {
                    sourceResetMessage = "These sources are hidden on this Mac, but Atlas couldn’t confirm the hold for paired devices."
                }
            }
        }
    }

    private func sendAppleAccountHold(_ client: CoreClient) async -> Bool {
        (try? await Task.detached { try client.appleAccountReview(hold: true) }.value) == true
    }

    private func restoreAppleAccountReview() async {
        guard let client else { return }
        if appleAccountReviewPending {
            if !(await sendAppleAccountHold(client)) {
                sourceResetMessage = "These sources are hidden on this Mac, but Atlas couldn’t confirm the hold for paired devices."
            }
            return
        }
        if (try? await Task.detached { try client.appleAccountReview() }.value) == true, self.client === client {
            requestAppleAccountReview()
        }
    }

    /// With explicit confirmation, stop only the affected sources using their existing signed withdrawal.
    /// No source is rebound automatically, and the hold survives a failed or uncertain readback.
    func finishAppleAccountReview() async {
        guard let client, appleAccountReviewPending, !resettingSourceAccess else { return }
        let revision = appleAccountRevision
        resettingSourceAccess = true
        sourceResetMessage = nil
        defer { resettingSourceAccess = false }
        guard await sendAppleAccountHold(client), self.client === client, revision == appleAccountRevision else {
            sourceResetMessage = "Atlas couldn’t confirm that affected sources are paused everywhere. Keep the review open and try again."
            return
        }
        let ids = grants.compactMap { grant -> String? in
            guard let source = grant["source_type"] as? String, Self.accountReviewSources.contains(source) else { return nil }
            return grant["grant_id"] as? String
        }
        for id in ids {
            guard self.client === client, revision == appleAccountRevision else { return }
            do {
                _ = try await Task.detached { try client.withdraw(grantID: id) }.value
                guard self.client === client, revision == appleAccountRevision else { return }
                applyWithdrawal(id)
            } catch {
                // A failed reply does not establish whether withdrawal took effect.
                continue
            }
        }
        guard self.client === client, await refreshConsent(), revision == appleAccountRevision else {
            sourceResetMessage = "Atlas couldn’t confirm that affected sources are off. Keep the review open and try again."
            return
        }
        guard !grants.contains(where: { ($0["source_type"] as? String).map(Self.accountReviewSources.contains) == true }) else {
            sourceResetMessage = "Some affected sources are still enabled. Atlas is keeping them hidden on this Mac."
            return
        }
        do { try KeyStore.confirmAppleAccountBaseline() } catch {
            sourceResetMessage = "Atlas couldn’t record the checked account safely. Affected sources stay paused."
            return
        }
        guard (try? await Task.detached { try client.appleAccountReview(hold: false) }.value) == false,
              self.client === client, revision == appleAccountRevision else {
            sourceResetMessage = "Affected sources are off, but Atlas couldn’t confirm that account review finished. Try again."
            return
        }
        UserDefaults.standard.removeObject(forKey: Self.appleAccountReviewKey)
        appleAccountReviewPending = false
        sourceResetMessage = "Affected sources are off. Review the current account in macOS Settings, then turn on sources individually."
        await loadSettings()
    }

    @Published private(set) var resettingSourceAccess = false
    @Published private(set) var sourceResetMessage: String?

    /// Stop reading sources one at a time through the ordinary signed, durable purge path.
    /// The final fresh state must show zero grants before reporting success.
    func resetSourceAccess() async {
        guard let client, !resettingSourceAccess, withdrawingGrantIDs.isEmpty else { return }
        resettingSourceAccess = true
        sourceResetMessage = nil
        defer { resettingSourceAccess = false }
        let ids = grants.compactMap { $0["grant_id"] as? String }
        reconcileGrants(grants, addingHolds: Set(ids))
        for id in ids {
            guard self.client === client else { return }
            do {
                _ = try await Task.detached { try client.withdraw(grantID: id) }.value
                guard self.client === client else { return }
                applyWithdrawal(id)
            } catch {
                // A failed request may already have taken effect. Read the actual remaining grants below.
                continue
            }
        }
        guard self.client === client else { return }
        if await refreshConsent() {
            sourceResetMessage = grants.isEmpty
                ? "Atlas stopped reading all sources."
                : "Some sources are still enabled in Core. Atlas is keeping them hidden on the Mac; try again in Settings."
        } else {
            sourceResetMessage = "Atlas couldn’t confirm which sources are still enabled. Reopen Settings and check."
        }
        await loadSettings()
    }

    func withdraw(_ grantID: String) async {
        guard let client, !resettingSourceAccess, !grantID.isEmpty, grants.contains(where: { ($0["grant_id"] as? String) == grantID }),
              withdrawingGrantIDs.insert(grantID).inserted else { return }
        defer { withdrawingGrantIDs.remove(grantID) }
        reconcileGrants(grants, addingHolds: [grantID])
        sourceResetMessage = nil
        do {
            _ = try await Task.detached { try client.withdraw(grantID: grantID) }.value
            guard self.client === client else { return }
            applyWithdrawal(grantID)
            await loadSettings()
        } catch {
            guard self.client === client else { return }
            sourceResetMessage = "Atlas hid this source on the Mac but couldn’t confirm that reading stopped. Try Stop reading this again in Settings."
        }
    }

    private func applyWithdrawal(_ grantID: String) {
        // A DELETE acknowledgement is authoritative only for the requested ID.
        // Another grant may have been added after the response snapshot was made.
        confirmStoredWithdrawals([grantID])
        reconcileGrants(grants.filter { ($0["grant_id"] as? String) != grantID })
    }

    private func storeWithdrawals(_ ids: Set<String>) {
        guard ids != durableWithdrawalIDs else { return }
        durableWithdrawalIDs = ids
        if ids.isEmpty { UserDefaults.standard.removeObject(forKey: Self.withdrawalHoldKey) }
        else { UserDefaults.standard.set(ids.sorted(), forKey: Self.withdrawalHoldKey) }
    }

    var sourceWithdrawalPending: Bool { !durableWithdrawalIDs.isEmpty }

    func retryPendingSourceWithdrawals() async {
        guard let client, !resettingSourceAccess, withdrawingGrantIDs.isEmpty else { return }
        resettingSourceAccess = true
        defer { resettingSourceAccess = false }
        sourceResetMessage = nil
        guard await refreshConsent(), self.client === client else {
            sourceResetMessage = "Atlas couldn’t check source access. Try again when the Core is back."
            return
        }
        let ids = durableWithdrawalIDs
        for id in ids.sorted() {
            guard self.client === client else { return }
            guard let _ = try? await Task.detached(operation: { try client.withdraw(grantID: id) }).value,
                  self.client === client else { continue }
            applyWithdrawal(id)
        }
        guard self.client === client else { return }
        let refreshed = await refreshConsent()
        if !refreshed || sourceWithdrawalPending {
            sourceResetMessage = "Atlas still can’t confirm that every selected source is off. You can check again."
        }
    }

    private func reconcileStoredWithdrawals(_ rows: [[String: Any]]) {
        guard let active = WithdrawalHold.active(in: rows) else { return }
        confirmStoredWithdrawals(durableWithdrawalIDs.subtracting(active))
    }

    private func confirmStoredWithdrawals(_ ids: Set<String>) {
        // Keep the in-memory holds for this process, even after confirmation, in case an older read arrives late.
        storeWithdrawals(durableWithdrawalIDs.subtracting(ids))
    }

    func resumeWindowNotificationPolling() {
        windowlessBannerTask?.cancel()
        windowlessBannerTask = nil
    }

    /// The opted-in host can keep serving permitted work. Previous window content is discarded, not saved as a preview.
    func clearClosedWindowPreviews() {
        generation.advance()
        privateSnapshotEpoch = UUID()
        resumeWindowNotificationPolling()
        if notificationsOn, !needsGetStarted, !appleAccountReviewPending, !sourceWithdrawalPending {
            windowlessBannerTask = Task { [weak self] in
                guard let self else { return }
                await self.pollNotificationBanners()
            }
        }
        historyGeneration.advance()
        history = .idle
        historyRequest = nil
        backgroundRequest = nil
        backgroundQuestions = []
        stopVoiceConversation()
        closeEvidence()
        dismissApproval()
        clearReview()
        clearLibrarySearch()
        hideMemories()
        memoryEpoch = UUID()
        recallRequest = nil
        clearLatestBriefing()
        clearChangesPage()
        clearUnreadableFiles()
        finance = .idle
        health = .idle
        turns = []
    }

    func monitorSourceAccess() async {
        while !Task.isCancelled {
            if let client {
                let ticket = generation.token()
                do {
                    let payload = try await Task.detached { try client.consent() }.value
                    if !Task.isCancelled, self.client === client, generation.isCurrent(ticket),
                       let rows = payload["grants"] as? [[String: Any]] {
                        reconcileStoredWithdrawals(rows)
                        reconcileGrants(rows.filter { ($0["revoked"] as? Bool) == false }, platform: SourcePermission.states(in: payload))
                        recordPermissionGuide(payload)
                    }
                } catch AtlasError.core(let code) where code == "forbidden" || code == "unauthenticated" {
                    guard !Task.isCancelled, self.client === client, generation.isCurrent(ticket) else { continue }
                    lockAfterOwnerRefusal()
                    return
                } catch {
                    // A transport failure does not prove access was withdrawn. The next check retries.
                }
            }
            do { try await Task.sleep(for: .seconds(30)) } catch { return }
        }
    }

    private func lockAfterOwnerRefusal() {
        generation.advance()
        privateSnapshotEpoch = UUID()
        clearReview()
        historyGeneration.advance()
        historyRequest = nil
        backgroundRequest = nil
        deviceRequest = nil
        connectionRead = nil
        approvalRequest = nil
        approval = nil
        approvalPayload = [:]
        approvalClient = nil
        pendingConnectorDraft = nil
        hidePairingInvite()
        reconcileGrants([], platform: [:])
        history = .idle
        backgroundQuestions = []
        deviceAccess = .idle
        connections = .idle
        turns = []
        stopVoiceConversation()
        question = ""
        closeEvidence()
        launch = .coreUnavailable("Atlas couldn’t verify the owner. Open Atlas from the account that set it up and try again.")
    }

    private func recordPermissionGuide(_ state: [String: Any]) {
        let defaults = UserDefaults.standard
        var shown = defaults.stringArray(forKey: Self.guidedPermissionKey) ?? []
        for source in state["sources"] as? [[String: Any]] ?? [] {
            guard let id = source["system_revocation_id"] as? String, let type = source["source_type"] as? String,
                  !shown.contains(id), let label = Catalogue.shared.sourceKinds[type] else { continue }
            shown.append(id)
            if !permissionGuide.contains(label) { permissionGuide.append(label) }
        }
        defaults.set(Array(shown.suffix(300)), forKey: Self.guidedPermissionKey)
    }

    func dismissPermissionGuide() { permissionGuide = [] }

    private func reconcileGrants(_ current: [[String: Any]], platform: [String: SourcePermission]? = nil, addingHolds: Set<String> = []) {
        var nextPlatform = platform ?? platformPermissions
        if appleAccountReviewPending {
            for source in Self.accountReviewSources { nextPlatform[source] = .unknown }
        }
        if !addingHolds.isEmpty {
            storeWithdrawals(durableWithdrawalIDs.union(WithdrawalHold.ids(Array(addingHolds))))
        }
        let nextHolds = withheldGrantIDs.union(addingHolds)
        let nowUsable = SourcePermission.usable(visibleGrants(current, withholding: nextHolds), within: nextPlatform)
        let withdrawn = Withdrawal.withdrawnSources(before: usableGrants, after: nowUsable)
        let hasPhotos = nowUsable.contains { ($0["source_type"] as? String) == "photos" }
        if withdrawn.contains("photos") || (!photoCacheBoundaryObserved && platform != nil && !hasPhotos) {
            let directory = photoCacheDirectory
            Task { _ = await PhotoArchiveTopicCache.shared.purge(root: directory) }
        }
        if platform != nil { photoCacheBoundaryObserved = true }
        let oldIDs = Set(usableGrants.compactMap { $0["grant_id"] as? String })
        let currentIDs = Set(nowUsable.compactMap { $0["grant_id"] as? String })
        if oldIDs != currentIDs {
            generation.advance()
            privateSnapshotEpoch = UUID()
            spaceOrigin = nil
            spaceReturnFocus = nil
            notificationRequest = nil
            keptNotifications = []
            UNUserNotificationCenter.current().removeAllDeliveredNotifications()
            if AskDraft.trimmed(question).isEmpty {
                askSources.reset()
            } else {
                askSources = AskSources.preservingDraft(composerSources, before: usableGrants, after: nowUsable)
                reviewingAdminLetter = false
            }
            clearPrivateAskScope()
            clearReview()
            historyGeneration.advance()
            historyRequest = nil
            history = .idle
            historyMessage = nil
            backgroundRequest = nil
            backgroundQuestions = []
            backgroundQuestionNotice = nil
            memoryRequest = nil
            memoryEpoch = UUID()
            recallRequest = nil
            memories = .idle
            memoryAudit = []
            if libraryOfflineDraft {
                clearLibrarySearch()
            } else {
                librarySources.reset()
            }
            libraryRequest = nil
            library = .idle
            libraryFilter = nil
            indexProgressRequest = nil
            indexProgress = []
            indexLine = ""
            readingIndexProgress = false
            indexProgressNotice = nil
        }
        withheldGrantIDs = nextHolds
        platformPermissions = nextPlatform
        grants = current
        guard !withdrawn.isEmpty else { return }
        highlights = nil
        highlightsNote = nil
        storage = nil
        rebuildMessage = nil
        stopVoiceConversation()
        finance = .idle
        health = .idle
        library = Withdrawal.library(library, withdrawn: withdrawn)
        clearLatestBriefing()
        clearChangesPage()
        clearUnreadableFiles()
        watcherRequest = nil
        sourceWatchers = .idle
        watcherMessage = nil
        closeEvidence()
        for index in turns.indices {
            let scopeChanged = Withdrawal.hidesScreenResult(requested: turns[index].requestedSources, withdrawn: withdrawn)
            if turns[index].ending?.kind == .insufficientEvidence {
                turns[index].ending = TaskEnding(kind: .insufficientEvidence)
            }
            if let answer = turns[index].answer, scopeChanged || Withdrawal.hides(answer, withdrawn: withdrawn) {
                turns[index].answer = nil
                turns[index].failure = Withdrawal.removedNotice
            }
            if let found = turns[index].found, scopeChanged || Withdrawal.hides(found, withdrawn: withdrawn) {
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
    @Environment(\.colorSchemeContrast) private var contrast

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
            if variant == "approval" { UITestApprovalPanel() }
            else if has("theme") { contained.background(Theme(scheme, contrast: contrast).background) }
            else { contained }
        }
    }
}

/// Real presentation component with synthetic details; these buttons have no Core, Keychain or external effects.
private struct UITestApprovalPanel: View {
    @State private var displayed = false
    @State private var expired = false
    @State private var outcome = "No decision taken"

    var body: some View {
        VStack(spacing: Space.md) {
            Button("Review synthetic approval") { expired = false; displayed = true }
            Button("Review expired synthetic approval") { expired = true; displayed = true }
            Text(outcome)
        }.sheet(isPresented: $displayed) {
            if let summary = ApprovalDescriber.describe(approvalID: "preview-only", action: "travel.book",
                payload: ["provider": "Synthetic Example Rail", "total_minor": Int64(12345), "currency": "EUR"], category: 2) {
                ApprovalSheet(flow: ApprovalFlow(summary: summary, expiresAt: .now.addingTimeInterval(expired ? -60 : 600)),
                              approve: { outcome = "Synthetic approve selected"; displayed = false },
                              decline: { outcome = "Synthetic decline selected"; displayed = false },
                              close: { displayed = false })
                    .dynamicTypeSize(.accessibility3)
            }
        }
    }
}
#endif
