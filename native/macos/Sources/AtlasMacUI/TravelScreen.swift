import AtlasMacClient
import SwiftUI

/// Travel: upcoming trips as a timeline, with days left from the Core's date and the cost against the Core's typical amount.
/// A tapped trip opens its values in a sheet. With nothing, one next step.
@MainActor
struct TravelScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Travel")
                content
            }
        }
        .task { await model.refreshToday() }
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }

    @ViewBuilder private var content: some View {
        let items = TravelFacts.timeline(availableBriefingSections(model, areas: ["travel", "travel_updates", "connected_travel_updates"]))
        if items.isEmpty {
            NextStepButton(title: "Connect a travel source in Settings") {
                model.openNextStep(.settings)
            }
        } else {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(items.enumerated()), id: \.offset) { index, item in
                    Button { open = BriefingFacts.detail(item) } label: {
                        HStack(alignment: .top, spacing: 18) {
                            VStack(spacing: 0) {
                                Circle().fill(TravelFacts.tint(item)).frame(width: 12, height: 12).padding(.top, 6)
                                if index < items.count - 1 {
                                    Rectangle().fill(AtlasStyle.rule).frame(width: 2).frame(maxHeight: .infinity)
                                }
                            }
                            .frame(width: 12)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(item.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                Text(TravelFacts.line(item)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                            Spacer()
                            if let days = TravelFacts.daysLeft(item) {
                                Text(days).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.accent)
                            }
                        }
                        .padding(.bottom, 22)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }
}

/// Timeline order and insight text from the Core's briefing items. Days come from the Core's date; cost is compared only when both amounts are Core numbers.
enum TravelFacts {
    /// Items with a date, soonest first; undated items follow in the Core's order.
    static func timeline(_ sections: [Briefing.Section]) -> [Briefing.Item] {
        let items = sections.flatMap { $0.items }
        return items.enumerated().sorted { a, b in
            let da = a.element.at.flatMap { daysFromToday($0) }
            let db = b.element.at.flatMap { daysFromToday($0) }
            switch (da, db) {
            case let (x?, y?): return x == y ? a.offset < b.offset : x < y
            case (_?, nil): return true
            case (nil, _?): return false
            default: return a.offset < b.offset
            }
        }.map { $0.element }
    }

    static func daysLeft(_ item: Briefing.Item) -> String? {
        guard let at = item.at, let days = daysFromToday(at), days >= 0 else { return nil }
        return days == 0 ? "today" : "\(days) d"
    }

    /// The Core's date and, when both amounts are Core numbers, cost against typical.
    static func line(_ item: Briefing.Item) -> String {
        var parts: [String] = []
        if let at = item.at { parts.append(shortDate(at)) }
        if let amount = item.amount {
            parts.append([amount, item.currency ?? ""].filter { !$0.isEmpty }.joined(separator: " "))
            if let spent = coreNumber(item.amount), let typical = coreNumber(item.typical), typical > 0 {
                let delta = Int(((spent - typical) / typical * 100).rounded())
                parts.append(delta == 0 ? "on typical" : "\(delta > 0 ? "+" : "")\(delta) % vs typical")
            }
        }
        return parts.joined(separator: " · ")
    }

    static func tint(_ item: Briefing.Item) -> Color {
        guard let at = item.at, let days = daysFromToday(at) else { return AtlasStyle.muted }
        return days >= 0 && days <= 30 ? AtlasStyle.accent : AtlasStyle.muted
    }
}
