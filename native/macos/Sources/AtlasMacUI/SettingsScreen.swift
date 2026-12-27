import AtlasMacClient
import SwiftUI

/// Settings: the owner's choices (appearance, text size, opening screen, Ask sources, weather line, model), kept on this Mac,
/// and the current state reported by the Core: sources, the local model, paired devices and the installed version.
@MainActor
struct SettingsScreen: View {
    @ObservedObject var model: WorkspaceModel
    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    @AppStorage(AtlasPreferences.startScreenKey) private var startScreen = AtlasPreferences.StartScreen.home
    @AppStorage(AtlasPreferences.weatherLineKey) private var weatherLine = true

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Settings")
                group("Appearance") {
                    choiceRow("Appearance", $appearance, [(.system, "System"), (.light, "Light"), (.dark, "Dark")])
                    choiceRow("Text size", $textSize, [(.standard, "Standard"), (.large, "Large")])
                }
                group("Opening") {
                    choiceRow("Open on", $startScreen, [(.home, "Home"), (.today, "Today"), (.chat, "Chat")])
                    toggleRow("Weather line on Home", $weatherLine)
                }
                group("Sources and access") {
                    if model.allowedSources.isEmpty {
                        row("No source connected", "")
                        row("Core says", model.consentDebug)
                    } else {
                        ForEach(model.allowedSources, id: \.self) { source in
                            toggleRow(display(source), Binding(
                                get: { model.selectedSources.contains(source) },
                                set: { model.setSourceUsed(source, $0) }
                            ))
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
                    if model.modelChoice != nil {
                        if let eligible = model.modelChoice?.eligible, !eligible.isEmpty {
                            choiceRow("Model", modelSelection, [("auto", "Auto")] + eligible.map { ($0.modelId, $0.modelId) })
                        } else {
                            row("Installed models", "None yet")
                        }
                    }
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
            }
        }
        .task {
            await model.refreshUpdate()
            await model.loadDevices()
            await model.loadConnectors()
        }
    }

    /// Ask uses the Core's chosen model: Auto, or the installed model the owner picks. The pick is sent to the Core.
    private var modelSelection: Binding<String> {
        Binding(
            get: { model.modelChoice?.choice ?? "auto" },
            set: { id in Task { await model.chooseModel(id) } }
        )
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

    /// A label with an on/off switch on the right.
    private func toggleRow(_ label: String, _ isOn: Binding<Bool>) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Toggle(label, isOn: isOn).labelsHidden().toggleStyle(.switch)
            }
            .padding(.vertical, 14)
        }
    }

    /// A label above a segmented choice.
    private func choiceRow<T: Hashable>(_ label: String, _ selection: Binding<T>, _ options: [(T, String)]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            VStack(alignment: .leading, spacing: 10) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Picker(label, selection: selection) {
                    ForEach(options, id: \.0) { option in
                        Text(option.1).tag(option.0)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            .padding(.vertical, 14)
        }
    }
}
