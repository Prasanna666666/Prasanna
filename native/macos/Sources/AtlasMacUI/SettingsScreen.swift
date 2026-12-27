import AtlasMacClient
import SwiftUI

/// Settings: the current state reported by the Core. Sources, the local model, paired devices and the installed version.
@MainActor
struct SettingsScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Settings")
                group("Sources and access") {
                    if model.allowedSources.isEmpty {
                        row("No source connected", "")
                        row("Core says", model.consentDebug)
                    } else {
                        ForEach(model.allowedSources, id: \.self) { source in
                            row(display(source), "Allowed")
                        }
                    }
                }
                group("Connectors") {
                    if let list = model.connectors, !list.connectors.isEmpty {
                        ForEach(list.connectors) { connector in
                            row(connector.title, Self.connectorState(connector))
                        }
                    } else {
                        row("No connectors reported", "")
                    }
                }
                group("Privacy") {
                    row("Core connection", "This Mac only")
                    row("Internet", "Only when you ask")
                }
                group("Local model") {
                    row("Answering model", model.modelChoice.map { display($0.choice) } ?? "Not reported")
                }
                group("Connected devices") {
                    let devices = model.devices?.devices.filter { !$0.isRevoked } ?? []
                    if devices.isEmpty {
                        row("No paired device", "")
                    } else {
                        ForEach(devices) { device in
                            row(device.label, device.connection)
                        }
                    }
                }
                group("Appearance") {
                    row("Appearance", "Light")
                }
            }
        }
        .task {
            await model.refreshUpdate()
            await model.loadDevices()
            await model.loadConnectors()
        }
    }

    /// Plain words for the Core's connector state. A link that lost its sign-in or changed account asks for a sign-in.
    static func connectorState(_ connector: ConnectorList.Connector) -> String {
        let signIn = connector.problem == "unauthorised" || connector.problem == "identity_changed"
        switch connector.state {
        case "connected": return "Connected"
        case "needs_attention": return signIn ? "Needs your sign-in" : "Needs attention"
        case "not_connected": return connector.problem == "identity_changed" ? "Needs your sign-in" : "Not connected"
        default: return "Not connected"
        }
    }

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
            content()
            HairlineRule()
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }

    private func row(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(value).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, 14)
        }
    }
}
