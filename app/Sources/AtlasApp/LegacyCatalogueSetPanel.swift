import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct LegacyCatalogueSetPanel: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var choosing = false
    @State private var choosingDestination = false
    @State private var files: [URL] = []
    @State private var keys: [String] = []
    @State private var phrase = ""
    @State private var confirmation = ""
    @State private var job: UUID?
    @State private var review: LegacyCatalogueSet?
    @State private var saved: LegacyCatalogueSet?
    @State private var rehearsal: LegacyCatalogueSet?
    @State private var notice: String?

    private var ready: Bool {
        job == nil && LegacyCatalogueSet.range.contains(files.count) && files.count == keys.count
        && keys.allSatisfy(BackupInspection.acceptsPhrase)
    }

    private var readyToSeal: Bool {
        ready && review != nil && phrase.count >= 12 && BackupInspection.acceptsPhrase(phrase) && phrase == confirmation
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Protect several old Atlas exports",
                       subtitle: "Save two to six old databases in one encrypted recovery file. Original photos and documents still need their own backup.")
            Button("Choose old exports…") { choosing = true }.disabled(job != nil)
                .fileImporter(isPresented: $choosing, allowedContentTypes: [.data], allowsMultipleSelection: true) { response in
                    guard case .success(let picked) = response else { return }
                    clear()
                    if LegacyCatalogueSet.range.contains(picked.count), Set(picked).count == picked.count {
                        files = picked
                        keys = Array(repeating: "", count: picked.count)
                    } else {
                        notice = "Choose two to six different exports."
                    }
                }
            if !files.isEmpty { selections }
            if let review { sealControls(review) }
            if let saved {
                Text("Keep this recovery code with your backup instructions. The code is not the passphrase.")
                Text(verbatim: saved.review).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
            }
            if job != nil { ProgressView("Checking exact catalogue bytes…") }
            if let notice { StateNotice(text: notice) }
            Button("Done") { dismiss() }.disabled(job != nil)
        }
        .padding(Space.xl).frame(width: 520).interactiveDismissDisabled(job != nil)
        .onChange(of: phase) { _, value in if value == .background { clear() } }
        .onDisappear(perform: clear)
    }

    private var selections: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            ForEach(files, id: \.self) { file in
                if let index = files.firstIndex(of: file) {
                    LabeledContent("Export \(index + 1)", value: file.lastPathComponent)
                    SecureField("Old key for export \(index + 1), if encrypted", text: oldKey(at: index, for: file))
                }
            }
            Button("Review selected exports", action: prepare).disabled(!ready)
        }.disabled(job != nil)
    }

    private func oldKey(at index: Int, for file: URL) -> Binding<String> {
        Binding(get: {
            guard files.indices.contains(index), files[index] == file, keys.indices.contains(index) else { return "" }
            return keys[index]
        }, set: { value in
            guard files.indices.contains(index), files[index] == file, keys.indices.contains(index) else { return }
            keys[index] = value
        })
    }

    private func sealControls(_ report: LegacyCatalogueSet) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            ForEach(report.catalogues) { member in
                Text("Export \(member.position): \(member.kind.title), \(member.databaseBytes.formatted()) bytes")
            }
            Button("Check what can be imported", action: rehearse).disabled(!ready)
            if let rehearsal, let routes = rehearsal.migrationRoutes {
                ForEach(routes) { route in
                    Text("Export \(route.position): " + route.description).font(.caption)
                }
            }
            Text("Enter old keys again if needed. Atlas rechecks all exports before saving. It doesn’t restore any access.")
                .font(.caption)
            SecureField("New recovery passphrase", text: $phrase)
            SecureField("Repeat new recovery passphrase", text: $confirmation)
            Button("Choose a private folder and save…") { choosingDestination = true }.disabled(!readyToSeal)
                .fileImporter(isPresented: $choosingDestination, allowedContentTypes: [.folder]) { response in
                    if case .success(let folder) = response { seal(folder) }
                }
        }.disabled(job != nil)
    }

    private func prepare() {
        guard ready else { return }
        let ticket = UUID(), selected = files, entered = keys
        job = ticket
        keys = Array(repeating: "", count: selected.count)
        review = nil
        saved = nil
        rehearsal = nil
        notice = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.previewLegacyCatalogueSet(selected, keys: entered)
            }.value
            guard job == ticket, phase != .background, selected == files else { return }
            job = nil
            review = result
            if result == nil { notice = "Atlas couldn’t verify every export. Check the selection and any encryption keys. Nothing was copied." }
        }
    }

    private func rehearse() {
        guard ready, let review else { return }
        let ticket = UUID(), selected = files, entered = keys
        job = ticket
        keys = Array(repeating: "", count: selected.count)
        rehearsal = nil
        notice = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.rehearseLegacyCatalogueSet(selected, keys: entered, review: review.review)
            }.value
            guard job == ticket, phase != .background, self.review == review else { return }
            job = nil
            rehearsal = result
            if result == nil { notice = "Atlas couldn’t confirm import coverage. Check the reviewed files and any old keys. Nothing was imported." }
        }
    }

    private func seal(_ folder: URL) {
        guard readyToSeal, let review else { return }
        let ticket = UUID(), selected = files, entered = keys, passphrase = phrase
        let date = ISO8601DateFormatter().string(from: Date.now).replacingOccurrences(of: ":", with: "-")
        let destination = folder.appendingPathComponent("Atlas-catalogues-\(date).atlasvaultset")
        job = ticket
        keys = Array(repeating: "", count: selected.count)
        phrase = ""
        confirmation = ""
        notice = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.sealLegacyCatalogueSet(selected, keys: entered, folder: folder, destination: destination,
                                                phrase: passphrase, review: review.review)
            }.value
            guard job == ticket, phase != .background, selected == files else { return }
            job = nil
            if let result {
                self.review = nil
                saved = result
                notice = "Saved \(destination.lastPathComponent). All \(selected.count) catalogues were authenticated. The originals are unchanged."
            } else {
                notice = "Atlas couldn’t confirm the save. Check the private folder before retrying. No source was enabled."
            }
        }
    }

    private func clear() {
        job = nil
        files = []
        keys = []
        phrase = ""
        confirmation = ""
        review = nil
        saved = nil
        rehearsal = nil
        notice = nil
    }
}

struct LegacyCatalogueSetRecoveryPanel: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var choosing = false
    @State private var choosingDestination = false
    @State private var choosingAllDestination = false
    @State private var file: URL?
    @State private var reviewCode = ""
    @State private var phrase = ""
    @State private var verified: LegacyCatalogueSet?
    @State private var position: Int?
    @State private var job: UUID?
    @State private var notice: String?

    private var ready: Bool {
        job == nil && file != nil && LegacyCatalogueSet.acceptsDigest(reviewCode)
        && BackupInspection.acceptsPhrase(phrase) && phrase.count >= 12
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Recover one protected Atlas export",
                       subtitle: "Check the complete backup, then save one encrypted catalogue without restoring any permissions.")
            Button("Choose a protected catalogue set…") { choosing = true }.disabled(job != nil)
                .fileImporter(isPresented: $choosing, allowedContentTypes: [.data]) { selection in
                    guard case .success(let picked) = selection else { return }
                    clear()
                    if picked.pathExtension.lowercased() == "atlasvaultset" { file = picked }
                    else { notice = "Choose an Atlas catalogue set (.atlasvaultset)." }
                }
            if let file { LabeledContent("Selected set", value: file.lastPathComponent) }
            TextField("Recovery code", text: $reviewCode).onChange(of: reviewCode) { verified = nil; position = nil }
                .disabled(job != nil)
            SecureField("Set passphrase", text: $phrase).disabled(job != nil)
            Button("Check every catalogue", action: verify).disabled(!ready)
            if let verified {
                Text("All \(verified.catalogues.count) catalogues were authenticated. Re-enter the passphrase to save one.")
                    .font(.caption)
                Picker("Catalogue to recover", selection: $position) {
                    Text("Choose one catalogue").tag(nil as Int?)
                    ForEach(verified.catalogues) { catalogue in
                        Text("Export \(catalogue.position): \(catalogue.kind.title)").tag(Optional(catalogue.position))
                    }
                }.disabled(job != nil)
                Button("Choose a private folder and recover…") { choosingDestination = true }
                    .disabled(!ready || position == nil)
                    .fileImporter(isPresented: $choosingDestination, allowedContentTypes: [.folder]) { selection in
                        if case .success(let folder) = selection { recover(folder) }
                    }
                Button("Recover all to a new private folder…") { choosingAllDestination = true }
                    .disabled(!ready)
                    .fileImporter(isPresented: $choosingAllDestination, allowedContentTypes: [.folder]) { selection in
                        if case .success(let folder) = selection { recover(folder, all: true) }
                    }
            }
            if job != nil { ProgressView("Authenticating the whole catalogue set…") }
            if let notice { StateNotice(text: notice) }
            Button("Done") { dismiss() }.disabled(job != nil)
        }
        .padding(Space.xl).frame(width: 520).interactiveDismissDisabled(job != nil)
        .onChange(of: phase) { _, value in if value == .background { clear() } }
        .onDisappear(perform: clear)
    }

    private func verify() {
        guard ready, let file else { return }
        let ticket = UUID(), entered = phrase, code = reviewCode
        job = ticket
        phrase = ""
        verified = nil
        position = nil
        notice = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.verifyLegacyCatalogueSet(file, phrase: entered, review: code)
            }.value
            guard job == ticket, self.file == file, phase != .background, reviewCode == code else { return }
            job = nil
            verified = result
            if result == nil { notice = "Atlas couldn’t authenticate the whole set. Check the file, code and passphrase. Nothing was copied." }
        }
    }

    private func recover(_ folder: URL, all: Bool = false) {
        guard ready, let file, let verified, verified.review == reviewCode else { return }
        let selected = all ? nil : position
        if !all { guard let selected, verified.catalogues.contains(where: { $0.position == selected }) else { return } }
        let ticket = UUID(), entered = phrase, code = reviewCode
        let date = ISO8601DateFormatter().string(from: Date.now).replacingOccurrences(of: ":", with: "-")
        let name = selected.map { "Atlas-catalogue-\($0)-\(date).atlasvault" } ?? "Atlas-catalogues-\(date)"
        let destination = folder.appendingPathComponent(name, isDirectory: all)
        job = ticket
        phrase = ""
        notice = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                if let selected {
                    return Launcher.recoverLegacyCatalogueSetMember(file, folder: folder, destination: destination,
                                                                    position: selected, phrase: entered, review: code)
                }
                return Launcher.recoverAllLegacyCatalogues(file, folder: folder, destination: destination, phrase: entered, review: code)
            }.value
            guard job == ticket, self.file == file, phase != .background, reviewCode == code else { return }
            job = nil
            if result != nil {
                notice = "Saved \(destination.lastPathComponent). Use Open an encrypted legacy vault and the same passphrase for each catalogue. Nothing was imported."
            } else {
                notice = "Atlas couldn’t confirm the recovery. Check the chosen folder before retrying."
            }
        }
    }

    private func clear() {
        file = nil
        job = nil
        reviewCode = ""
        phrase = ""
        verified = nil
        position = nil
        notice = nil
    }
}
