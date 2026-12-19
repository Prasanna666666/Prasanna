import AtlasKit
import SwiftUI

struct ApprovalHistoryPanel: View {
    let read: (String) async throws -> ApprovalHistoryPage
    @Environment(\.scenePhase) private var scenePhase
    @State private var open = false
    @State private var query = ""
    @State private var request: UUID?
    @State private var page: ApprovalHistoryPage?
    @State private var error: String?

    var body: some View {
        DisclosureGroup("Search approval history", isExpanded: $open) {
            Text("Search by action, reference or state. This history doesn’t include request details.").font(.caption)
            HStack {
                TextField("Action, reference or state", text: $query).onSubmit { search() }
                Button("Search") { search() }.disabled(!canSearch)
            }
            if request != nil { ProgressView("Searching approvals…") }
            if let error { StateNotice(text: error, style: .warning) }
            if let page {
                if page.items.isEmpty { Text("No matching approvals.") }
                ForEach(page.items) { row in
                    VStack(alignment: .leading) {
                        Text(verbatim: row.title).font(.headline)
                        Text(row.status)
                        Text("Requested " + row.requestedAt.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                        Text(row.id).font(.caption.monospaced()).textSelection(.enabled)
                    }
                }
                if page.truncated { Text("More approvals match. Narrow your search to see them.").font(.caption) }
            }
        }
        .onChange(of: open) { _, shown in if shown { search() } else { clear() } }
        .onChange(of: query) { _, _ in clear() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear(); query = "" } }
        .onDisappear { clear(); query = "" }
        .task(id: request) {
            guard let expected = request else { return }
            do {
                let found = try await read(query)
                guard !Task.isCancelled, request == expected, scenePhase == .active, open else { return }
                page = found
                request = nil
            } catch {
                guard !Task.isCancelled, request == expected, scenePhase == .active, open else { return }
                self.error = "Atlas couldn’t search approvals."
                request = nil
            }
        }
    }

    private var canSearch: Bool { open && scenePhase == .active && request == nil && query.unicodeScalars.count <= 120 && query.range(of: "^[A-Za-z0-9._ -]*$", options: .regularExpression) != nil }
    private func clear() { request = nil; page = nil; error = nil }
    private func search() { if canSearch { clear(); request = UUID() } }
}
