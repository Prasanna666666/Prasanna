import AtlasMacClient
import SwiftUI

/// Travel: trips and travel updates from the Core's briefing, kept apart so plans and updates are not confused.
@MainActor
struct TravelScreen: View {
    @ObservedObject var model: WorkspaceModel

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
        if sections.isEmpty {
            QuietLine(text: "Connect a travel source in Settings.")
        } else {
            VStack(alignment: .leading, spacing: 28) {
                ForEach(sections) { section in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(label(section.area)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .padding(.bottom, 8)
                        ForEach(section.items) { item in
                            HairlineRule()
                            Text(item.title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                                .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10)
                        }
                        HairlineRule()
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }

    private func label(_ area: String) -> String {
        area == "travel" ? "Trips" : "Updates"
    }
}
