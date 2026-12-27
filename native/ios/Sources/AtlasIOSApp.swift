import SwiftUI

@main
@MainActor
struct AtlasIOSApp: App {
    // NA-62: the pairing kept in the Keychain, if this phone is paired. No pairing means the
    // pairing screen is shown instead; no sample data or fake owner connection is ever built.
    @StateObject private var state = MobileState(session: PairedMac.restore())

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
    @State private var phoneTab: PhoneTab = .screen(.chat)

    var body: some View {
        Group {
            if state.session == nil {
                PairingScreen(state: state)
            } else if sizeClass == .regular {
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
                    NavigationStack { mobileScreen(destination, state: state) }
                }
            } else {
                // Phone: four tabs and a More list for the rest of the Mac rail.
                TabView(selection: $phoneTab) {
                    ForEach(MobileDestination.phoneTabs) { item in
                        NavigationStack { mobileScreen(item, state: state) }
                            .tabItem { Label(item.rawValue, systemImage: item.symbol) }
                            .tag(PhoneTab.screen(item))
                    }
                    NavigationStack { MobileMoreList(state: state) }
                        .tabItem { Label("More", systemImage: "ellipsis.circle") }
                        .tag(PhoneTab.more)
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

}

/// Selection of the phone's tab bar: one of the four tabs, or the More list.
enum PhoneTab: Hashable {
    case screen(MobileDestination)
    case more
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
