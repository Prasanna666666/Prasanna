import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct ProtectedConnectionSheet: View {
    @ObservedObject var model: AppModel
    let connector: ConnectorView?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var choosesFile = false
    @State private var choosesFolder = false
    @State private var confirmsReconnect = false
    @State private var phrase = ""
    @State private var confirmation = ""
    @State private var file: URL?
    @State private var preview: ProtectedConnectionPreview?
    @State private var address = ""
    @State private var job: UUID?
    @State private var notice: String?

    private var ready: Bool {
        phase == .active && job == nil && phrase.count >= 12 && BackupInspection.acceptsPhrase(phrase)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            if let connector {
                PageHeader(title: "Protect \(connector.title)",
                           subtitle: "Save one encrypted credential in an offline file. A restore won’t automatically reconnect it.")
                SecureField("New recovery passphrase", text: $phrase)
                SecureField("Repeat passphrase", text: $confirmation)
                Button("Choose a private folder and save…") { choosesFolder = true }
                    .disabled(!ready || phrase != confirmation)
                    .fileImporter(isPresented: $choosesFolder, allowedContentTypes: [.folder]) { picked in
                        if case .success(let folder) = picked { protect(connector, in: folder) }
                    }
            } else {
                PageHeader(title: "Reconnect from an encrypted file",
                           subtitle: "Atlas checks the file offline first. You must enter the exact service address before Atlas tests a new connection.")
                Button("Choose a protected connection file…") { choosesFile = true }
                    .fileImporter(isPresented: $choosesFile, allowedContentTypes: [.data]) { picked in
                        if case .success(let selected) = picked {
                            clear()
                            if selected.pathExtension.lowercased() == "atlasconnection" { file = selected }
                            else { notice = "Choose an Atlas connection file (.atlasconnection)." }
                        }
                    }
                if let file { LabeledContent("Selected file", value: file.lastPathComponent) }
                SecureField("Recovery passphrase", text: $phrase)
                Button("Check file offline", action: inspect).disabled(!ready || file == nil)
                if let preview, let host = preview.host {
                    Text("Saved connection: \(preview.connector) at \(host). Nothing is connected.")
                    TextField("Enter the full saved HTTPS service address", text: $address)
                    Button("Review reconnect…") { confirmsReconnect = true }
                        .disabled(!ready || !preview.acceptsEnteredAddress(address))
                        .confirmationDialog("Test a new connection?", isPresented: $confirmsReconnect) {
                            Button("Verify and reconnect") { reconnect(preview) }
                            Button("Cancel", role: .cancel) { phrase = "" }
                        } message: {
                            Text("Atlas will check \(address) with the saved credential. It won’t overwrite a connection or run any actions.")
                        }
                }
            }
            if job != nil { ProgressView(connector == nil ? "Checking connection recovery…" : "Encrypting the selected connection…") }
            if let notice { StateNotice(text: notice) }
            Button("Done") { dismiss() }
        }
        .disabled(job != nil)
        .padding(Space.xl).frame(width: 520).interactiveDismissDisabled(job != nil)
        .onChange(of: phase) { _, step in if step == .background { clear() } }
        .onDisappear(perform: clear)
    }

    private func protect(_ item: ConnectorView, in folder: URL) {
        guard ready, phrase == confirmation else { return }
        let entered = phrase, ticket = UUID()
        let date = ISO8601DateFormatter().string(from: Date.now).replacingOccurrences(of: ":", with: "-")
        let destination = folder.appendingPathComponent("Atlas-\(item.id)-\(date).atlasconnection")
        job = ticket
        phrase = ""
        confirmation = ""
        Task {
            let scoped = folder.startAccessingSecurityScopedResource()
            defer { if scoped { folder.stopAccessingSecurityScopedResource() } }
            let saved = await model.protectConnection(item.id, destination: destination, phrase: entered)
            guard job == ticket, phase != .background else { return }
            job = nil
            notice = saved ? "Saved \(destination.lastPathComponent). Keep its passphrase separately."
                : "Atlas couldn’t confirm the save. Check the private folder before retrying."
        }
    }

    private func inspect() {
        guard ready, let file else { return }
        let ticket = UUID(), entered = phrase
        phrase = ""
        job = ticket
        preview = nil
        address = ""
        notice = nil
        Task {
            let scoped = file.startAccessingSecurityScopedResource()
            defer { if scoped { file.stopAccessingSecurityScopedResource() } }
            let result = await model.inspectProtectedConnection(file, phrase: entered)
            guard job == ticket, phase != .background, self.file == file else { return }
            job = nil
            preview = result
            if result == nil { notice = "Atlas couldn’t check the file. Check the passphrase and file. No service was contacted." }
        }
    }

    private func reconnect(_ checked: ProtectedConnectionPreview) {
        guard ready, let file, preview == checked, checked.acceptsEnteredAddress(address) else { return }
        let ticket = UUID(), entered = phrase, expected = address
        phrase = ""
        job = ticket
        Task {
            let scoped = file.startAccessingSecurityScopedResource()
            defer { if scoped { file.stopAccessingSecurityScopedResource() } }
            let ok = await model.reconnectProtectedConnection(file, phrase: entered, preview: checked, address: expected)
            guard job == ticket, phase != .background, self.file == file else { return }
            job = nil
            notice = ok ? "Connected and verified. Atlas did not run any actions."
                : "Atlas didn’t reconnect. Check the full address, connection status and passphrase before retrying."
            if ok { preview = nil; address = "" }
        }
    }

    private func clear() {
        phrase = ""
        confirmation = ""
        file = nil
        preview = nil
        address = ""
        notice = nil
        job = nil
    }
}
