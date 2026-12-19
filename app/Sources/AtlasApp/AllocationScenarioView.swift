import AtlasKit
import SwiftUI

struct AllocationScenarioView: View {
    let snapshot: PortfolioPreview
    @State private var from = ""
    @State private var to = ""
    @State private var amount = ""

    var body: some View {
        let names = Array(Set(snapshot.exposures.map(\.instrument))).sorted()
        if snapshot.status == .pricedSnapshot, names.count >= 2 {
            DisclosureGroup("Compare a hypothetical allocation change") {
                VStack(alignment: .leading, spacing: Space.sm) {
                    Text("Move value between two existing holdings in the snapshot. Total value stays fixed. No price changes, fees, tax, or trades are included.")
                        .font(.caption)
                    holdingPicker("Reduce holding", names: names, choice: $from)
                    holdingPicker("Increase holding", names: names, choice: $to)
                    let unit = snapshot.totalsByCurrency.keys.first ?? ""
                    TextField("Amount in \(unit) minor units (e.g. 100 EUR cents)", text: $amount)
                    if let scenario = snapshot.allocationScenario(from: from, to: to, amount: amount) {
                        row(from, change: scenario.source, currency: scenario.currency)
                        row(to, change: scenario.destination, currency: scenario.currency)
                    } else if !amount.isEmpty {
                        Text("Choose two different holdings and enter whole minor units within the first holding’s value.")
                            .font(.caption)
                    }
                }
            }
        }
    }

    private func holdingPicker(_ title: String, names: [String], choice: Binding<String>) -> some View {
        Picker(title, selection: choice) {
            Text("Choose a holding").tag("")
            ForEach(names, id: \.self) { Text($0).tag($0) }
        }
    }

    private func row(_ name: String, change: PortfolioPreview.AllocationScenario.Change, currency: String) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(name)
            Text("\(pct(change.beforeBps)) to \(pct(change.afterBps)) · \(change.beforeMinor.formatted()) to \(change.afterMinor.formatted()) \(currency) minor units")
                .font(.caption)
        }.accessibilityElement(children: .combine)
    }

    private func pct(_ value: Int) -> String {
        (Double(value) / 10_000).formatted(.percent.precision(.fractionLength(2)))
    }
}
