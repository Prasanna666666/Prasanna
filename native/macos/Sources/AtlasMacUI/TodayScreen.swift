import AtlasMacClient
import SwiftUI

/// Today: the latest briefing the Core prepared, grouped by area. Shows one line when the Core has nothing for today.
@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Today", context: contextLine)
                content
            }
        }
        .task { await model.refreshToday() }
    }

    private var contextLine: String {
        if let snapshot = model.briefing?.latest { return "Prepared \(snapshot.generatedAt)" }
        return "Your briefing from the Core."
    }

    @ViewBuilder private var content: some View {
        let sections = (model.briefing?.latest?.sections ?? []).filter { !$0.items.isEmpty }
        if sections.isEmpty {
            QuietLine(text: "Nothing needs you today. Atlas prepares this briefing from sources you connect in Settings.")
        } else {
            VStack(alignment: .leading, spacing: 28) {
                ForEach(sections) { section in
                    VStack(alignment: .leading, spacing: 0) {
                        Text(display(section.area)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .padding(.bottom, 8)
                        ForEach(section.items) { item in
                            HairlineRule()
                            Text(item.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 14)
                        }
                        HairlineRule()
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }
}
