import AtlasMacClient
import SwiftUI

/// Money: the Core's monthly figures as bars. A segmented control switches Net, Income or Expense; a tapped bar opens its month in place.
/// With no finance records, one next step.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var measure = MoneyMeasure.net
    @State private var open: DrillDetail?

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
        } else if let detail = open {
            DrillView(detail: detail) { open = nil }
        } else if model.finance?.state == "ready" && (!flow.isEmpty || !unusual.isEmpty || !bills.isEmpty) {
            VStack(alignment: .leading, spacing: 28) {
                let bars = MoneyFacts.bars(flow, measure: measure)
                if !bars.isEmpty {
                    VStack(alignment: .leading, spacing: 14) {
                        Picker("Measure", selection: $measure) {
                            ForEach(MoneyMeasure.allCases) { Text($0.label).tag($0) }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        BarChart(bars: bars) { bar in
                            if let detail = MoneyFacts.monthDetail(flow, month: bar.label) { open = detail }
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
                NextStepButton(title: "Ask Atlas about my spending") {
                    model.openNextStep(.home, draft: "How did my spending change this year?")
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

/// The three monthly figures the Core returns, chosen with the segmented control.
enum MoneyMeasure: String, CaseIterable, Identifiable {
    case net, income, expense
    var id: String { rawValue }
    var label: String {
        switch self {
        case .net: return "Net"
        case .income: return "Income"
        case .expense: return "Expense"
        }
    }
}

/// Bars and drill-ins built from the Core's monthly rows. Rows the Core left blank are skipped, never filled in.
enum MoneyFacts {
    /// Bars for one measure, in the first currency reported.
    static func bars(_ flow: [FinanceSummary.CashFlow], measure: MoneyMeasure) -> [BarChart.Bar] {
        guard let currency = flow.first?.currency else { return [] }
        return flow.compactMap { row in
            let text: String?
            switch measure {
            case .net: text = row.net
            case .income: text = row.income
            case .expense: text = row.expense
            }
            guard row.currency == currency, let raw = text, let value = Double(raw) else { return nil }
            return BarChart.Bar(label: row.month, value: value, text: "\(raw) \(currency)")
        }
    }

    /// The month's Core values: income, expense and net, only where the Core gave them.
    static func monthDetail(_ flow: [FinanceSummary.CashFlow], month: String) -> DrillDetail? {
        guard let row = flow.first(where: { $0.month == month }) else { return nil }
        return DrillDetail(id: month, title: "\(month) · \(row.currency)", rows: DrillDetail.makeRows([
            (label: "Income", value: row.income),
            (label: "Expense", value: row.expense),
            (label: "Net", value: row.net),
        ]))
    }
}
