import AtlasMacClient
import SwiftUI

/// Money: a hero ring for the latest month's savings rate, an insight carousel, and tap-to-reveal values.
/// Every figure is a Core value or a ratio of Core values. Missing inputs hide their card. With no records, one next step.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Money")
                content
            }
        }
        .task { await model.refreshFinance() }
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }

    @ViewBuilder private var content: some View {
        let flow = model.finance?.cashFlow ?? []
        let unusual = model.finance?.unusual ?? []
        let bills = model.finance?.plannedBills ?? []
        if model.finance == nil {
            EmptyView()
        } else if model.finance?.state == "ready" && (!flow.isEmpty || !unusual.isEmpty || !bills.isEmpty) {
            VStack(alignment: .leading, spacing: 28) {
                if let latest = MoneyFacts.latest(flow) {
                    HeroRing(fraction: MoneyFacts.savingsFraction(latest), title: "Savings rate · \(latest.month)",
                             value: MoneyFacts.savingsText(latest) ?? "–")
                        .frame(maxWidth: .infinity)
                        .contentShape(Rectangle())
                        .onTapGesture { if let d = MoneyFacts.monthDetail(flow, month: latest.month) { open = d } }
                    InsightCarousel(cards: MoneyFacts.cards(flow: flow, bills: bills) { open = $0 })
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
                            Button { open = MoneyFacts.billDetail(bill) } label: {
                                HStack(spacing: 8) {
                                    if (daysFromToday(bill.dueDate) ?? 99) <= 14 { DueMarker() }
                                    DataRow(label: "\(bill.description) · \(bill.dueDate)", value: "\(bill.currency) \(bill.amount)")
                                }
                            }
                            .buttonStyle(.plain)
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

/// Insights and drill-ins built from the Core's monthly rows and planned bills. Missing inputs yield no value, never a guess.
enum MoneyFacts {
    /// The latest month in the first currency reported.
    static func latest(_ flow: [FinanceSummary.CashFlow]) -> FinanceSummary.CashFlow? {
        guard let currency = flow.first?.currency else { return nil }
        return flow.filter { $0.currency == currency }.max { $0.month < $1.month }
    }

    /// Income minus expense as a share of income. Nil unless both Core values are present and income is positive.
    static func savingsRatio(_ row: FinanceSummary.CashFlow) -> Double? {
        guard let income = coreNumber(row.income), income > 0, let expense = coreNumber(row.expense) else { return nil }
        return (income - expense) / income
    }

    static func savingsFraction(_ row: FinanceSummary.CashFlow) -> Double {
        min(1, max(0, savingsRatio(row) ?? 0))
    }

    static func savingsText(_ row: FinanceSummary.CashFlow) -> String? {
        savingsRatio(row).map { "\(Int(($0 * 100).rounded())) %" }
    }

    /// Change in expense against the month before, in percent. Nil when either month lacks an expense value.
    static func expenseChange(_ flow: [FinanceSummary.CashFlow]) -> (percent: Int, previous: String)? {
        guard let latest = latest(flow), let now = coreNumber(latest.expense) else { return nil }
        let earlier = flow.filter { $0.currency == latest.currency && $0.month < latest.month && coreNumber($0.expense) != nil }
        guard let prior = earlier.max(by: { $0.month < $1.month }), let before = coreNumber(prior.expense), before > 0 else { return nil }
        return (Int(((now - before) / before * 100).rounded()), prior.month)
    }

    /// Planned bills due within the next fourteen days, by the Core's due date.
    static func billsSoon(_ bills: [FinanceSummary.PlannedBill]) -> [FinanceSummary.PlannedBill] {
        bills.filter { bill in
            guard let days = daysFromToday(bill.dueDate) else { return false }
            return days >= 0 && days <= 14
        }
    }

    /// Insight cards: expense change, bills due soon, and the latest month's net. A card is left out when its Core input is missing.
    static func cards(flow: [FinanceSummary.CashFlow], bills: [FinanceSummary.PlannedBill],
                      open: @escaping (DrillDetail) -> Void) -> [InsightCarousel.Card] {
        var out: [InsightCarousel.Card] = []
        if let change = expenseChange(flow) {
            let up = change.percent > 0
            out.append(.init(id: "change", title: "Expense vs \(change.previous)",
                             value: "\(up ? "+" : "")\(change.percent) %",
                             note: up ? "Higher than the month before" : "Lower than the month before",
                             status: up ? AtlasStyle.muted : AtlasStyle.accent))
        }
        let soon = billsSoon(bills)
        if !soon.isEmpty {
            let detail = DrillDetail(id: "bills", title: "Bills due in 14 days", rows: soon.map {
                DrillRow(label: "\($0.description) · \($0.dueDate)", value: "\($0.currency) \($0.amount)")
            })
            out.append(.init(id: "bills", title: "Bills due in 14 days", value: "\(soon.count)",
                             note: soon.map { $0.description }.joined(separator: ", "), status: AtlasStyle.accent,
                             onTap: { open(detail) }))
        }
        if let latest = latest(flow), let net = latest.net {
            let detail = monthDetail(flow, month: latest.month)
            out.append(.init(id: "net", title: "Net · \(latest.month)", value: "\(net) \(latest.currency)",
                             note: "Income less expense for the month", status: AtlasStyle.accent,
                             onTap: detail.map { d in { open(d) } }))
        }
        return out
    }

    /// The month's Core values: income, expense and net, only where the Core gave them.
    static func monthDetail(_ flow: [FinanceSummary.CashFlow], month: String) -> DrillDetail? {
        guard let row = flow.first(where: { $0.month == month }) else { return nil }
        return DrillDetail(id: month, title: "\(month) · \(row.currency)", rows: DrillDetail.makeRows([
            (label: "Income", value: row.income),
            (label: "Expense", value: row.expense),
            (label: "Net", value: row.net),
            (label: "Savings rate", value: savingsText(row)),
        ]))
    }

    static func billDetail(_ bill: FinanceSummary.PlannedBill) -> DrillDetail {
        DrillDetail(id: bill.description, title: bill.description, rows: DrillDetail.makeRows([
            (label: "Due", value: bill.dueDate),
            (label: "Amount", value: "\(bill.currency) \(bill.amount)"),
            (label: "State", value: bill.paymentState.map { display($0) }),
        ]))
    }
}
