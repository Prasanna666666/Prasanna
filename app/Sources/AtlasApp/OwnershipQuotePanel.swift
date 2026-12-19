import AtlasKit
import SwiftUI

struct OwnershipQuotePanel: View {
    @Environment(\.scenePhase) private var scenePhase
    @State private var currency: TripQuoteCurrency = .eur
    @State private var first = OwnershipQuote()
    @State private var second = OwnershipQuote()
    @State private var expanded = false

    var body: some View {
        DisclosureGroup("Compare purchase or repair quotes", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Use the same currency and time horizon. Enter 0 for costs or resale credit that don’t apply; leave unknown amounts blank. These quotes are not verified or saved.")
                    .font(.caption)
                Picker("Currency for both quotes", selection: $currency) {
                    ForEach(TripQuoteCurrency.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                }.onChange(of: currency) { clearAmounts() }
                fields("First option", quote: $first)
                fields("Second option", quote: $second)
                totals
                if first.hasConcern || second.hasConcern {
                    StateNotice(text: "At least one option has a concern you marked. Check these before choosing based on price.", style: .warning)
                }
                Text("Compare condition, warranty, return terms and repairability separately. A lower price doesn’t establish better value.")
                    .font(.caption)
            }.textFieldStyle(.roundedBorder)
        }
        .onChange(of: expanded) { _, open in if !open { clearAmounts() } }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clearAmounts() } }
        .onDisappear { clearAmounts() }
    }

    private func fields(_ title: String, quote: Binding<OwnershipQuote>) -> some View {
        GroupBox(title) {
            TextField("Purchase or repair price", text: quote.price)
            TextField("Other costs, including delivery and fees", text: quote.extraCost)
            TextField("Expected resale or trade-in credit", text: quote.resaleCredit)
            DisclosureGroup("Review non-price tradeoffs") {
                review("Fit", selection: quote.fit)
                review("Quality and condition", selection: quote.condition)
                review("Warranty and returns", selection: quote.warranty)
                review("Repairability", selection: quote.repairability)
            }
        }
    }

    private func review(_ title: String, selection: Binding<OwnershipQuote.Review>) -> some View {
        Picker(title, selection: selection) {
            ForEach(OwnershipQuote.Review.allCases, id: \.self) { state in
                Text(state.rawValue).tag(state)
            }
        }
    }

    @ViewBuilder private var totals: some View {
        if let result = prices() {
            if let value = result.first { LabeledContent("First option net cost", value: currency.displayed(value)) }
            if let value = result.second { LabeledContent("Second option net cost", value: currency.displayed(value)) }
            switch OwnershipQuote.Comparison(first: result.first, second: result.second) {
            case .incomplete: Text("Fill all three amounts for both options to compare.").font(.caption)
            case .equal: Text("Net costs are equal.")
            case .firstLower(let gap): Text("First option costs \(currency.displayed(gap)) less.")
            case .secondLower(let gap): Text("Second option costs \(currency.displayed(gap)) less.")
            }
        } else {
            StateNotice(text: "Check the amounts. Use numbers without currency symbols or grouping separators.", style: .warning)
        }
    }

    private func prices() -> (first: Int?, second: Int?)? {
        do { return try (first.netCost(in: currency), second.netCost(in: currency)) }
        catch { return nil }
    }

    private func clearAmounts() { first = OwnershipQuote(); second = OwnershipQuote() }
}
