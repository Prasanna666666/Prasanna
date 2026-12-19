import AtlasKit
import SwiftUI

struct OCRDraftSearchPanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var phase
    @State private var expanded = false
    @State private var query = ""
    @State private var results: [DocumentOCRDraft]?
    @State private var notice: String?
    @State private var selected: DocumentOCRDraft?
    @State private var reviewRequest = UUID()
    @State private var work: Task<Void, Never>?

    var body: some View {
        DisclosureGroup("Find text prepared from scanned pages", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("These automatic readings can contain errors. Only pages you mark checked can appear in Ask or normal Library search.").font(.caption)
                HStack {
                    TextField("Search scan drafts", text: $query).onSubmit { search() }
                    Button("Search scan drafts", action: search)
                        .disabled(work != nil || phase != .active || !DocumentOCRDraft.accepts(query))
                    Button("Clear", action: clear).disabled(query.isEmpty && results == nil && work == nil)
                }
                if work != nil { ProgressView("Checking current scan drafts…") }
                if let results {
                    if results.isEmpty { Text("No matching text in the prepared drafts. Some pages may not have been read.") }
                    ForEach(results) { hit in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(verbatim: hit.excerpt)
                            if hit.reviewed == true { Text("Marked checked").font(.caption) }
                            Button("Compare with page \(hit.page)") { selected = hit }
                                .disabled(phase != .active)
                        }
                    }
                    if results.count == 12 { Text("Showing up to 12 pages. Narrow the search for others.").font(.caption) }
                }
                if let notice { StateNotice(text: notice) }
            }
        }
        .onChange(of: query) { cancelResults() }
        .onChange(of: expanded) { _, shown in if !shown { clear() } }
        .onChange(of: phase) { _, state in if state != .active { clear() } }
        .onDisappear { clear() }
        .sheet(item: $selected, onDismiss: search) { hit in
            ScanPagePreview(explanation: "Review this automatic scan draft against the original.", reviewPages: [hit.page],
                            readIndexed: { _, language in try await model.readOCRDraftPage(hit, language: language) },
                            changeReview: { page, text, reviewed in
                                try await model.changeDocumentOCRReview(hit.scanTarget, page: page, text: text, reviewed: reviewed)
                            })
                .atlasForegroundPrivacy(always: true)
        }
    }

    private func cancelResults() {
        reviewRequest = UUID()
        work?.cancel()
        work = nil
        results = nil
        selected = nil
        notice = nil
    }

    private func clear() {
        cancelResults()
        query = ""
    }

    private func search() {
        guard work == nil, phase == .active, expanded, DocumentOCRDraft.accepts(query) else { return }
        cancelResults()
        let request = reviewRequest, selectedQuery = query
        work = Task { @MainActor in
            do {
                let found = try await model.searchDocumentOCRDrafts(selectedQuery)
                guard !Task.isCancelled, reviewRequest == request, phase == .active, selectedQuery == query else { return }
                work = nil
                results = found
            } catch {
                guard !Task.isCancelled, reviewRequest == request, phase == .active else { return }
                work = nil
                notice = "Atlas couldn’t search scan drafts under your current access."
            }
        }
    }
}
