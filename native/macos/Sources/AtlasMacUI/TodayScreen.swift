import AtlasMacClient
import SwiftUI

/// Today: the Core's today page. The Core picks the most useful item and groups the day; this screen lays out what it returns.
@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .today, page: model.pages[.today], notice: model.pageNotices[.today], lastUpdated: model.pageUpdatedAt[.today]) { model.openNextStep(.settings) }
        .task { await model.keepPage(.today) }
    }
}
