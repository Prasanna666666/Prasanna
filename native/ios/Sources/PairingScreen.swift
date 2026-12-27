import SwiftUI
import AtlasRemoteKit

/// NA-62: shown only while this iPhone has no pairing. Once paired, it is not shown again; the pairing is kept in the Keychain.
@MainActor
struct PairingScreen: View {
    @ObservedObject var state: MobileState
    @State var invite = ""
    @State var label = "iPhone"
    @State var busy = false
    @State var notice: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("On your Mac, open Atlas and create a pairing code. Paste the whole code here. It works once and expires after five minutes.")
                        .font(.callout)
                    TextField("atlas://pair?code=…", text: $invite, axis: .vertical)
                        .lineLimit(1...4)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .accessibilityLabel("Pairing code from the Mac")
                    TextField("Name for this iPhone", text: $label)
                        .accessibilityLabel("Name for this iPhone")
                } footer: {
                    Text("Atlas connects to your own Mac over your private network. The Mac checks this phone's key once; nothing is sent to a public host.")
                }
                Section {
                    Button {
                        pair()
                    } label: {
                        Text(busy ? "Pairing…" : "Pair with this Mac").frame(maxWidth: .infinity)
                    }
                    .disabled(busy || invite.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                if let notice {
                    Section { Text(notice).font(.callout).foregroundStyle(.secondary) }
                }
            }
            .navigationTitle("Pair with your Mac")
        }
    }

    private func pair() {
        let code = invite.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = String(label.trimmingCharacters(in: .whitespacesAndNewlines).prefix(60))
        busy = true
        notice = nil
        Task {
            do {
                try await state.pair(invite: code, label: name.isEmpty ? "iPhone" : name)
                invite = ""
            } catch {
                notice = (error as? AtlasError)?.message
                    ?? "The pairing code did not verify, or the Mac could not be reached. Create a new code on the Mac and try again."
            }
            busy = false
        }
    }
}
