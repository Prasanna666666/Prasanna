import AtlasKit
import Foundation
import SwiftUI

struct TripComparisonPanel: View {
    let read: (Data) async throws -> TripComparison
    @Environment(\.locale) private var locale
    @State private var document = ""
    @State private var form = TripQuoteForm()
    @State private var advanced = false
    @State private var input: Data?
    @State private var selection: UUID?
    @State private var result: TripComparison?
    @State private var refused = false

    var body: some View {
        DisclosureGroup("Compare quotes you already have") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Enter costs for the whole party. Leave unknown amounts blank, or enter 0 when a cost is included. Atlas doesn’t verify the quotes or book anything.")
                    .font(TextStyle.caption)
                Toggle("Use advanced JSON input", isOn: $advanced).onChange(of: advanced) { reset() }
                if advanced {
                    Text("Use minor units in the same currency for all quotes.").font(TextStyle.caption)
                    TextEditor(text: $document).frame(minHeight: 84).accessibilityLabel("Trip quote JSON")
                        .onChange(of: document) { reset() }
                } else {
                    formFields.onChange(of: form) { reset() }
                }
                HStack {
                    if advanced { Button("Use JSON example") { document = Self.example } }
                    Button("Compare") { compare() }.disabled(selection != nil || (advanced && document.isEmpty))
                    Button("Clear") { document = ""; form = TripQuoteForm(); reset() }
                }
                if let result { report(result) }
                if refused { StateNotice(text: advanced ? "Couldn’t compare the JSON. Check the example and use unique quote IDs." : "Check the amounts and cancellation date. A nonrefundable amount needs a complete quote and cannot exceed its total.", style: .warning) }
                if selection != nil { ProgressView("Comparing quotes…") }
            }
        }
        .task(id: selection) {
            guard let ticket = selection, let input else { return }
            do {
                let found = try await read(input)
                guard !Task.isCancelled, selection == ticket else { return }
                result = found
                selection = nil; self.input = nil
            } catch {
                guard !Task.isCancelled, selection == ticket else { return }
                refused = true
                selection = nil; self.input = nil
            }
        }
        .onChange(of: locale.identifier) { _, _ in reset() }
        .onDisappear { document = ""; form = TripQuoteForm(); reset() }
    }

    private func reset() { selection = nil; input = nil; result = nil; refused = false }

    private func compare() {
        reset()
        do {
            if advanced {
                guard document.utf8.count <= 16_384 else { refused = true; return }
                input = Data(document.utf8)
            } else {
                input = try form.request(locale: locale)
            }
            selection = UUID()
        } catch { refused = true }
    }

    private var formFields: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Picker("Currency for every quote", selection: $form.currency) {
                ForEach(TripQuoteCurrency.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }
            if form.currency == .jpy {
                Text("Enter whole yen. Don’t use grouping separators.").font(.caption)
            } else {
                Text("Use the local decimal separator, for example 12\(FinanceEntry.decimalSeparator(for: locale))50. Don’t group digits.").font(.caption)
            }
            TextField("Whole-trip budget (optional)", text: $form.budget)
            TextField("Compare cancellation on (YYYY-MM-DD, optional)", text: $form.cancelOn)
            if !form.cancelOn.isEmpty {
                Text("Use the same cancellation date for every quote. Enter the part of the quoted price you would lose that day. Don’t include extra fees outside the quote.")
                    .font(TextStyle.caption)
            }
            ForEach($form.options) { $quote in
                let quoteID = quote.id
                let index = form.options.firstIndex { $0.id == quoteID } ?? 0
                DisclosureGroup("Quote \(index + 1)") {
                    TextField("Transport", text: $quote.transport)
                    TextField("Accommodation", text: $quote.accommodation)
                    TextField("Other costs", text: $quote.other)
                    if !form.cancelOn.isEmpty { TextField("Nonrefundable part (blank if unknown)", text: $quote.nonrefundable) }
                    reviewPicker("Entry requirements", value: $quote.entry)
                    reviewPicker("Diet", value: $quote.dietary)
                    reviewPicker("Accessibility", value: $quote.accessibility)
                    Button("Remove quote", role: .destructive) {
                        form.options.removeAll { $0.id == quoteID }
                    }.disabled(form.options.count <= 2)
                }
            }
            Button("Add quote") { form.options.append(TripQuoteDraft()) }.disabled(form.options.count >= 8)
        }
    }

    private func reviewPicker(_ label: String, value: Binding<TripQuoteReview>) -> some View {
        Picker(label, selection: value) {
            ForEach(TripQuoteReview.allCases, id: \.self) { Text($0.title).tag($0) }
        }
    }

    @ViewBuilder private func report(_ value: TripComparison) -> some View {
        ForEach(value.options) { row in
            VStack(alignment: .leading, spacing: Space.xs) {
                let label = form.options.firstIndex { $0.quoteID == row.id }.map { "Quote \($0 + 1)" } ?? row.id
                Text(label).font(TextStyle.headline)
                if let total = row.totalMinor {
                    Text("Total: \(display(total, currency: value.currency))")
                    if let remaining = row.remainingBudgetMinor {
                        Text(remaining < 0 ? "\(display(-remaining, currency: value.currency)) over budget" : "\(display(remaining, currency: value.currency)) left")
                    }
                    if value.lowestCostIds.contains(row.id) { Text("Lowest supplied cost") }
                } else {
                    Text("Missing: \(row.missing.map(Self.costLabel).joined(separator: ", ")). No full total.")
                }
                if let day = value.cancelOn {
                    if let loss = row.nonrefundableMinor, let refund = row.refundMinor {
                        Text("Cancel on \(day): lose \(display(loss, currency: value.currency)), get back \(display(refund, currency: value.currency)).")
                        if value.lowestCancellationLossIds?.contains(row.id) == true { Text("Lowest supplied cancellation loss") }
                    } else { Text("Cancellation loss on \(day) is unknown.") }
                }
                Text("Your review: entry \(Self.review(row.entry)), diet \(Self.review(row.diet)), access \(Self.review(row.access)).")
                    .font(TextStyle.caption)
            }
        }
    }

    private func display(_ minor: Int, currency: String) -> String {
        TripQuoteCurrency(rawValue: currency)?.displayed(minor, locale: locale) ?? "\(minor) minor units (\(currency))"
    }

    private static func costLabel(_ key: String) -> String {
        ["route_minor": "transport", "stay_minor": "accommodation", "other_minor": "other costs"][key] ?? "a cost"
    }

    private static func review(_ state: String) -> String {
        ["reviewed": "reviewed", "concern": "concern"][state] ?? "not checked"
    }

    private static let example = """
    {"currency":"EUR","budget_minor":100000,"options":[
      {"id":"quote-a","route_minor":36000,"stay_minor":42000,"other_minor":8000,"entry":"not_checked","diet":"reviewed","access":"concern"},
      {"id":"quote-b","route_minor":30000,"stay_minor":50000,"other_minor":10000,"entry":"not_checked","diet":"not_checked","access":"reviewed"}
    ]}
    """
}
