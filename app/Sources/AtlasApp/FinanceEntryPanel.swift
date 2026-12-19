import AtlasKit
import SwiftUI

struct FinanceEntryPanel: View {
    let save: ([String: String]) async throws -> Void
    let remove: (String) async throws -> Void
    @Environment(\.locale) private var locale
    @Environment(\.timeZone) private var timeZone
    @State private var date = Date()
    @State private var kind = "expense"
    @State private var currency = "EUR"
    @State private var amount = ""
    @State private var extendedPrecision = false
    @State private var description = ""
    @State private var category = ""
    @State private var id = "manual-fin-" + UUID().uuidString
    @State private var lastSaved: String?
    @State private var busy = false
    @State private var notice: String?

    private var payload: [String: String]? {
        let title = description.trimmingCharacters(in: .whitespacesAndNewlines)
        let label = category.trimmingCharacters(in: .whitespacesAndNewlines)
        let code = currency.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard let money = FinanceEntry.amount(amount, extendedPrecision: extendedPrecision, locale: locale), (1...120).contains(title.unicodeScalars.count),
              (1...60).contains(label.unicodeScalars.count),
              code.range(of: #"^[A-Z]{3}$"#, options: .regularExpression) != nil else { return nil }
        return ["id": id, "date": FinanceEntry.day(date, timeZone: timeZone), "kind": kind, "currency": code, "amount": money, "description": title, "category": label]
    }

    var body: some View {
        DisclosureGroup("Record a transaction or plan a bill") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Transactions record what already happened. Planned bills are amounts you expect to pay, not transactions. Atlas doesn’t move money or contact your bank.").font(TextStyle.caption)
                Picker("Type", selection: $kind) {
                    Text("Expense").tag("expense")
                    Text("Income").tag("income")
                    Text("Planned bill").tag("planned_bill")
                }
                if kind == "planned_bill" {
                    DatePicker("Due date", selection: $date, displayedComponents: .date)
                } else {
                    DatePicker("Transaction date", selection: $date, in: ...Date(), displayedComponents: .date)
                }
                TextField("Description", text: $description)
                TextField("Category", text: $category)
                HStack { TextField("Amount", text: $amount); TextField("Currency (e.g. EUR or INR)", text: $currency) }
                Toggle("Record more than two decimal places", isOn: $extendedPrecision)
                let example = "1" + FinanceEntry.decimalSeparator(for: locale) + (extendedPrecision ? "234567" : "25")
                Text("Use your decimal separator and no thousands separators, for example \(example).").font(TextStyle.caption)
                if let entry = payload, let amount = entry["amount"], let code = entry["currency"] {
                    LabeledContent("Exact amount to save", value: code + " " + amount)
                        .font(TextStyle.caption)
                }
                HStack {
                    Button(kind == "planned_bill" ? "Save bill plan" : "Save transaction") { Task { await add() } }.disabled(payload == nil)
                    if let lastSaved { Button("Remove last saved entry") { Task { await undo(lastSaved) } } }
                }
                if let notice { Text(notice).font(TextStyle.caption) }
            }.disabled(busy)
        }
        .onChange(of: date) { renewID() }
        .onChange(of: kind) { if kind != "planned_bill" && date > Date() { date = Date() }; renewID() }
        .onChange(of: currency) { renewID() }
        .onChange(of: amount) { renewID() }
        .onChange(of: extendedPrecision) { renewID() }
        .onChange(of: locale.identifier) { renewID() }
        .onChange(of: timeZone.identifier) { renewID() }
        .onChange(of: description) { renewID() }
        .onChange(of: category) { renewID() }
    }

    private func renewID() { id = "manual-fin-" + UUID().uuidString }

    private func add() async {
        guard !busy, let entry = payload else { return }
        busy = true
        defer { busy = false }
        do {
            try await save(entry)
            lastSaved = entry["id"]
            amount = ""; description = ""
            renewID()
            notice = entry["kind"] == "planned_bill" ? "Bill plan recorded on this Mac." : "Transaction recorded on this Mac."
        } catch { notice = "Atlas couldn’t confirm the entry was saved. You can retry without changing it." }
    }

    private func undo(_ id: String) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do { try await remove(id); lastSaved = nil; notice = "Removed your last manual entry from Finance." }
        catch { notice = "Atlas couldn’t confirm the entry was removed. Check the totals before trying again." }
    }
}

struct PlannedBillsPanel: View {
    let rows: [FinanceView.BillLine]
    let remove: ((String) async throws -> Void)?
    var recordPayment: ((String, String, Bool) async throws -> Void)? = nil
    private enum BillChange {
        case remove(FinanceView.BillLine), payment(FinanceView.BillLine, Bool)

        var title: String {
            switch self {
            case .remove: return "Remove this bill plan?"
            case .payment(_, let paid): return paid ? "Mark this plan paid in Atlas?" : "Clear the paid label?"
            }
        }

        var button: String {
            switch self {
            case .remove: return "Remove plan"
            case .payment(_, let paid): return paid ? "Link this recorded expense" : "Clear the label"
            }
        }

        var detail: String {
            switch self {
            case .remove(let row): return "This removes " + row.label + " from Atlas. It is not a payment or a cancellation with the provider."
            case .payment: return "Only the plan’s label changes. This does not pay or cancel a bill or edit the expense."
            }
        }

        var role: ButtonRole? {
            if case .remove = self { return .destructive }
            return nil
        }
    }

    @State private var change: BillChange?
    @State private var confirming = false
    @State private var busy = false
    @State private var notice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Bills you planned").font(.headline)
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                VStack(alignment: .leading, spacing: Space.xs) {
                    HStack {
                        LabeledContent(row.label, value: row.amount)
                        if row.planID != nil && remove != nil {
                            Button("Remove plan") { choose(.remove(row)) }
                                .accessibilityLabel("Remove plan for \(row.label)")
                                .disabled(busy)
                        }
                    }
                    if let match = row.matchingExpenseID {
                        DisclosureGroup("Possible matching recorded expense") {
                            if let merchant = row.matchingExpenseMerchant { LabeledContent("Recorded payee", value: merchant) }
                            if let category = row.matchingExpenseCategory { LabeledContent("Recorded category", value: category) }
                            LabeledContent("Recorded amount", value: row.amount)
                            Text("Local record \(match)").textSelection(.enabled)
                            Text("Same payee, amount, currency and date. This doesn’t mark the bill as paid.")
                        }.font(.caption)
                    } else if row.ambiguousExpenseMatch {
                        Text("More than one plan or expense could match. Atlas hasn’t linked them.").font(.caption)
                    }
                    paymentControls(row)
                }
            }
            if let notice { StateNotice(text: notice) }
        }
        .confirmationDialog(change?.title ?? "Review change", isPresented: $confirming) {
            if let change {
                Button(change.button, role: change.role) { Task { await apply(change) } }
            }
        } message: {
            Text(change?.detail ?? "")
        }
    }

    @ViewBuilder private func paymentControls(_ row: FinanceView.BillLine) -> some View {
        if row.paymentState == .confirmed {
            Text("Marked paid in Atlas from a recorded expense. Not checked with your provider.").font(.caption)
        } else if row.paymentState == .needsReview {
            Text("The expense no longer matches. Atlas isn’t showing this bill as paid.").font(.caption)
        }
        if row.planID != nil, row.paymentReview != nil, recordPayment != nil, let state = row.paymentState {
            if state == .unconfirmed, row.matchingExpenseID != nil {
                Button("Mark paid in Atlas…") { choose(.payment(row, true)) }.disabled(busy)
            } else if state != .unconfirmed {
                Button("Clear paid label…") { choose(.payment(row, false)) }.disabled(busy)
            }
        }
    }

    private func choose(_ change: BillChange) {
        self.change = change
        confirming = true
    }

    private func apply(_ change: BillChange) async {
        guard !busy else { return }
        busy = true
        defer { busy = false; self.change = nil }
        notice = nil
        do {
            switch change {
            case .remove(let selected):
                guard rows.contains(selected), let id = selected.planID, let remove else { return }
                try await remove(id)
            case .payment(let selected, let paid):
                guard rows.contains(selected), let id = selected.planID, let review = selected.paymentReview, let recordPayment else { return }
                try await recordPayment(id, review, paid)
            }
        } catch { notice = "Atlas couldn’t confirm the change. Refresh Finance before trying again." }
    }
}
