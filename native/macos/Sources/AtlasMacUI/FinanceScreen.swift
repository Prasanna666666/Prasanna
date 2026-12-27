import AtlasMacClient
import SwiftUI

/// Finance: unusual spending and planned bills from the Core's briefing. Scheduled bills are never shown as confirmed payments.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Finance",
                             context: "From your briefing. Planned bills are scheduled, not confirmed payments.")
                content
            }
        }
        .task { await model.refreshToday() }
    }

    @ViewBuilder private var content: some View {
        let sections = availableBriefingSections(model, areas: ["unusual_expenses", "planned_bills"])
            .filter { !$0.items.isEmpty }
        if sections.isEmpty {
            QuietLine(text: "Connect a finance source in Settings to see your spending and bills here.")
        } else {
            VStack(alignment: .leading, spacing: 28) {
                ForEach(sections) { section in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(label(section.area)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .padding(.bottom, 8)
                        ForEach(section.items) { item in
                            HairlineRule()
                            HStack(alignment: .firstTextBaseline, spacing: 16) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(item.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                    if let typical = item.typical {
                                        Text("Typical \(typical)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                                    }
                                }
                                Spacer()
                                if let amount = item.amount {
                                    Text(amountText(amount, currency: item.currency))
                                        .font(AtlasStyle.lead).monospacedDigit().foregroundStyle(AtlasStyle.text)
                                }
                            }
                            .padding(.vertical, 14)
                        }
                        HairlineRule()
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }

    private func label(_ area: String) -> String {
        area == "planned_bills" ? "Planned bills (scheduled)" : "Unusual spending"
    }

    private func amountText(_ amount: String, currency: String?) -> String {
        if let currency { return "\(currency) \(amount)" }
        return amount
    }
}
