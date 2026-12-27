import AtlasMacClient
import SwiftUI

/// Today: the single most useful item as a hero card, then one card per briefing area with its count and one dot per item.
/// Tapping any item opens its values in a sheet. With nothing for today, one next step.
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
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }

    @ViewBuilder private var content: some View {
        let sections = (model.briefing?.latest?.sections ?? []).filter { !$0.items.isEmpty }
        if sections.isEmpty {
            NextStepButton(title: "Ask Atlas what needs you today") {
                model.openNextStep(.home, draft: "What needs my attention today?")
            }
        } else {
            VStack(alignment: .leading, spacing: 22) {
                if let first = TodayFacts.featured(sections) {
                    Button { open = BriefingFacts.detail(first) } label: {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 8) {
                                if let at = first.at, (daysFromToday(at) ?? 99) <= 7 { DueMarker() }
                                Text("Most useful now").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                            Text(first.title).font(AtlasStyle.display(22)).foregroundStyle(AtlasStyle.text)
                            Text(BriefingFacts.detailText(first)).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                        }
                        .padding(22)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 16).fill(AtlasStyle.tone))
                        .contentShape(RoundedRectangle(cornerRadius: 16))
                    }
                    .buttonStyle(.plain)
                }
                ForEach(sections) { section in
                    Button { open = TodayFacts.sectionDetail(section) } label: {
                        HStack(alignment: .center, spacing: 20) {
                            Text("\(section.items.count)").font(AtlasStyle.display(30)).monospacedDigit()
                                .foregroundStyle(AtlasStyle.accent).frame(minWidth: 52, alignment: .leading)
                            VStack(alignment: .leading, spacing: 8) {
                                Text(display(section.area)).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                                HStack(spacing: 6) {
                                    ForEach(Array(section.items.prefix(24).enumerated()), id: \.offset) { _, item in
                                        Circle().fill(item.new ? AtlasStyle.accent : AtlasStyle.rule).frame(width: 9, height: 9)
                                    }
                                }
                            }
                            Spacer()
                        }
                        .padding(18)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
                        .contentShape(RoundedRectangle(cornerRadius: 14))
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }
}

/// The most useful item: the soonest dated item not in the past, else the first new item, else the first item.
enum TodayFacts {
    static func featured(_ sections: [Briefing.Section]) -> Briefing.Item? {
        let items = sections.flatMap { $0.items }
        let dated = items.compactMap { item -> (Int, Briefing.Item)? in
            guard let at = item.at, let days = daysFromToday(at), days >= 0 else { return nil }
            return (days, item)
        }
        if let soonest = dated.min(by: { $0.0 < $1.0 }) { return soonest.1 }
        return items.first { $0.new } ?? items.first
    }

    static func sectionDetail(_ section: Briefing.Section) -> DrillDetail {
        DrillDetail(id: section.area, title: display(section.area), rows: section.items.map {
            DrillRow(label: $0.title, value: BriefingFacts.detailText($0))
        })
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
