import AtlasKit
import SwiftUI

struct MemoryPrivacyPanel: View {
    private let preview: (String) async throws -> MemoryPrivacyPreview
    private let erase: (MemoryPrivacyPreview) async throws -> String
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var reference: String
    @State private var result: MemoryPrivacyPreview?
    @State private var message: String?
    @State private var busy = false
    @State private var confirming = false
    @State private var didDelete = false
    @State private var mayHaveMoreMatches = false
    @State private var generation = UUID()

    init(source: String, preview: @escaping (String) async throws -> MemoryPrivacyPreview,
         erase: @escaping (MemoryPrivacyPreview) async throws -> String) {
        _reference = State(initialValue: source)
        self.preview = preview
        self.erase = erase
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Memories linked to a source", subtitle: "The preview finds links in current and earlier versions without showing their private text.")
            TextField("Source reference", text: $reference)
                .textFieldStyle(.roundedBorder)
                .onChange(of: reference) { result = nil; message = nil; didDelete = false; mayHaveMoreMatches = false }
                .disabled(busy || confirming)
            Button(mayHaveMoreMatches ? "Review remaining linked memories" : "Find linked memories") { load() }
                .disabled(!valid || busy)
                .accessibilityHint("Checks links without deleting or showing memory text.")
            if let result {
                Text(result.truncated
                    ? "This preview covers \(result.memoryIDs.count) linked memories. Other matches are not included."
                    : "\(result.memoryIDs.count) linked memories.")
                if result.snapshot == nil { StateNotice(text: "Update Atlas Core to confirm linked-memory deletion safely.") }
                Button("Delete these memories and earlier versions", role: .destructive) { confirming = true }
                    .disabled(result.memoryIDs.isEmpty || result.snapshot == nil || busy || didDelete)
            }
            if let message { StateNotice(text: message) }
            if busy { ProgressView() }
            Button("Done") { dismiss() }.disabled(busy)
        }
        .padding(Space.xl)
        .frame(minWidth: 450, maxWidth: 560)
        .confirmationDialog("Permanently delete the memories in this preview?", isPresented: $confirming) {
            Button("Delete memories", role: .destructive) { remove() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Deletes only the memories in this preview and their earlier versions. The original source isn’t changed.")
        }
        .task { if valid && result == nil { load() } }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear(perform: clear)
    }

    private func clear() {
        generation = UUID()
        reference = ""
        result = nil
        message = nil
        confirming = false
        didDelete = false
        mayHaveMoreMatches = false
    }

    private var valid: Bool { reference.range(of: "^[A-Za-z0-9._-]{1,120}$", options: .regularExpression) != nil }

    private func load() {
        guard scenePhase == .active, valid, !busy else { return }
        busy = true
        result = nil
        didDelete = false
        mayHaveMoreMatches = false
        message = nil
        let key = reference
        let ticket = generation
        Task {
            defer { busy = false }
            do {
                let latest = try await preview(key)
                guard generation == ticket, scenePhase == .active, reference == key else { return }
                result = latest
            } catch {
                guard generation == ticket, scenePhase == .active else { return }
                message = "Atlas couldn’t check linked memories. Nothing was deleted."
            }
        }
    }

    private func remove() {
        guard scenePhase == .active, let result, result.snapshot != nil, !busy, !result.memoryIDs.isEmpty else { return }
        busy = true
        self.result = nil
        message = nil
        let ticket = generation
        let key = reference
        Task {
            defer { busy = false }
            let current: MemoryPrivacyPreview
            do { current = try await preview(key) }
            catch {
                guard generation == ticket, scenePhase == .active else { return }
                message = "Atlas couldn’t recheck the preview. Nothing was deleted."
                return
            }
            guard generation == ticket, scenePhase == .active, reference == key else { return }
            guard current.matches(result) else {
                self.result = current
                message = "The linked memories changed. Review the new preview before deleting."
                return
            }
            do {
                let outcome = try await erase(current)
                guard generation == ticket, scenePhase == .active else { return }
                mayHaveMoreMatches = current.truncated
                message = current.truncated
                    ? outcome + " Other matches may remain. Review the remaining links before deleting any more."
                    : outcome
                didDelete = true
            } catch {
                guard generation == ticket, scenePhase == .active else { return }
                message = "Atlas couldn’t confirm local cleanup. Check the memory deletion history before retrying."
            }
        }
    }
}
