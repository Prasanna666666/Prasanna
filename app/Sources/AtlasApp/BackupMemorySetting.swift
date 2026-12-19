import AtlasKit
import SwiftUI

struct BackupMemorySetting: View {
    let view: BackupView
    let saving: Bool
    let change: @MainActor (Bool, String?) async -> Void
    @Environment(\.scenePhase) private var phase
    @State private var confirming = false
    @State private var reviewed: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Toggle("Include saved memory in new backups", isOn: Binding(get: { view.includeMemory }, set: choose))
                .disabled(saving || phase != .active || (!view.includeMemory && !view.destinationReady))
            Text("Saved memory is encrypted with your recovery phrase. Turning this off doesn’t erase earlier backups. Changing the backup folder turns it off.")
                .font(.caption)
        }
        .confirmationDialog("Include saved memory in encrypted backups?", isPresented: $confirming) {
            Button("Include saved memory") {
                guard phase == .active, view.destinationReady, view.canIncludeMemory, !saving, let reviewed else { return }
                Task { await change(true, reviewed) }
            }
        } message: {
            Text("This includes your saved facts and their retained history in future backups in the current folder. Restoring never turns source permissions back on.")
        }
        .onChange(of: phase) { _, value in if value != .active { confirming = false; reviewed = nil } }
    }

    private func choose(_ enabled: Bool) {
        guard phase == .active, !saving else { return }
        if enabled {
            reviewed = view.memoryDestinationStamp
            confirming = view.destinationReady && view.canIncludeMemory && reviewed != nil
        } else {
            Task { await change(false, nil) }
        }
    }
}
