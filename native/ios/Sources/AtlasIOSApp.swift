import SwiftUI

@main
@MainActor
struct AtlasIOSApp: App {
    // The qualified host pairing/transport is not part of this source-only
    // candidate. Do not construct a fake owner connection or show sample data.
    @StateObject private var state = MobileState()

    var body: some Scene {
        WindowGroup { AtlasMobileRoot(state: state) }
    }
}

@MainActor
struct AtlasMobileRoot: View {
    @ObservedObject var state: MobileState
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.scenePhase) private var scenePhase
    @State private var destination: MobileDestination = .chat

    var body: some View {
        Group {
            if sizeClass == .regular {
                NavigationSplitView {
                    List(MobileDestination.allCases) { item in
                        Button {
                            destination = item
                        } label: {
                            Label(item.rawValue, systemImage: item.symbol)
                                .fontWeight(destination == item ? .semibold : .regular)
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(destination == item ? .isSelected : [])
                    }
                    .navigationTitle("Atlas")
                } detail: {
                    NavigationStack { screen(destination) }
                }
            } else {
                TabView(selection: $destination) {
                    ForEach(MobileDestination.allCases) { item in
                        NavigationStack { screen(item) }
                            .tabItem { Label(item.rawValue, systemImage: item.symbol) }
                            .tag(item)
                    }
                }
            }
        }
        .tint(Color(red: 0.08, green: 0.40, blue: 0.36))
        .privacySensitive()
        .overlay {
            if scenePhase != .active {
                ZStack {
                    Color(uiColor: .systemBackground).ignoresSafeArea()
                    Label("Atlas", systemImage: "lock.shield")
                        .font(.title2.weight(.semibold))
                }
            }
        }
        .task {
            if state.linkState == .unavailable { await state.refreshConnection() }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await state.resumeForeground() } }
            else { state.pauseForeground() }
        }
    }

    @ViewBuilder private func screen(_ item: MobileDestination) -> some View {
        switch item {
        case .chat: MobileChatView(state: state)
        case .today: MobileTodayView(state: state)
        case .history: MobileHistoryView(state: state)
        case .activity: MobileActivityView(state: state)
        }
    }
}

@MainActor
struct LinkStatusView: View {
    @ObservedObject var state: MobileState
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(state.linkState.text, systemImage: state.isAuthorized ? "checkmark.shield" : "lock.shield")
                .font(.footnote.weight(.medium))
            if !state.isAuthorized {
                Text("Atlas requires the existing verified, enrolled private connection. No public host, cloud model or owner credential is used.")
                    .font(.caption).foregroundStyle(.secondary)
                if state.hasConnectionInput {
                    Button("Check connection") { Task { await state.refreshConnection() } }
                        .font(.caption.weight(.semibold))
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
        .accessibilityElement(children: .combine)
    }
}
