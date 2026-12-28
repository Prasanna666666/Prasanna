import AtlasMacClient
import SwiftUI

/// Today: the Core's today page. The Core picks the most useful item and groups the day; this screen lays out what it returns.
@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .today, page: model.pages[.today]) { model.openNextStep(.settings) }
        .task {
            while !Task.isCancelled {  // the owner's own refresh interval decides when it is asked again
                await model.loadTodayIfDue()
                try? await Task.sleep(for: .seconds(30))
            }
        }
    }
}
