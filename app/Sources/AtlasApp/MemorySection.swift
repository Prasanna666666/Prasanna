import AtlasKit
import SwiftUI

struct MemorySection: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage(SavedContextPreference.automaticKey) private var showSavedContext = false
    @State private var reviewBySource = false
    @State private var expanded = false
    @State private var query = ""
    @State private var draft = ""
    @State private var topic = ""
    @State private var category: MemoryCategory?
    @State private var categoryFilter: MemoryCategory?

    var body: some View {
        DisclosureGroup("Review saved memories", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Toggle("Show relevant saved facts beside Ask answers", isOn: $showSavedContext)
                    .accessibilityHint("Shows current matching facts on this Mac, separately from the answer.")
                Text("Off by default. When on, matching saved facts can appear beside your latest answer while Atlas is active. Atlas does not send the facts to the model or another device.")
                    .font(.caption)
                Button("Review memories by source reference…") { reviewBySource = true }
                    .sheet(isPresented: $reviewBySource) {
                        MemoryPrivacyPanel(source: "", preview: model.previewMemoryPrivacy(sourceID:), erase: model.deletePrivacyMatches(_:)).atlasForegroundPrivacy(always: true)
                    }
                HStack {
                    TextField("Search saved memories", text: $query)
                        .onSubmit { search() }
                    Button("Search", action: search)
                }
                Picker("Show", selection: $categoryFilter) {
                    Text("All categories").tag(nil as MemoryCategory?)
                    ForEach(MemoryCategory.allCases) { choice in Text(choice.label).tag(Optional(choice)) }
                }.disabled(model.savingMemory)
                TextField("Topic (optional, e.g. locker code)", text: $topic)
                Picker("Save as", selection: $category) {
                    Text("Uncategorized").tag(nil as MemoryCategory?)
                    ForEach(MemoryCategory.allCases) { choice in Text(choice.label).tag(Optional(choice)) }
                }.disabled(model.savingMemory)
                HStack {
                    TextField("Something to remember", text: $draft)
                    Button("Save memory") {
                        let text = draft
                        let label = topic.trimmingCharacters(in: .whitespacesAndNewlines)
                        let change: MemoryChange
                        if let category { change = .rememberCategorized(text, topic: label.isEmpty ? nil : label, category: category) }
                        else { change = label.isEmpty ? .remember(text) : .rememberTopic(text, topic: label) }
                        Task {
                            if await model.changeMemory(change, query: query, category: categoryFilter), draft == text {
                                draft = ""
                                if topic.trimmingCharacters(in: .whitespacesAndNewlines) == label { topic = "" }
                            }
                        }
                    }
                    .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || topic.unicodeScalars.count > 120 || model.savingMemory)
                }
                if let message = model.memoryMessage { Text(message).font(TextStyle.caption) }
                switch visible ? model.memories : .idle {
                case .loaded(let items):
                    rows(items)
                case .partial(let items, let note):
                    rows(items)
                    StateNotice(text: note)
                case .empty:
                    Text(query.isEmpty ? "No saved memories are available. Memories tied to a changed or unavailable source are hidden." : "No available saved memory matches that search.")
                default:
                    if let notice = model.memories.notice { StateNotice(text: notice) }
                }
                if visible {
                    HStack {
                        if model.memoryShowingLaterPage {
                            Button("First page", action: search)
                                .accessibilityLabel("Go to the first saved memories page")
                        }
                        if model.canLoadNextMemoryPage(query: query, category: categoryFilter) {
                            Button("Next page") {
                                Task { await model.loadNextMemoryPage(query: query, category: categoryFilter) }
                            }
                            .accessibilityLabel("Go to the next saved memories page")
                        }
                    }
                    .disabled(model.savingMemory)
                }
                if visible, !model.memoryAudit.isEmpty {
                    DisclosureGroup("Deletion history") {
                        ForEach(Array(model.memoryAudit.enumerated()), id: \.offset) { _, line in
                            Text(line).frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }
        }
        .task(id: visible) {
            guard visible else { return }
            await model.loadMemories(query: query, category: categoryFilter)
        }
        .onChange(of: visible) { if !visible { model.hideMemories(); reviewBySource = false; draft = ""; topic = ""; query = "" } }
        .onChange(of: categoryFilter) {
            model.hideMemories()
            search()
        }
        .onDisappear { model.hideMemories() }
        .task(id: firstExpiry) {
            guard let expiry = firstExpiry else { return }
            while Date() < expiry {
                do { try await Task.sleep(for: .seconds(min(3_600, max(0, expiry.timeIntervalSinceNow)))) }
                catch { return }
            }
            guard !Task.isCancelled, visible, firstExpiry == expiry else { return }
            await model.loadMemories(query: query, category: categoryFilter)
        }
    }

    private var visible: Bool { expanded && scenePhase == .active }

    private var firstExpiry: Date? {
        switch model.memories {
        case .loaded(let items), .partial(let items, _): return items.compactMap(\.expiresAt).min()
        default: return nil
        }
    }

    private func search() { if visible { Task { await model.loadMemories(query: query, category: categoryFilter) } } }

    private func rows(_ items: [MemoryItem]) -> some View {
        ForEach(items, id: \.memoryId) { item in
            MemoryRow(item: item, saving: model.savingMemory,
                      preview: { await model.previewSavedMemorySource(item, version: $0) }) { change in
                await model.changeMemory(change, query: query, category: categoryFilter)
            }
        }
    }
}

private struct MemoryRow: View {
    let item: MemoryItem
    let saving: Bool
    let preview: (Int) async -> MemorySourceSnippet?
    let change: (MemoryChange) async -> Bool
    @State private var correction = ""
    @State private var expiry = Date.now.addingTimeInterval(86_400)
    @State private var confirmingDeletion = false

    var body: some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text(item.sourceLine)
                if let category = item.category { Text(category.label) }
                Text(item.confidenceLine)
                Text(item.expiryLine)
                if item.sourceVersions[item.version] != nil {
                    SavedMemoryEvidence(title: "Open original passage") { await preview(item.version) }
                        .id(item.version)
                }
                if !item.historyLines.isEmpty {
                    DisclosureGroup("Earlier versions") {
                        ForEach(Array(item.historyLines.enumerated()), id: \.offset) { _, line in
                            Text(line).frame(maxWidth: .infinity, alignment: .leading)
                        }
                        ForEach(item.sourceVersions.keys.filter { $0 != item.version }.sorted(), id: \.self) { version in
                            SavedMemoryEvidence(title: "Open passage for version \(version)") { await preview(version) }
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
            if let topic = item.topic { Text(topic).font(.headline) }
            Text(item.text)
        }
        .confirmationDialog("Delete this memory and its earlier versions?", isPresented: $confirmingDeletion) {
            Button("Delete memory", role: .destructive) { Task { _ = await change(.delete(item)) } }
        }
    }
}

private struct SavedMemoryEvidence: View {
    let title: String
    let load: () async -> MemorySourceSnippet?
    @Environment(\.scenePhase) private var scenePhase
    @State private var snippet: MemorySourceSnippet?
    @State private var pending: UUID?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            if scenePhase == .active {
                if let snippet {
                    Button("Hide passage", action: clear)
                    Text(verbatim: snippet.label).font(TextStyle.caption)
                    Text(verbatim: snippet.text).textSelection(.enabled)
                    if snippet.truncated { Text("Only the beginning of this passage is shown.").font(TextStyle.caption) }
                } else {
                    Button(pending == nil ? title : "Checking source…", action: open).disabled(pending != nil)
                    if failed { StateNotice(text: "Atlas couldn’t confirm that the original passage is still available.") }
                }
            }
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear(perform: clear)
        .task(id: snippet) {
            guard snippet != nil else { return }
            do { try await Task.sleep(for: .seconds(60)) } catch { return }
            clear()
        }
    }

    private func clear() {
        snippet = nil
        pending = nil
        failed = false
    }

    private func open() {
        let request = UUID()
        pending = request
        failed = false
        Task {
            let result = await load()
            guard pending == request, scenePhase == .active else { return }
            pending = nil
            snippet = result
            failed = result == nil
        }
    }
}
