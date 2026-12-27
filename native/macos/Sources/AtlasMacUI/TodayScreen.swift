import AtlasMacClient
import SwiftUI

/// Today: the latest briefing the Core prepared, grouped by area. With nothing for today, one next step.
@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel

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
        if sections.isEmpty {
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
                            DataRow(label: item.title, value: BriefingFacts.detail(item))
                        }
                        HairlineRule()
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }
}

/// The trailing text of a briefing item: amount and date as the Core wrote them. Empty when the Core gave neither.
enum BriefingFacts {
    static func detail(_ item: Briefing.Item) -> String {
        let amount = item.amount.map { [$0, item.currency ?? ""].filter { !$0.isEmpty }.joined(separator: " ") }
        return [amount, item.at.map { shortDate($0) }].compactMap { $0 }.joined(separator: " · ")
    }
}
