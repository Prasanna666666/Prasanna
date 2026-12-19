import AppKit
import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct BackupInspectionPanel: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var folder: URL?
    @State private var phrase = ""
    @State private var check: UUID?
    @State private var outcome: BackupInspection?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Check a backup for recovery", subtitle: "Choose an individual Atlas backup folder, not the folder that contains multiple backups.")
            Button("Choose backup folder…") { choosing = true }.disabled(check != nil)
            if let folder { Text(folder.lastPathComponent).font(.caption) }
            SecureField("Recovery phrase (optional)", text: $phrase).disabled(check != nil)
                .onChange(of: phrase) { outcome = nil }
            Text("Without the phrase, Atlas checks only file hashes. The phrase is used once for this check and isn’t saved. A rehearsal checks a temporary restored copy without changing your installation.")
                .font(.caption)
            if check != nil { ProgressView("Checking the selected backup…") }
            if let outcome { StateNotice(text: outcome.message) }
            HStack {
                Button("Check selected backup") { verify(rehearse: false) }
                    .disabled(folder == nil || check != nil || !BackupInspection.acceptsPhrase(phrase))
                Button("Rehearse restore") { verify(rehearse: true) }
                    .disabled(folder == nil || check != nil || phrase.isEmpty || !BackupInspection.acceptsPhrase(phrase))
                Button("Done") { dismiss() }
            }
        }
        .padding(Space.xl).frame(width: 520)
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { selection in
            if case .success(let url) = selection {
                folder = url
                outcome = nil
            }
        }
        .onChange(of: scenePhase) { _, phase in if phase == .background { clear() } }
        .onDisappear { clear() }
    }

    private func clear() {
        check = nil
        phrase = ""
        folder = nil
        outcome = nil
    }

    private func verify(rehearse: Bool) {
        guard let folder, check == nil, BackupInspection.acceptsPhrase(phrase), !rehearse || !phrase.isEmpty else { return }
        let ticket = UUID(), entered = phrase
        phrase = ""
        outcome = nil
        check = ticket
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) { Launcher.inspectBackup(folder: folder, phrase: entered, rehearse: rehearse) }.value
            guard check == ticket, scenePhase != .background else { return }
            check = nil
            outcome = result
        }
    }
}
