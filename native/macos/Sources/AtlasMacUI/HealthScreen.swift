import AtlasMacClient
import SwiftUI

/// Health: its own privacy presentation. Atlas shows no health data until the owner allows it; the Core supplies none here.
@MainActor
struct HealthScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Health", context: "Shown only with your permission, and kept on your Core.")
                QuietLine(text: "Health is off. Atlas reads no health data until you allow it in Settings.")
            }
        }
    }
}
