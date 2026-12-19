import AtlasKit
import SwiftUI

struct OfflineSamplePanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var phase
    @State private var request: UUID?
    @State private var answer: OfflineSampleEvidence?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Button("Try an offline sample") { run() }
                .disabled(request != nil || phase != .active || !model.hasLocalModel || !model.privateSnapshotsAvailable || model.busy)
            Text("Uses an included example. Atlas doesn’t open your files or inbox.").font(.caption)
            if !model.hasLocalModel {
                Text("Set up the included local model first.").font(.caption)
            }
            if request != nil { ProgressView("Checking the sample on this Mac…") }
            if let answer, phase == .active, model.privateSnapshotsAvailable {
                Text(verbatim: answer.question).font(.headline)
                Text("Included sample").font(.caption)
                Text(verbatim: answer.sample)
                if let quote = answer.verifiedQuote {
                    Text("Checked answer").font(.caption)
                    Text(verbatim: quote).textSelection(.enabled)
                } else {
                    StateNotice(text: "The model didn’t verify the sample answer.")
                }
            }
            if failed { StateNotice(text: "Atlas couldn’t run the local model. Check model setup and try again.") }
        }
        .onChange(of: phase) { _, value in if value != .active { clear() } }
        .onChange(of: model.privateSnapshotEpoch) { _, _ in clear() }
        .onChange(of: model.privateSnapshotsAvailable) { _, available in if !available { clear() } }
        .onDisappear { clear() }
    }

    private func run() {
        guard request == nil, phase == .active, model.hasLocalModel, model.privateSnapshotsAvailable, !model.busy else { return }
        let id = UUID()
        request = id
        answer = nil; failed = false
        Task { @MainActor in
            let result = await model.privateSnapshotOperation { try $0.askOfflineSample() }
            guard request == id, !Task.isCancelled, phase == .active, model.privateSnapshotsAvailable else { return }
            request = nil
            answer = result
            failed = result == nil
        }
    }

    private func clear() {
        request = nil; answer = nil; failed = false
    }
}
