import AtlasKit
import SwiftUI

struct FinanceArchivePanel: View {
    let kind: FinanceArchiveKind
    let read: (FinanceArchiveKind, String?) async throws -> FinanceArchivePage?
    @Environment(\.scenePhase) private var scenePhase
    @State private var page: FinanceArchivePage?
    @State private var pending: UUID?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            if scenePhase == .active {
                Button("Browse all archived records") { load(nil) }.disabled(pending != nil)
                if pending != nil { ProgressView("Checking the local archive…") }
                if failed { StateNotice(text: "Atlas couldn’t confirm this archive page. Try again.", style: .warning) }
                if let page {
                    switch page {
                    case .denied: StateNotice(text: "Finance access is off. No archive records are shown.", style: .warning)
                    case .changed: StateNotice(text: "The archived records changed. Browse again to start from the first page.", style: .warning)
                    case .conflict: StateNotice(text: "Two archived records disagree. Atlas hasn’t shown either amount.", style: .warning)
                    case .ready(let current): rows(current)
                    }
                }
            }
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear(perform: clear)
    }

    @ViewBuilder private func rows(_ page: FinanceArchivePage.Page) -> some View {
        if page.total == 0 {
            Text("No archived records were found for this category.")
        } else {
            Text("Showing \(page.offset + 1)–\(page.offset + page.rows.count) of \(page.total) archived records.")
                .font(.caption).accessibilityAddTraits(.isHeader)
            ForEach(page.rows) { row in
                VStack(alignment: .leading, spacing: Space.xs) {
                    LabeledContent(row.title, value: row.amount)
                    Text(verbatim: row.date).font(.caption)
                    ForEach(row.details, id: \.self) { Text(verbatim: $0).font(.caption) }
                }.accessibilityElement(children: .combine)
            }
            HStack {
                if let prior = page.previous { Button("Previous archive page") { load(prior) } }
                if let next = page.next { Button("Next archive page") { load(next) } }
            }
        }
    }

    private func clear() {
        page = nil
        pending = nil
        failed = false
    }

    private func load(_ cursor: String?) {
        guard scenePhase == .active, pending == nil else { return }
        let request = UUID()
        pending = request
        page = nil
        failed = false
        Task { @MainActor in
            let result = try? await read(kind, cursor)
            guard pending == request, scenePhase == .active else { return }
            pending = nil
            page = result
            failed = result == nil
        }
    }
}
