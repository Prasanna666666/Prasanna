import AtlasMacClient
import SwiftUI

/// Money: the owner's monthly net as bars, then unusual spending and planned bills, as the Core computed them.
/// With no finance records, one next step.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Money")
                content
            }
        }
        .task { await model.refreshFinance() }
    }

    @ViewBuilder private var content: some View {
        let flow = model.finance?.cashFlow ?? []
        let unusual = model.finance?.unusual ?? []
        let bills = model.finance?.plannedBills ?? []
        if model.finance == nil {
            EmptyView()
        } else if model.finance?.state == "ready" && (!flow.isEmpty || !unusual.isEmpty || !bills.isEmpty) {
            VStack(alignment: .leading, spacing: 28) {
                let bars = MoneyFacts.netBars(flow)
                if !bars.isEmpty {
                    group("Net by month") {
                        BarChart(bars: bars)
                        ForEach(Array(flow.enumerated()), id: \.offset) { _, row in
                            DataRow(label: row.month, value: "in \(row.income ?? "–") · out \(row.expense ?? "–")")
                        }
                    }
                }
                if !unusual.isEmpty {
                    group("Unusual spending") {
                        ForEach(Array(unusual.enumerated()), id: \.offset) { _, row in
                            DataRow(label: "\(display(row.category)) · \(row.day)", value: "\(row.currency) \(row.amount)")
                        }
                    }
                }
                if !bills.isEmpty {
                    group("Planned bills (scheduled, not confirmed)") {
                        ForEach(Array(bills.enumerated()), id: \.offset) { _, bill in
                            DataRow(label: "\(bill.description) · \(bill.dueDate)", value: "\(bill.currency) \(bill.amount)")
                        }
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        } else {
            NextStepButton(title: model.finance?.state == "denied"
                ? "Allow finance in Settings"
                : "Import your bank transactions to see spending") {
                model.openNextStep(.settings)
            }
        }
    }

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
            content()
            HairlineRule()
        }
    }
}

/// Bars for the Core's monthly net, in the first currency reported. Rows the Core left blank are skipped, never filled in.
enum MoneyFacts {
    static func netBars(_ flow: [FinanceSummary.CashFlow]) -> [BarChart.Bar] {
        guard let currency = flow.first?.currency else { return [] }
        return flow.compactMap { row in
            guard row.currency == currency, let net = row.net, let value = Double(net) else { return nil }
            return BarChart.Bar(label: row.month, value: value, text: "\(net) \(currency)")
        }
    }
}
