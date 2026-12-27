import AtlasMacClient
import SwiftUI

/// A life area with one focal list of briefing items the Core returned for it. With no Core data it shows one line on how to begin.
@MainActor
struct DomainScreen: View {
    @ObservedObject var model: WorkspaceModel
    let title: String
    let context: String
    let areas: [String]
    let begin: String

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: title, context: context)
                let items = availableBriefingSections(model, areas: areas).flatMap(\.items)
                if items.isEmpty {
                    QuietLine(text: begin)
                } else {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(items) { item in
                            HairlineRule()
                            Text(item.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 14)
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
