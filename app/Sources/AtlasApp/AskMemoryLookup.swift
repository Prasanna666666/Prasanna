import AtlasKit
import Foundation
import SwiftUI

struct AskMemoryLookup: View {
    let request: MemoryRecallRequest?
    let epoch: UUID
    let saving: Bool
    let read: (String) async throws -> LoadState<[MemoryItem]>
    let correct: (MemoryItem, String) async -> Bool
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var correctionStatus: String?
    @State private var query = ""
    @State private var active: UUID?
    @State private var result: LoadState<[MemoryItem]> = .idle

    var body: some View {
        DisclosureGroup("Look up a saved memory", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Search by topic or by words from your saved facts, or ask “What do you remember about …?” in the composer. Only current values appear here.").font(TextStyle.caption)
                HStack {
                    TextField("Words from a saved fact", text: Binding(get: { query }, set: { query = $0; reset(); correctionStatus = nil })).onSubmit { search() }
                    Button("Look up") { search() }.disabled(!canSearch)
                    Button("Clear") { query = ""; reset(); correctionStatus = nil }.disabled(query.isEmpty)
                }
                if let correctionStatus { StateNotice(text: correctionStatus) }
                switch result {
                case .loaded(let rows): entries(rows)
                case .partial(let rows, let note):
                    entries(rows)
                    StateNotice(text: note)
                case .empty: StateNotice(text: "No current saved memories match those words.")
                case .loading: ProgressView("Looking up saved memories…")
                case .failed(let reason), .denied(let reason): StateNotice(text: reason, style: .warning)
                case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
                case .idle: EmptyView()
                }
            }
        }
        .onChange(of: request) { _, next in
            guard let next, scenePhase == .active else { return }
            reset()
            correctionStatus = nil
            expanded = true
            query = next.topic
            result = .loading
            active = next.id
        }
        .onChange(of: epoch) { reset() }
        .onChange(of: scenePhase) { if scenePhase != .active { reset(); query = ""; correctionStatus = nil } }
        .onChange(of: expanded) { if !expanded { query = ""; reset(); correctionStatus = nil } }
        .onDisappear { query = ""; reset(); correctionStatus = nil }
        .task(id: firstExpiry) {
            guard let expiry = firstExpiry else { return }
            while Date() < expiry {
                let seconds = min(3_600, max(0, expiry.timeIntervalSinceNow))
                do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
            }
            guard !Task.isCancelled, expiry == firstExpiry else { return }
            reset()
        }
        .task(id: active) {
            guard let request = active else { return }
            let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
            do {
                let found = try await read(term)
                guard !Task.isCancelled, request == active else { return }
                result = found
                if correctionStatus == "Correction saved. Checking the current value." { correctionStatus = "Correction saved." }
                active = nil
            } catch {
                guard !Task.isCancelled, request == active else { return }
                result = .failed(MemoryOutcome.errorMessage(error))
                if correctionStatus == "Correction saved. Checking the current value." { correctionStatus = "Correction saved. Current lookup unavailable." }
                active = nil
            }
        }
    }

    private var firstExpiry: Date? {
        switch result {
        case .loaded(let rows), .partial(let rows, _): return rows.compactMap(\.expiresAt).min()
        default: return nil
        }
    }

    private var canSearch: Bool {
        expanded && scenePhase == .active && !saving && active == nil && !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && query.unicodeScalars.count <= 200
    }
    private func search() { if canSearch { correctionStatus = nil; result = .loading; active = UUID() } }
    private func reset() { active = nil; result = .idle }

    @ViewBuilder private func entries(_ rows: [MemoryItem]) -> some View {
        ForEach(rows, id: \.memoryId) { row in
            RecallCorrectionRow(item: row, saving: saving) { text in
                let lookup = query
                reset() // hide the previous value before the signed write begins
                correctionStatus = nil
                let changed = await correct(row, text)
                guard expanded, scenePhase == .active, query == lookup else { return }
                if changed, let topic = row.topic {
                    // A correction may remove every word in the original query. Re-read by the owner's stable topic.
                    query = topic
                    correctionStatus = "Correction saved. Checking the current value."
                    result = .loading
                    active = UUID()
                } else {
                    correctionStatus = changed
                        ? "Correction saved. Look up the fact again to see the current value."
                        : "Correction not confirmed. Look up the current value before trying again."
                }
            }
        }
    }
}

private struct RecallCorrectionRow: View {
    let item: MemoryItem
    let saving: Bool
    let correct: (String) async -> Void
    @State private var replacement = ""

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            if let topic = item.topic { Text(topic).font(.headline) }
            Text(item.text)
            Text("\(item.sourceLine) \(item.confidenceLine)").font(TextStyle.caption)
            DisclosureGroup("Correct saved fact") {
                HStack {
                    TextField("Replacement fact", text: $replacement)
                    Button("Save correction") {
                        let approved = replacement
                        Task { await correct(approved) }
                    }
                    .disabled(replacement.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }.disabled(saving)
                Text("Atlas keeps the earlier value in Settings. Future saved-fact lookups use only the current value.")
                    .font(TextStyle.caption)
            }
        }
    }
}
