import AtlasMacClient
import SwiftUI

/// Today: the Core's today page. The Core picks the most useful item and groups the day; this screen lays out what it returns.
@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Today")
                Button("Refresh insights") { Task { await model.loadPage(.today) } }
                    .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                    .disabled(!model.connected)
                PageSurfaceView(page: model.pages[.today], nextStepTitle: "Ask Atlas what needs you today") {
                    model.openNextStep(.home, draft: "What needs my attention today?")
                }
            }
        }
        .task { await model.loadTodayIfDue() }
    }
}
