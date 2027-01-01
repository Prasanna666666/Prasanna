import AtlasMacClient
import SwiftUI

/// Health: the Core's health page. Readings, ranges and insights are computed by the Core; this screen lays out what it returns.
@MainActor
struct HealthScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .health, page: model.pages[.health], notice: model.pageNotices[.health], lastUpdated: model.pageUpdatedAt[.health]) { model.openNextStep(.settings) }
        .task { await model.keepPage(.health) }
    }
}
