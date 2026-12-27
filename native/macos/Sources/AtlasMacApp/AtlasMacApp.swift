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

/// Mounts the main window on this Mac's owner Core connection. Enrols the key and starts the Core itself; no Terminal step.
@MainActor
struct OwnerLaunchView: View {
    @State private var connection: OwnerSocketConnection?
    @State private var message: String?
    @State private var working = false

    var body: some View {
        if let connection {
            AtlasMacRoot(connection: connection)
        } else {
            VStack(alignment: .leading, spacing: 14) {
                Text("Connect this Mac to Atlas").font(.title2.weight(.semibold))
                if working { ProgressView() }
                if let message {
                    Text(message).foregroundStyle(.secondary)
                    Button("Try again") { Task { await connect() } }
                        .keyboardShortcut(.defaultAction)
                }
            }
            .padding(28).frame(minWidth: 570, minHeight: 360, alignment: .topLeading)
            .task { await connect() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in
                CoreSupervisor.shared.stop()
            }
        }
    }

    /// Starts the Core, enrols this Mac's key once (first_owner.py must exit 0), and proves the Core accepts it with a signed owner read before anything is kept.
    private func connect() async {
        guard !working else { return }
        working = true; defer { working = false }
        message = nil
        if let saved = OwnerEnrolment.enrolled.load(), let link = OwnerEnrolment.connection(for: saved) {
            _ = await CoreSupervisor.shared.ensureRunning()
            connection = link  // already enrolled: the main window shows the Core's state, or that it is unavailable
            return
        }
        guard let pending = OwnerEnrolment.candidateKey(), let link = OwnerEnrolment.connection(for: pending),
              let signer = try? Curve25519.Signing.PrivateKey(rawRepresentation: pending.keyBytes) else {
            message = "This Mac's key could not be created in the Atlas folder. Nothing was connected."
            return
        }
        if OwnerEnrolment.enrolmentDoneFor != pending.clientID {
            let publicKey = signer.publicKey.rawRepresentation.base64EncodedString()
            // first_owner.py refuses when an owner already exists (an earlier setup). The signed consent check below decides
            // whether this key is accepted, so a refusal here is not fatal.
            if await CoreSupervisor.shared.enrol(clientID: pending.clientID, publicKey: publicKey) {
                OwnerEnrolment.markEnrolmentDone(clientID: pending.clientID)
            }
        }
        guard await CoreSupervisor.shared.ensureRunning() else {
            message = "The Atlas Core did not start. Make sure Atlas is in your home folder as atlas, then press Try again."
            return
        }
        do {
            _ = try await NativeCoreClient(connection: link).consent()
        } catch {
            message = "The Core did not accept this Mac yet. Press Try again in a moment."
            return
        }
        do { try OwnerEnrolment.enrolled.save(pending) } catch { message = "Could not keep this Mac's key in the Atlas folder."; return }
        OwnerEnrolment.candidate.erase()
        OwnerEnrolment.clearEnrolmentDone()
        connection = link
    }
}
