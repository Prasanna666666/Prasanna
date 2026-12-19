import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct StatementReconciliationPanel: View {
    let read: (URL) async throws -> StatementReconciliation
    @State private var choosing = false
    @State private var selected: URL?
    @State private var result: StatementReconciliation?
    @State private var message: String?

    var body: some View {
        DisclosureGroup("Compare statement and ledger records") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Choose one Atlas reconciliation JSON file (up to 64 KB). The preview checks the two lists on this Mac without saving or changing them.")
                    .font(TextStyle.caption)
                Button("Choose reconciliation file…") { choosing = true }.disabled(selected != nil)
                if selected != nil { ProgressView("Comparing the two lists…") }
                if let result { report(result) }
                if let message { StateNotice(text: message, style: .warning) }
            }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.json]) { selection in
            if case .success(let url) = selection {
                message = nil
                result = nil
                selected = url
            }
        }
        .task(id: selected) {
            guard let url = selected else { return }
            do {
                let snapshot = try await read(url)
                guard !Task.isCancelled, selected == url else { return }
                result = snapshot
            } catch {
                guard !Task.isCancelled, selected == url else { return }
                message = "Atlas couldn’t compare this file. Check the format and make sure each list has unique transaction IDs."
            }
            if selected == url { selected = nil }
        }
        .onDisappear { selected = nil; result = nil; message = nil }
    }

    @ViewBuilder private func report(_ value: StatementReconciliation) -> some View {
        LabeledContent("Exact matches", value: String(value.matched.count))
        LabeledContent("Only in statement", value: String(value.onlyStatement.count))
        LabeledContent("Only in ledger", value: String(value.onlyLedger.count))
        LabeledContent("Unresolved duplicate groups", value: String(value.ambiguous.count))
        if !value.onlyStatement.isEmpty { Text("Statement IDs: " + value.onlyStatement.joined(separator: ", ")).textSelection(.enabled) }
        if !value.onlyLedger.isEmpty { Text("Ledger IDs: " + value.onlyLedger.joined(separator: ", ")).textSelection(.enabled) }
        ForEach(Array(value.ambiguous.enumerated()), id: \.offset) { _, group in
            Text("Review statement " + group.statementIDs.joined(separator: ", ") + " against ledger " + group.ledgerIDs.joined(separator: ", "))
                .textSelection(.enabled)
        }
        Text("A match requires the same date, currency, amount and reference. Duplicate groups are never paired automatically.").font(TextStyle.caption)
    }
}
