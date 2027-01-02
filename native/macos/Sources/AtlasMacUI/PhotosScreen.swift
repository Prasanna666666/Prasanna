import AtlasMacClient
import SwiftUI

/// Photos: the Core's photos page (metadata only). This screen lays out what the Core returns.
@MainActor
struct PhotosScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .photos, page: model.pages[.photos], notice: model.pageNotices[.photos], lastUpdated: model.pageUpdatedAt[.photos]) { model.openNextStep(.settings) }
        .task { await model.keepPage(.photos) }
    }
}
