import AppKit
import AtlasKit
import ServiceManagement
import SwiftUI

@MainActor
private struct SystemLoginItem: LoginItemService {
    var status: LoginItemStatus {
        switch SMAppService.mainApp.status {
        case .enabled: return .enabled
        case .requiresApproval: return .needsApproval
        case .notRegistered: return .off
        case .notFound: return .unavailable
        @unknown default: return .unavailable
        }
    }

    func register() throws { try SMAppService.mainApp.register() }
    func unregister() throws { try SMAppService.mainApp.unregister() }
}

@MainActor
struct LoginItemSection: View {
    @State private var status: LoginItemStatus = .unavailable
    @State private var failure: String?
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let theme = Theme(scheme)
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Opening Atlas").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Toggle("Open Atlas at sign-in", isOn: Binding(get: { status.enabledOrRequested }, set: setEnabled))
                .disabled(status == .unavailable)
            Text(status.description).font(TextStyle.caption).foregroundStyle(theme.textSecondary)
            if status == .needsApproval {
                Button("Open Login Items in System Settings") { SMAppService.openSystemSettingsLoginItems() }
            }
            if let failure { StateNotice(text: failure, style: .warning) }
        }
        .onAppear(perform: refresh)
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in refresh() }
    }

    private func refresh() { status = SystemLoginItem().status }

    private func setEnabled(_ enabled: Bool) {
        let result = LoginItemResult.setEnabled(enabled, service: SystemLoginItem())
        status = result.status
        failure = result.failure
    }
}
