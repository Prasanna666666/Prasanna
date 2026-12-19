import AtlasKit
import SwiftUI

struct FinanceEvidencePanel: View {
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var month: String
    @State private var currency: String
    @State private var evidence: FinanceMonthEvidence?
    @State private var unavailable = false
    @State private var pending: UUID?
    let read: (String, String, String?) async throws -> FinanceMonthEvidence?

    init(month: String, currency: String, read: @escaping (String, String, String?) async throws -> FinanceMonthEvidence?) {
        _month = State(initialValue: month)
        _currency = State(initialValue: currency)
        self.read = read
    }

    var body: some View {
        DisclosureGroup("See the records behind a month’s totals", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Choose one month and currency. This shows recorded transactions, not a current bank balance. Bill plans and confirmed duplicates aren’t counted.")
                    .font(.caption)
                HStack {
                    TextField("Month (YYYY-MM)", text: $month)
                        .onChange(of: month) { clear() }
                    TextField("Currency (e.g. EUR)", text: $currency)
                        .onChange(of: currency) { clear() }
                    Button("Show records") { load() }.disabled(!FinanceMonthEvidence.matches(month: month, currency: currency) || pending != nil)
                }.disabled(pending != nil)
                if pending != nil { ProgressView("Checking local Finance records…") }
                if unavailable { StateNotice(text: "Atlas couldn’t confirm the records. Try again.") }
                if let evidence {
                    switch evidence {
                    case .denied: StateNotice(text: "Finance access is off. No records are shown.", style: .warning)
                    case .changed: StateNotice(text: "Records changed since the previous page. Choose Show records to start again.", style: .warning)
                    case .conflict: StateNotice(text: "The records disagree. Atlas didn’t display potentially incorrect totals.", style: .warning)
                    case .loaded(let page): rows(page)
                    }
                }
            }.padding(.top, Space.sm)
        }
        .onChange(of: expanded) { _, open in if !open { clear() } }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear { clear() }
    }

    private func rows(_ page: FinanceMonthEvidence.Page) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            if page.total == 0 { Text("No recorded transactions for this month and currency.") }
            else {
                LabeledContent("Recorded income", value: page.income)
                LabeledContent("Recorded spending", value: page.expense)
                LabeledContent("Net recorded cash flow", value: page.net)
                Text("Showing \(page.offset + 1)–\(page.offset + page.rows.count) of \(page.total) source records.").font(.caption)
                ForEach(page.rows, id: \.id) { row in
                    DisclosureGroup {
                        LabeledContent("Category", value: row.category)
                        Text("Record reference: \(row.id)").textSelection(.enabled)
                        if row.trimmed { Text("A long source label is shortened here.").font(.caption) }
                    } label: {
                        LabeledContent(row.date + " · " + (row.payee.isEmpty ? row.category : row.payee),
                                       value: (row.income ? "In " : "Out ") + row.amount)
                    }
                }
                HStack {
                    if let previous = page.previous { Button("Previous") { load(previous) } }
                    if let next = page.next { Button("Next") { load(next) } }
                }.disabled(pending != nil)
            }
        }
    }

    private func clear() {
        pending = nil
        evidence = nil
        unavailable = false
    }

    private func load(_ cursor: String? = nil) {
        guard pending == nil, expanded, FinanceMonthEvidence.matches(month: month, currency: currency) else { return }
        let ticket = UUID(), requestedMonth = month, requestedCurrency = currency
        pending = ticket
        evidence = nil
        unavailable = false
        Task { @MainActor in
            let result = try? await read(requestedMonth, requestedCurrency, cursor)
            guard pending == ticket, expanded, scenePhase == .active else { return }
            pending = nil
            evidence = result
            unavailable = result == nil
        }
    }
}
