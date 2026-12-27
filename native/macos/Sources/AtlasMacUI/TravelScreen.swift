import AtlasMacClient
import SwiftUI

/// Travel: trips and travel updates from the Core's briefing, kept apart so plans and updates are not confused.
/// A tapped trip opens its dates in place. With nothing, one next step.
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
    }

    @ViewBuilder private var content: some View {
        let sections = availableBriefingSections(model, areas: ["travel", "travel_updates", "connected_travel_updates"])
            .filter { !$0.items.isEmpty }
        if let detail = open {
            DrillView(detail: detail) { open = nil }
        } else if sections.isEmpty {
            NextStepButton(title: "Connect a travel source in Settings") {
                model.openNextStep(.settings)
            }
        } else {
            VStack(alignment: .leading, spacing: 28) {
                ForEach(sections) { section in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(label(section.area)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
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
                NextStepButton(title: "Ask Atlas about my trips") {
                    model.openNextStep(.home, draft: "What do I need to know for my next trip?")
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }

    private func label(_ area: String) -> String {
        area == "travel" ? "Trips" : "Updates"
    }
}
