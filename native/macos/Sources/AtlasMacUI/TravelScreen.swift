import AtlasMacClient
import SwiftUI

/// Travel: the Core's travel page, trips in order with days left and cost. This screen lays out what the Core returns.
@MainActor
struct TravelScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .travel, page: model.pages[.travel], notice: model.pageNotices[.travel], lastUpdated: model.pageUpdatedAt[.travel]) { model.openNextStep(.settings) }
        .task { await model.keepPage(.travel) }
    }
}
