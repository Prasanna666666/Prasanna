import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct ReplacementRestorePanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var confirming = false
    @State private var folder: URL?
    @State private var phrase = ""

    private var locked: Bool { model.replacementSetupBusy || model.replacementSetupOutcome?.needsRecoveryReview == true }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Restore Atlas on this Mac", subtitle: "Use a verified Atlas backup and its recovery phrase. Your original backup won’t change.")
            Button("Choose an Atlas backup folder…") { choosing = true }.disabled(locked)
            if let folder { Text(folder.lastPathComponent).font(.caption) }
            SecureField("Recovery phrase", text: $phrase).disabled(locked)
            Text("Atlas checks the backed-up data before installing it here. Sources stay off and paired devices must be linked again.")
                .font(.caption)
            if model.replacementSetupBusy { ProgressView("Restoring checked local records…") }
            if let outcome = model.replacementSetupOutcome { StateNotice(text: outcome.message) }
            HStack {
                Button("Restore from backup…") { confirming = true }
                    .disabled(locked || folder == nil || phrase.isEmpty || !BackupInspection.acceptsPhrase(phrase))
                Button("Start without restoring") { Task { await model.continueWithoutReplacementRestore() } }.disabled(locked)
            }
        }
        .padding(Space.xl)
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { selection in
            if !locked, case .success(let url) = selection { folder = url }
        }
        .confirmationDialog("Restore into this fresh Atlas setup?", isPresented: $confirming) {
            Button("Restore on this Mac") { restore() }
        } message: {
            Text("This restores local records and prepares a fresh owner sign-in. It won’t restore source permissions or reconnect paired devices.")
        }
        .onChange(of: scenePhase) { _, phase in if phase == .background { phrase = "" } }
        .onDisappear { phrase = ""; folder = nil }
    }

    private func restore() {
        guard !locked, let folder, !phrase.isEmpty, BackupInspection.acceptsPhrase(phrase) else { return }
        let entered = phrase
        phrase = ""
        Task { await model.restoreOnReplacementMac(folder: folder, phrase: entered) }
    }
}
