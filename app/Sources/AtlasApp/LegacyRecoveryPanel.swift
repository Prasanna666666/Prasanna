import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

/// A verified local export is the starting point. The owner chooses the original files again
/// explicitly; Atlas never looks them up by a stored path or automatically enables access.
struct LegacyRecoveryPanel: View {
    let source: URL
    let kind: LegacyInventory.Kind
    var vaultDigest: String? = nil
    var caseID: Int? = nil
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var saving = false
    @State private var savingLabels = false
    @State private var originals: [URL] = []
    @State private var collection = ""
    @State private var key = ""
    @State private var archiveName = "Atlas-originals"
    @State private var saveZIP = false
    @State private var bundlePhotoDetails = false
    @State private var job: UUID?
    @State private var report: LegacyRecoveryCheck?
    @State private var note: String?

    private var validSelection: Bool {
        !originals.isEmpty && originals.count <= LegacyRecoveryCheck.maxFiles
            && BackupInspection.acceptsPhrase(key) && (vaultDigest == nil || key.count >= 12) && collection.utf8.count <= 640
            && !collection.contains { $0.isNewline || $0 == "\0" }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(caseID.map { "Recover all originals from case \($0)" } ?? "Recover exact originals")
                .font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text(caseID == nil
                 ? "Choose the original files yourself. Atlas compares their bytes with the old catalogue before making any copy."
                 : "Choose every original for this case. Atlas will only publish a complete match. It won’t copy old summaries or open files by their stored paths.").font(.caption)
            if kind == .library && caseID == nil {
                TextField("Old collection name (blank for the inbox)", text: $collection)
                    .onChange(of: collection) { report = nil; note = nil }
            }
            Button("Choose original files…") { choosing = true }
                .fileImporter(isPresented: $choosing, allowedContentTypes: [.data], allowsMultipleSelection: true) { response in
                    guard case .success(let picked) = response else { return }
                    clearSelection()
                    if picked.count <= LegacyRecoveryCheck.maxFiles, Set(picked).count == picked.count {
                        originals = picked
                    } else {
                        note = "Choose up to 100 distinct files. Nothing was checked or copied."
                    }
                }
            if !originals.isEmpty { Text("\(originals.count) selected").font(.caption) }
            SecureField(vaultDigest == nil ? "Legacy database key (if encrypted)" : "Vault passphrase", text: $key)
            AdaptiveControlRow {
                Button("Check selected originals") { check() }.disabled(!validSelection)
                Button(saveZIP ? "Choose a private folder and save ZIP…" : "Recover into a new private folder…") { saving = true }
                    .disabled(!validSelection || !validArchiveName || report?.ready != true)
                    .fileImporter(isPresented: $saving, allowedContentTypes: [.folder]) { response in
                        if case .success(let folder) = response { saveArchive(in: folder) }
                    }
            }
            if vaultDigest != nil && (kind == .images || kind == .aperture) {
                Button("Save verified old photo details…") { savingLabels = true }
                    .disabled(!validSelection || !validArchiveName || report?.ready != true)
                    .fileImporter(isPresented: $savingLabels, allowedContentTypes: [.folder]) { response in
                        if case .success(let folder) = response { savePhotoLabels(in: folder) }
                    }
                Text("Photo details include available camera times, dimensions and old quality decisions. The details file omits people, locations and captions. The original photos keep everything they already contain, including any location tags.").font(.caption)
            }
            if job != nil { ProgressView("Checking or copying selected originals…") }
            if let note { StateNotice(text: note) }
            if let report {
                results(report)
                if report.ready {
                    Toggle("Save as a ZIP instead of a folder", isOn: $saveZIP)
                    if vaultDigest != nil && (kind == .images || kind == .aperture) {
                        Toggle("Include verified old photo details beside these originals", isOn: $bundlePhotoDetails)
                    }
                    TextField(saveZIP ? "Archive name (without .zip)" : "New folder name", text: $archiveName)
                }
            }
            Text(saveZIP ? "The ZIP is not encrypted. Atlas never replaces an existing archive."
                 : "The new folder is not encrypted. Atlas never replaces an existing folder or changes what Documents can access.")
                .font(.caption)
            Text("Choose an existing folder only you can access. Atlas rechecks every file before copying.").font(.caption)
        }
        .disabled(job != nil)
        .onChange(of: scenePhase) { _, phase in if phase == .background { reset() } }
        .onDisappear { reset() }
    }

    private func results(_ report: LegacyRecoveryCheck) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.xs) {
                ForEach(report.items) { row in
                    if originals.indices.contains(row.position - 1) {
                        LabeledContent(originals[row.position - 1].lastPathComponent, value: row.message)
                    }
                }
            }
        }.frame(maxHeight: 125)
    }

    private var validArchiveName: Bool {
        archiveName.range(of: #"\A[A-Za-z0-9][A-Za-z0-9 _-]{0,63}\z"#, options: .regularExpression) != nil
    }

    private func clearSelection() {
        originals = []
        report = nil
        note = nil
    }

    private func reset() {
        clearSelection()
        key = ""
        collection = ""
        archiveName = "Atlas-originals"
        saveZIP = false
        bundlePhotoDetails = false
        job = nil
    }

    private func saveArchive(in folder: URL) {
        guard validSelection, validArchiveName, let report, report.ready, let reviewDigest = report.reviewDigest, job == nil else { return }
        let ticket = UUID(), entered = key, selected = originals, area = collection, catalogue = source, zip = saveZIP, sealed = vaultDigest
        let exactCase = caseID
        let withPhotoDetails = bundlePhotoDetails && (kind == .images || kind == .aperture)
        let destination = folder.appendingPathComponent(archiveName + (zip ? ".zip" : ""), isDirectory: !zip)
        key = ""
        job = ticket
        note = nil
        Task { @MainActor in
            let completed = await Task.detached(priority: .userInitiated) {
                if let sealed, withPhotoDetails {
                    return Launcher.exportVaultMediaLabels(file: catalogue, originals: selected, folder: folder,
                                                          destination: destination, phrase: entered, vaultDigest: sealed,
                                                          reviewDigest: reviewDigest, includeOriginals: true, originalsAsFolder: !zip)
                }
                if let sealed {
                    return Launcher.recoverVaultOriginals(file: catalogue, originals: selected, collection: area,
                                                          folder: folder, destination: destination, phrase: entered,
                                                          vaultDigest: sealed, reviewDigest: reviewDigest, zip: zip, caseID: exactCase)
                }
                if zip {
                    return Launcher.archiveLegacyOriginals(file: catalogue, originals: selected, collection: area,
                                                           folder: folder, destination: destination, key: entered, reviewDigest: reviewDigest)
                }
                return Launcher.recoverLegacyOriginalsFolder(file: catalogue, originals: selected, collection: area,
                                                            folder: folder, destination: destination, key: entered, reviewDigest: reviewDigest)
            }.value
            guard job == ticket, scenePhase != .background else { return }
            job = nil
            self.report = nil
            switch completed {
            case .saved:
                let details = withPhotoDetails ? " and their old photo details" : ""
                note = "Saved \(destination.lastPathComponent) with \(selected.count) verified originals\(details). No source was enabled."
            case .changed: note = "The catalogue or selected files changed after the check. Nothing was copied. Check them again before saving."
            case .unavailable: note = "Atlas couldn’t confirm the copy. Check the selected folder before retrying. It must be private and the output name must be new."
            }
        }
    }

    private func savePhotoLabels(in folder: URL) {
        guard kind == .images || kind == .aperture, let digest = vaultDigest,
              validSelection, validArchiveName, let report, report.ready, let reviewDigest = report.reviewDigest, job == nil else { return }
        let ticket = UUID(), entered = key, selected = originals, catalogue = source
        let destination = folder.appendingPathComponent(archiveName + "-legacy-metadata.json", isDirectory: false)
        key = ""
        job = ticket
        note = nil
        Task { @MainActor in
            let completed = await Task.detached(priority: .userInitiated) {
                Launcher.exportVaultMediaLabels(file: catalogue, originals: selected, folder: folder,
                                                destination: destination, phrase: entered, vaultDigest: digest, reviewDigest: reviewDigest)
            }.value
            guard job == ticket, scenePhase != .background else { return }
            job = nil
            self.report = nil
            switch completed {
            case .saved: note = "Saved private photo details for \(selected.count) verified originals. The photos and source access are unchanged."
            case .changed: note = "The vault or selected files changed. Check them again before exporting."
            case .unavailable: note = "Atlas couldn’t confirm the photo details export. Check the selected private folder before retrying."
            }
        }
    }

    private func check() {
        guard validSelection, job == nil else { return }
        let ticket = UUID(), entered = key, selected = originals, area = collection, catalogue = source, sealed = vaultDigest, exactCase = caseID
        key = ""
        job = ticket
        report = nil
        note = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.checkLegacyOriginals(file: catalogue, originals: selected, collection: area, key: entered, vaultDigest: sealed, caseID: exactCase)
            }.value
            guard job == ticket, scenePhase != .background else { return }
            job = nil
            report = result
            if let result, let required = result.requiredCount {
                note = result.ready ? "All \(required) case originals matched. Nothing was copied."
                    : "This case needs \(required) exact originals. The selection isn’t the complete case. Nothing was copied."
            } else {
                note = result.map { "\($0.matchedCount) of \(selected.count) exact matches. Nothing was copied." }
                    ?? (exactCase != nil ? "Atlas couldn’t verify this complete case. It may include an unavailable or ambiguous original."
                        : sealed == nil ? "Atlas couldn’t check these files. Check the export, collection name and key, then try again."
                        : "Atlas couldn’t check these files. Recheck the selected vault, collection and passphrase.")
            }
        }
    }
}
