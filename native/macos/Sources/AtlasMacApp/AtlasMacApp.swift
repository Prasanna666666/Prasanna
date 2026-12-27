import AtlasMacClient
import AtlasMacUI
import AtlasRemoteKit
import CryptoKit
import SwiftUI

@main
struct AtlasMacApplication: App {
    var body: some Scene {
        WindowGroup {
            OwnerLaunchView()
        }.defaultSize(width: 1080, height: 760)
    }
}

/// Mounts the main window on this Mac's owner Core connection. Shows the enrolment values once when no owner is enrolled yet.
@MainActor
struct OwnerLaunchView: View {
    @State private var connection: OwnerSocketConnection?
    @State private var pending: Enrolment?
    @State private var message: String?
    @State private var checking = false

    var body: some View {
        if let connection {
            AtlasMacRoot(connection: connection)
        } else {
            VStack(alignment: .leading, spacing: 14) {
                Text("Connect this Mac to Atlas").font(.title2.weight(.semibold))
                if let pending, let key = try? Curve25519.Signing.PrivateKey(rawRepresentation: pending.keyBytes) {
                    Text("Once, in Terminal, from your Atlas folder, while the Core is not running:")
                    Text(".venv/bin/python3 apps/host/first_owner.py --data-dir \"$HOME/Library/Application Support/Atlas/Core\" --client-id \(pending.clientID) --public-key \(key.publicKey.rawRepresentation.base64EncodedString())")
                        .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                    Text("Then start the Core (apps/host/run_core.py with the same --data-dir) and press Connect.")
                } else {
                    Text("This Mac's key could not be created in the Keychain. Nothing was connected.")
                }
                Button("Connect") { Task { await connect() } }
                    .disabled(pending == nil || checking)
                    .keyboardShortcut(.defaultAction)
                if let message { Text(message).foregroundStyle(.secondary) }
            }
            .padding(28).frame(minWidth: 570, minHeight: 360, alignment: .topLeading)
            .task { startUp() }
        }
    }

    private func startUp() {
        if let saved = OwnerEnrolment.enrolled.load(), let link = OwnerEnrolment.connection(for: saved) {
            connection = link  // already enrolled: the main window shows the Core's state, or that it is unavailable
        } else {
            pending = OwnerEnrolment.candidateKey()
        }
    }

    /// Proves the Core accepts this key (a signed owner read) before anything is kept. Nothing is shown as connected otherwise.
    private func connect() async {
        guard let pending, let link = OwnerEnrolment.connection(for: pending) else { return }
        checking = true; defer { checking = false }
        do {
            _ = try await NativeCoreClient(connection: link).consent()
        } catch {
            message = "The Core did not accept this Mac yet. Check that the Core is running and that the command above has been run once, then press Connect."
            return
        }
        do { try OwnerEnrolment.enrolled.save(pending) } catch { message = "Could not keep this Mac's key in the Keychain."; return }
        OwnerEnrolment.candidate.erase()
        connection = link
    }
}
