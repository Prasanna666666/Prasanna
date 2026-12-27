import AtlasMacClient
import SwiftUI

/// Money: the Core's money page. Savings, unusual spending and bills are computed by the Core; this screen lays out what it returns.
@MainActor
struct FinanceScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Money")
                PageSurfaceView(page: model.pages[.money], nextStepTitle: "Set up Money in Settings") {
                    model.openNextStep(.settings)
                }
            }
        }
        .task { await model.loadPage(.money) }
    }
}
