import SwiftUI
import UIKit

/// The Mac app's approved colours (DesignSystem.swift AtlasStyle), adaptive light and dark.
enum AtlasStyle {
    static let accent = Color(uiColor: UIColor { trait in
        trait.userInterfaceStyle == .dark
            ? UIColor(red: 0.420, green: 0.580, blue: 1.000, alpha: 1)
            : UIColor(red: 0.150, green: 0.400, blue: 1.000, alpha: 1)
    })
}

@main
@MainActor
struct AtlasIOSApp: App {
    // NA-62: the pairing kept in the Keychain, if this phone is paired. No pairing means the
    // pairing screen is shown instead; no sample data or fake owner connection is ever built.
    @StateObject private var state = MobileState(session: PairedMac.restore())

    init() {
        // NA-50: titles about 28pt, semibold, as the Mac screens set them.
        let appearance = UINavigationBarAppearance()
        appearance.largeTitleTextAttributes = [.font: UIFont.systemFont(ofSize: 28, weight: .semibold)]
        UINavigationBar.appearance().standardAppearance = appearance
        UINavigationBar.appearance().scrollEdgeAppearance = appearance
    }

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
        .tint(AtlasStyle.accent)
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
            // NA-04: a failure is one plain line and one Try again control.
            if case .failed = state.linkState, state.hasConnectionInput {
                Button("Try again") { Task { await state.refreshConnection() } }
                    .font(.caption.weight(.semibold))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}
