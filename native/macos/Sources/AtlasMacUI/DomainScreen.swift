import AtlasMacClient
import SwiftUI

/// A life area with the briefing items the Core returned for it. With no Core data it shows one line on how to begin.
@MainActor
struct DomainScreen: View {
    @ObservedObject var model: WorkspaceModel
    let title: String
    let areas: [String]
    let begin: String

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: title)
                let items = availableBriefingSections(model, areas: areas).flatMap(\.items)
                if items.isEmpty {
                    QuietLine(text: begin)
                } else {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(items) { item in
                            HairlineRule()
                            Text(item.title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                                .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10)
                        }
                        HairlineRule()
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                }
            }
        }
        .task { await model.refreshToday() }
    }
}
