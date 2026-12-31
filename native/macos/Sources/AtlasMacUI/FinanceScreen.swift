import AtlasMacClient
import SwiftUI

/// Money: the Core's money page. Savings, unusual spending and bills are computed by the Core; this screen lays out what it returns.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .money, page: model.pages[.money], notice: model.pageNotices[.money], lastUpdated: model.pageUpdatedAt[.money]) { model.openNextStep(.settings) }
        .task { await model.keepPage(.money) }
    }
}
