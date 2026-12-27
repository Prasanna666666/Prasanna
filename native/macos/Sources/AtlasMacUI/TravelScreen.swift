import AtlasMacClient
import SwiftUI

/// Travel: the Core's travel page, trips in order with days left and cost. This screen lays out what the Core returns.
@MainActor
struct TravelScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Travel")
                PageSurfaceView(page: model.pages[.travel], nextStepTitle: "Connect a travel source in Settings") {
                    model.openNextStep(.settings)
                }
            }
        }
        .task { await model.loadPage(.travel) }
    }
}
