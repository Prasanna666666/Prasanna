import AtlasMacClient
import SwiftUI

/// Today: the latest briefing the Core prepared, grouped by area. Shows one line when the Core has nothing for today.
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
            QuietLine(text: "Nothing needs you today.")
        } else {
            VStack(alignment: .leading, spacing: 28) {
                ForEach(sections) { section in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(display(section.area)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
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
}
