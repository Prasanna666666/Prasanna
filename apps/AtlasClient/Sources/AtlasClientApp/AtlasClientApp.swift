import AtlasRemoteKit
import SwiftUI

@main
struct AtlasClientApp: App {
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .task(id: scenePhase) {
                    // While on screen: check the home Core, finish anything unconfirmed, and follow the current question.
                    while scenePhase == .active && !Task.isCancelled {
                        await model.refresh()
                        try? await Task.sleep(nanoseconds: 3_000_000_000)
                    }
                }
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        if model.enrolment == nil {
            SetupView()
        } else {
            VStack(spacing: 0) {
                LinkBanner()
                TabView {
                    ChatView().tabItem { Label("Chat", systemImage: "bubble.left") }
                    DashboardView().tabItem { Label("Dashboard", systemImage: "square.grid.2x2") }
                    HistoryView().tabItem { Label("History", systemImage: "clock") }
                    ApprovalsView().tabItem { Label("Approvals", systemImage: "checkmark.shield") }
                    DevicesView().tabItem { Label("Devices", systemImage: "iphone") }
                }
            }
        }
    }
}

struct LinkBanner: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Group {
            switch model.link {
            case .connected: EmptyView()
            case .reconnecting: Label("Reconnecting to your home Atlas…", systemImage: "arrow.triangle.2.circlepath")
            case .unavailable: Label("Home Atlas unavailable. Pending work is not done yet.", systemImage: "wifi.slash")
            case .revoked: Label("This device was removed by the owner.", systemImage: "xmark.octagon")
            case .notEnrolled: EmptyView()
            }
        }
        .padding(8)
        if let notice = model.notice { Text(notice).font(.footnote).padding(.horizontal) }
    }
}
