import AtlasMacClient
import SwiftUI
import UniformTypeIdentifiers

/// SCR-07: the in-app update control. The owner chooses a release folder; the Core checks and installs it. Nothing needs a terminal.
struct UpdatesScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var choosing = false
    @State private var confirmingRollback = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Updates").font(.title2.weight(.semibold))
            if let update = model.update {
                Text("Installed version: \(update.installed ?? "not managed yet")")
                Text("A release is installed only if its signature is valid and a backup was made and checked first. Your folders and data are not moved.")
                    .foregroundStyle(.secondary)
                HStack {
                    Button("Choose update folder and install") { choosing = true }.buttonStyle(.borderedProminent)
                    Button("Go back to the previous version") { confirmingRollback = true }.disabled(!update.canRollBack)
                }.disabled(model.updateBusy)
            } else {
                ContentUnavailableView("Updates unavailable", systemImage: "arrow.down.circle",
                    description: Text("This Core does not manage an installed app."))
            }
            Spacer()
        }.padding(20).frame(maxWidth: .infinity, alignment: .leading).task { await model.refreshUpdate() }
            .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { result in
                if case .success(let folder) = result { Task { await model.installUpdate(from: folder) } }
            }
            .confirmationDialog("Go back to the previous version?", isPresented: $confirmingRollback) {
                Button("Go back") { Task { await model.rollBackUpdate() } }
            }
    }
}
