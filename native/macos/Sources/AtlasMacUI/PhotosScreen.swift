import AtlasMacClient
import SwiftUI

/// Photos: the Core's photos page (metadata only). This screen lays out what the Core returns.
@MainActor
struct PhotosScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Photos")
                PageSurfaceView(page: model.pages[.photos], nextStepTitle: "Allow Photos in Settings") {
                    model.openNextStep(.settings)
                }
            }
        }
        .task { await model.loadPage(.photos) }
    }
}
