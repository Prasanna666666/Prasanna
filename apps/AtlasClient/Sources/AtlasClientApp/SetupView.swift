import AtlasRemoteKit
import CryptoKit
import SwiftUI

struct SetupView: View {
    @EnvironmentObject private var model: AppModel
    @State private var invite = ""
    @State private var label = ""
    #if os(macOS)
    @State private var socketPath = NSHomeDirectory() + "/Library/Application Support/Atlas/core/core.sock"
    @State private var candidate: Enrolment?
    private let candidates = KeychainEnrolmentStore(service: "invalid.atlas.client.owner-candidate")
    #endif

    var body: some View {
        Form {
            Section("Join your home Atlas") {
                Text("On the home Mac open Devices, make an invite, and paste it here. It works once, for five minutes.")
                TextField("atlas://pair?…", text: $invite).autocorrectionDisabled()
                TextField("Name for this device", text: $label)
                Button("Pair") { Task { await model.pair(invite: invite, label: label.isEmpty ? "Device" : label) } }
                    .disabled(invite.isEmpty)
            }
            #if os(macOS)
            Section("This Mac hosts Atlas") {
                Text("Once, on a new Atlas data folder, run apps/host/first_owner.py with these two values, start the service, then connect.")
                if let candidate, let key = try? Curve25519.Signing.PrivateKey(rawRepresentation: candidate.keyBytes) {
                    Text("--client-id \(candidate.clientID)").textSelection(.enabled)
                    Text("--public-key \(key.publicKey.rawRepresentation.base64EncodedString())").textSelection(.enabled)
                }
                TextField("Core socket", text: $socketPath)
                Button("Connect") {
                    guard let candidate else { return }
                    let chosen = Enrolment(clientID: candidate.clientID, keyBytes: candidate.keyBytes, role: .owner, socketPath: socketPath)
                    Task { await model.connectAsOwner(chosen) }
                }
                .disabled(candidate == nil)
            }
            #endif
            if let notice = model.notice { Text(notice) }
        }
        .formStyle(.grouped)
        #if os(macOS)
        .onAppear { candidate = ownerCandidate() }
        #endif
    }

    #if os(macOS)
    /// The key is kept before it is shown: quitting between enrolment and Connect must not lose the only owner key.
    private func ownerCandidate() -> Enrolment? {
        if let kept = candidates.load() { return kept }
        let id = "owner-mac-" + String(UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(16))
        let fresh = Enrolment(clientID: id, keyBytes: Curve25519.Signing.PrivateKey().rawRepresentation, role: .owner)
        do { try candidates.save(fresh) } catch { return nil }
        return fresh
    }
    #endif
}
