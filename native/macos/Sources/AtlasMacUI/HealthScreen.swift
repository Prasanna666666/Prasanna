import AtlasMacClient
import SwiftUI

/// Health: the Core's health page. Readings, ranges and insights are computed by the Core; this screen lays out what it returns.
@MainActor
struct HealthScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Health")
                PageSurfaceView(page: model.pages[.health], nextStepTitle: "Set up Health in Settings") {
                    model.openNextStep(.settings)
                }
            }
        }
        .task { await model.loadPage(.health) }
    }
}
