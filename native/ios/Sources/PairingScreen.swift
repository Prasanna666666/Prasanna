import SwiftUI
import UIKit
import AtlasRemoteKit

/// NA-62: shown only while this iPhone has no pairing. Once paired, it is not shown again; the pairing is kept in the Keychain.
@MainActor
struct PairingScreen: View {
    @ObservedObject var state: MobileState
    @State var busy = false
    @State var notice: String?

    /// The name sent with the pairing is this device's name, set automatically; it is not typed.
    private var deviceName: String {
        let name = String(UIDevice.current.name.trimmingCharacters(in: .whitespacesAndNewlines).prefix(60))
        return name.isEmpty ? "iPhone" : name
    }

    var body: some View {
        // NA-50, NA-51, NA-77: the Mac's canvas, one title and the approved type; no boxed sections.
        NavigationStack {
            CanvasPage {
                VStack(alignment: .leading, spacing: 24) {
                    ScreenHeader(title: "Pair with your Mac")
                    Text("On your Mac, open Atlas and create a pairing code. Copy the whole code, then tap Paste pairing code here. It works once and expires after five minutes.")
                        .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Button {
                        pairFromClipboard()
                    } label: {
                        Text(busy ? "Pairing…" : "Paste pairing code").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(AtlasStyle.accent)
                    .disabled(busy)
                    Text("Name for this iPhone: \(deviceName)")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    Text("Atlas connects to your own Mac over your private network. The Mac checks this phone's key once; nothing is sent to a public host.")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    if let notice {
                        QuietLine(text: notice)
                    }
                }
            }
        }
    }

    private func pairFromClipboard() {
        let code = (UIPasteboard.general.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !code.isEmpty else {
            notice = "The clipboard has no pairing code. Copy the code from the Mac and try again."
            return
        }
        busy = true
        notice = nil
        Task {
            do {
                try await state.pair(invite: code, label: deviceName)
            } catch {
                notice = (error as? AtlasError)?.message
                    ?? "The pairing code did not verify, or the Mac could not be reached. Create a new code on the Mac and try again."
            }
            busy = false
        }
    }
}
