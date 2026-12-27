import AtlasMacClient
import SwiftUI

/// Finance: the owner's cash flow, unusual spending and planned bills, as the Core computed them.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Finance")
                content
            }
        }
        .task { await model.refreshFinance() }
    }

    @ViewBuilder private var content: some View {
        switch model.finance?.state {
        case .some("ready"):
            VStack(alignment: .leading, spacing: 28) {
                if let flow = model.finance?.cashFlow, !flow.isEmpty {
                    group("Cash flow") {
                        ForEach(Array(flow.enumerated()), id: \.offset) { _, row in
                            line(row.month, "\(row.currency) net \(row.net ?? "-")")
                        }
                    }
                }
                if let unusual = model.finance?.unusual, !unusual.isEmpty {
                    group("Unusual spending") {
                        ForEach(Array(unusual.enumerated()), id: \.offset) { _, row in
                            line("\(row.category) · \(row.day)", "\(row.currency) \(row.amount)")
                        }
                    }
                }
                if let bills = model.finance?.plannedBills, !bills.isEmpty {
                    group("Planned bills (scheduled, not confirmed)") {
                        ForEach(Array(bills.enumerated()), id: \.offset) { _, bill in
                            line("\(bill.description) · \(bill.dueDate)", "\(bill.currency) \(bill.amount)")
                        }
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        case .some("denied"):
            QuietLine(text: "Finance is not allowed. Connect a finance source in Settings.")
        case .none:
            EmptyView()
        default:
            QuietLine(text: "No finance records yet.")
        }
    }

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
            content()
            HairlineRule()
        }
    }

    private func line(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(value).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.text)
            }
            .padding(.vertical, 10)
        }
    }
}
