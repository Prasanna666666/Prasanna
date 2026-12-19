import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct LegacyInventoryPanel: View {
    var importProject: (@MainActor (LegacyTaskProject) async -> Bool)? = nil
    var importProjectBatch: (@MainActor (URL, String, [LegacyTaskProject]) async -> Bool)? = nil
    var importCommitment: (@MainActor (LegacyCommitmentTask) async -> Bool)? = nil
    var importLibraryProject: (@MainActor (URL, String, LegacyLibraryProject, String) async -> Bool)? = nil
    var importEvent: (@MainActor (LegacyCalendarEvent) async -> Bool)? = nil
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var file: URL?
    @State private var key = ""
    @State private var request: UUID?
    @State private var outcome: LegacyInventoryOutcome?
    @State private var financePreview: LegacyFinancePreview?
    @State private var importKey = ""
    @State private var confirmsFinanceImport = false
    @State private var importing = false
    @State private var financeImportNotice: String?
    @State private var opensVault = false
    @State private var opensCatalogueSet = false
    @State private var restoresCatalogueSet = false
    @State private var sealsCatalogue = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Check an old Atlas export",
                       subtitle: "Choose an offline Finance, Library, Images or Aperture database. Checking an export doesn’t import any records.")
            Button("Choose an export…") { choosing = true }.disabled(request != nil || importing)
            if let file { LabeledContent("Selected file", value: file.lastPathComponent) }
            SecureField("Legacy database key (if encrypted)", text: $key).disabled(request != nil || importing)
                .onChange(of: key) { if !key.isEmpty { outcome = nil } }
            if request != nil { ProgressView("Checking the selected export…") }
            if importing { ProgressView("Checking and importing the reviewed Finance records…") }
            if let financeImportNotice { StateNotice(text: financeImportNotice) }
            if let outcome {
                StateNotice(text: outcome.message)
                if case .inspected(let inventory) = outcome {
                    summary(inventory)
                    if inventory.kind == .finance { financeReview }
                    if let file {
                        Button("Protect the whole catalogue…") { sealsCatalogue = true }
                            .disabled(importing || inventory.databaseDigest == nil)
                            .sheet(isPresented: $sealsCatalogue) {
                                LegacyVaultPanel(source: file, kind: inventory.kind, inspectedSourceDigest: inventory.databaseDigest)
            .atlasForegroundPrivacy(always: true)
                            }
                    }
                    if let file, inventory.kind != .finance {
                        Divider()
                        LegacyRecoveryPanel(source: file, kind: inventory.kind).id(file)
                    }
                }
            }
            AdaptiveControlRow {
                Button("Protect several exports together…") { opensCatalogueSet = true }
                    .sheet(isPresented: $opensCatalogueSet) { LegacyCatalogueSetPanel().atlasForegroundPrivacy(always: true) }
                Button("Recover a protected export…") { restoresCatalogueSet = true }
                    .sheet(isPresented: $restoresCatalogueSet) { LegacyCatalogueSetRecoveryPanel().atlasForegroundPrivacy(always: true) }
            }.disabled(importing || request != nil)
            HStack {
                Button("Check selected export") { inspect() }
                    .disabled(file == nil || request != nil || importing || !BackupInspection.acceptsPhrase(key))
                Button("Open an encrypted legacy vault…") { opensVault = true }
                    .disabled(importing)
                    .sheet(isPresented: $opensVault) { LegacyVaultPanel(source: nil, kind: nil, inspectedSourceDigest: nil, importProject: importProject, importProjectBatch: importProjectBatch, importCommitment: importCommitment, importLibraryProject: importLibraryProject, importEvent: importEvent).atlasForegroundPrivacy(always: true) }
                Button("Done") { dismiss() }.disabled(importing)
            }
        }
        .padding(Space.xl).frame(width: 520)
        .interactiveDismissDisabled(importing)
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.data]) { selection in
            clear()
            if case .success(let picked) = selection { file = picked }
        }
        .onChange(of: scenePhase) { _, phase in if phase == .background { clear() } }
        .onDisappear { clear() }
    }

    private var financeReview: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            LegacyFinancePreviewSummary(preview: financePreview)
            if let preview = financePreview, preview.mappingReconciled, preview.mappedRows > 0 {
                SecureField("Re-enter the old key if the export is encrypted", text: $importKey).disabled(importing)
                Button("Import reviewed Finance records…") { confirmsFinanceImport = true }
                    .disabled(importing || !BackupInspection.acceptsPhrase(importKey))
                    .confirmationDialog("Import \(preview.mappedRows) reviewed Finance records?", isPresented: $confirmsFinanceImport) {
                        Button("Import reviewed records") { importReviewedFinance() }
                        Button("Cancel", role: .cancel) { importKey = "" }
                    } message: {
                        Text("Atlas will check this exact export again before adding records. It won’t change the original, overwrite conflicting records, or connect any account.")
                    }
            }
        }
    }

    private func summary(_ inventory: LegacyInventory) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            LabeledContent("Export type", value: inventory.kind.title)
            LabeledContent("Other tables not inspected", value: inventory.otherTableCount.formatted())
            ScrollView {
                VStack(alignment: .leading, spacing: Space.xs) {
                    ForEach(inventory.knownTables.keys.sorted(), id: \.self) { table in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            LabeledContent(table.replacingOccurrences(of: "_", with: " ").capitalized,
                                           value: inventory.knownTables[table, default: 0].formatted())
                            Text(inventory.mappedTables.contains(table) ? "Some or all rows may be supported" : "No import mapping")
                                .font(.caption)
                        }
                    }
                }
            }.frame(maxHeight: 230)
        }
    }

    private func clear() {
        request = nil
        file = nil
        key = ""
        outcome = nil
        financePreview = nil
        importKey = ""
        confirmsFinanceImport = false
        if !importing { financeImportNotice = nil }
    }

    private func importReviewedFinance() {
        guard !importing, scenePhase != .background, request == nil,
              let file, let preview = financePreview, preview.mappingReconciled,
              BackupInspection.acceptsPhrase(importKey) else { return }
        let entered = importKey
        importKey = ""
        financeImportNotice = nil
        importing = true
        financePreview = nil
        outcome = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.importReviewedLegacyFinance(file, key: entered, preview: preview)
            }.value
            importing = false
            financeImportNotice = result.message
        }
    }

    private func inspect() {
        guard let file, request == nil, BackupInspection.acceptsPhrase(key) else { return }
        let ticket = UUID(), entered = key
        key = ""
        outcome = nil
        financePreview = nil
        financeImportNotice = nil
        importKey = ""
        request = ticket
        Task { @MainActor in
            let (result, preview) = await Task.detached(priority: .userInitiated) {
                let result = Launcher.inspectLegacyExport(file: file, key: entered)
                guard case .inspected(let inventory) = result else { return (result, nil as LegacyFinancePreview?) }
                return (result, Launcher.previewLegacyFinance(file, key: entered, inventory: inventory))
            }.value
            guard request == ticket, scenePhase != .background else { return }
            request = nil
            outcome = result
            financePreview = preview
        }
    }
}

struct LegacyFinancePreviewSummary: View {
    let preview: LegacyFinancePreview?

    var body: some View {
        if let preview {
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(preview.mappingReconciled ? "Finance mapping checked. Nothing was imported."
                     : "Finance mapping did not reconcile. Nothing was imported.")
                LabeledContent("Rows the mapper could read", value: preview.mappedRows.formatted())
                LabeledContent("Rows the mapper rejected", value: preview.unmappableRows.formatted())
                LabeledContent("Other rows kept in the original", value: preview.sourceOnlyRows.formatted())
            }.font(TextStyle.caption)
        } else {
            StateNotice(text: "Atlas couldn’t check the Finance mapping for this exact export. Nothing was imported.")
        }
    }
}
