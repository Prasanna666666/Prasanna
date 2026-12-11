import AtlasKit
import SwiftUI

struct MemorySection: View {
    @ObservedObject var model: AppModel
    @State private var expanded = false
    @State private var query = ""
    @State private var draft = ""

    var body: some View {
        DisclosureGroup("Review saved memories", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                HStack {
                    TextField("Search saved memories", text: $query)
                        .onSubmit { search() }
                    Button("Search", action: search)
                }
                HStack {
                    TextField("Something to remember", text: $draft)
                    Button("Save memory") {
                        let text = draft
                        Task {
                            if await model.changeMemory(.remember(text), query: query), draft == text { draft = "" }
                        }
                    }
                    .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.savingMemory)
                }
                if let message = model.memoryMessage { Text(message).font(TextStyle.caption) }
                switch model.memories {
                case .loaded(let items):
                    rows(items)
                case .partial(let items, let note):
                    rows(items)
                    StateNotice(text: note)
                case .empty:
                    Text(query.isEmpty ? "Atlas has no saved memories." : "No saved memory matches that search.")
                default:
                    if let notice = model.memories.notice { StateNotice(text: notice) }
                }
                if !model.memoryAudit.isEmpty {
                    DisclosureGroup("Deletion history") {
                        ForEach(Array(model.memoryAudit.enumerated()), id: \.offset) { _, line in
                            Text(line).frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }
            .task { await model.loadMemories(query: query) }
        }
    }

    private func search() { Task { await model.loadMemories(query: query) } }

    private func rows(_ items: [MemoryItem]) -> some View {
        ForEach(items, id: \.memoryId) { item in
            MemoryRow(item: item, saving: model.savingMemory) { change in
                await model.changeMemory(change, query: query)
            }
        }
    }
}

private struct MemoryRow: View {
    let item: MemoryItem
    let saving: Bool
    let change: (MemoryChange) async -> Bool
    @State private var correction = ""
    @State private var expiry = Date.now.addingTimeInterval(86_400)
    @State private var confirmingDeletion = false

    var body: some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text(item.sourceLine)
                Text(item.confidenceLine)
                Text(item.expiryLine)
                if !item.historyLines.isEmpty {
                    DisclosureGroup("Earlier versions") {
                        ForEach(Array(item.historyLines.enumerated()), id: \.offset) { _, line in
                            Text(line).frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
                HStack {
                    TextField("Correct this memory", text: $correction)
                    Button("Save correction") {
                        let text = correction
                        Task {
                            if await change(.correct(item, text)), correction == text { correction = "" }
                        }
                    }
                    .disabled(correction.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                HStack {
                    DatePicker("Forget on", selection: $expiry, in: Date.now...)
                    Button("Set expiry") { Task { _ = await change(.expiry(item, expiry)) } }
                    Button("Remove expiry") { Task { _ = await change(.expiry(item, nil)) } }
                }
                Button("Delete memory", role: .destructive) { confirmingDeletion = true }
            }
            .disabled(saving)
        } label: {
            Text(item.text)
        }
        .confirmationDialog("Delete this memory and its earlier versions?", isPresented: $confirmingDeletion) {
            Button("Delete memory", role: .destructive) { Task { _ = await change(.delete(item)) } }
        }
    }
}
