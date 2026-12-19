import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct VisualPhotoSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var generation = UUID()
    @State private var work: Task<Void, Never>?
    @State private var topics: [IngredientPhoto.VisualTopic]?
    @State private var notice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Describe one photo", subtitle: "Choose a JPEG, PNG or HEIC file. Atlas looks for possible visual topics on this Mac only.")
            Text("These are machine guesses, not photo metadata or identified people. Atlas does not save the image or guesses, or add them to search.")
                .font(.caption)
            Button("Choose an image…") { clear(); choosing = true }.disabled(work != nil)
            if work != nil { ProgressView("Looking for visual topics…") }
            if let topics {
                if topics.isEmpty { Text("Atlas couldn’t suggest a visual topic for this image.") }
                ForEach(topics) { topic in Text("Possible topic: " + topic.id) }
            }
            if let notice { StateNotice(text: notice, style: .warning) }
            Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
        }
        .padding(Space.xl).frame(width: 520)
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.jpeg, .png, .heic]) { selection in
            if case .success(let url) = selection, scenePhase != .background { classify(url) }
        }
        .onChange(of: scenePhase) { _, phase in if phase == .background { clear() } }
        .onDisappear { clear() }
    }

    private func clear() {
        generation = UUID()
        work?.cancel()
        work = nil
        topics = nil
        notice = nil
    }

    private func classify(_ url: URL) {
        guard work == nil else { return }
        let ticket = generation
        work = Task { @MainActor in
            let worker = Task.detached(priority: .userInitiated) { try IngredientPhoto.visualTopics(url) }
            let result = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled, generation == ticket, scenePhase != .background else { return }
            work = nil
            switch result {
            case .success(let guesses): topics = guesses
            case .failure: notice = "Atlas couldn’t describe this image. Choose a readable JPEG, PNG or HEIC under 10 MB."
            }
        }
    }
}
