import AtlasMacClient
import SwiftUI

/// Today: the latest briefing the Core prepared, one row per item. A tapped item opens its dates and amounts in place.
/// With nothing for today, one next step.
@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Today")
                content
            }
        }
        .task { await model.refreshToday() }
    }

    @ViewBuilder private var content: some View {
        let sections = (model.briefing?.latest?.sections ?? []).filter { !$0.items.isEmpty }
        if let detail = open {
            DrillView(detail: detail) { open = nil }
        } else if sections.isEmpty {
            NextStepButton(title: "Ask Atlas what needs you today") {
                model.openNextStep(.home, draft: "What needs my attention today?")
            }
        } else {
            VStack(alignment: .leading, spacing: 28) {
                ForEach(sections) { section in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(display(section.area)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .padding(.bottom, 8)
                        ForEach(section.items) { item in
                            Button { open = BriefingFacts.detail(item) } label: {
                                DataRow(label: item.title, value: BriefingFacts.detailText(item))
                            }
                            .buttonStyle(.plain)
                        }
                        HairlineRule()
                    }
                }
                NextStepButton(title: "Ask Atlas what needs you today") {
                    model.openNextStep(.home, draft: "What needs my attention today?")
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }
}

/// Briefing item text and drill-ins, built from the Core's fields only. Missing fields add nothing.
enum BriefingFacts {
    /// The trailing text of a row: amount and date as the Core wrote them. Empty when the Core gave neither.
    static func detailText(_ item: Briefing.Item) -> String {
        let amount = item.amount.map { [$0, item.currency ?? ""].filter { !$0.isEmpty }.joined(separator: " ") }
        return [amount, item.at.map { shortDate($0) }].compactMap { $0 }.joined(separator: " · ")
    }

    /// The item's drill-in: its date, amount, typical amount, priority and whether it is new.
    static func detail(_ item: Briefing.Item) -> DrillDetail {
        let amount = item.amount.map { [$0, item.currency ?? ""].filter { !$0.isEmpty }.joined(separator: " ") }
        return DrillDetail(id: item.id, title: item.title, rows: DrillDetail.makeRows([
            (label: "Date", value: item.at.map { shortDate($0) }),
            (label: "Amount", value: amount),
            (label: "Typical", value: item.typical),
            (label: "Priority", value: item.priority.isEmpty ? nil : display(item.priority)),
            (label: "New", value: item.new ? "Yes" : nil),
        ]))
    }
}
