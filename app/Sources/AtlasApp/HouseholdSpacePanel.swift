import AtlasKit
import SwiftUI

struct HouseholdSpacePanel: View {
    private enum Tool: String, Identifiable {
        case plan, energy, thermostats, schedule
        var id: String { rawValue }
    }

    @ObservedObject var model: AppModel
    let onClose: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @AccessibilityFocusState private var readsHeader: Bool
    @State private var tool: Tool?
    @State private var checkedConnections = false

    private var home: ConnectorView? {
        switch model.connections {
        case .loaded(let items), .partial(let items, _): return items.first { $0.id == "home" }
        default: return nil
        }
    }

    private var canReadHome: Bool {
        checkedConnections && home?.isConnected == true && !model.connectorChanges.contains("home") && scenePhase == .active
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            Button("Back to Home", action: onClose)
                .accessibilityIdentifier("atlas-household-back")
            PageHeader(title: "Home and energy", subtitle: "Everyday household records, heating plans and measured energy.",
                       subtitleAccessibilityID: "atlas-household-panel-summary")
                .accessibilityElement(children: .contain)
                .accessibilityFocused($readsHeader)
            if hasLocalHomeRecords {
                VStack(alignment: .leading, spacing: Space.sm) {
                    Text("Everyday").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                    recordShortcut(.groceries, label: "Grocery list")
                    recordShortcut(.inventory, label: "Household inventory")
                    recordShortcut(.admin, label: "Letters and paperwork")
                }
                Divider()
            } else {
                switch model.capabilities {
                case .idle, .loading:
                    ProgressView("Checking local household records…")
                        .accessibilityIdentifier("atlas-household-checking-local-records")
                case .unavailable, .failed:
                    StateNotice(text: "Local household records couldn’t be checked. Your heating plan is still available.")
                    Button("Check local records again") { Task { await model.loadCapabilities() } }
                default:
                    EmptyView()
                }
            }
            Button("Edit my private heating plan…") { tool = .plan }
                .accessibilityHint("A draft saved on this Mac. Nothing is sent to a thermostat.")
            Button("Review or stop the saved heating program…") { tool = .schedule }
                .accessibilityHint("Checks the program on this Mac even when the thermostat bridge is disconnected.")
            if canReadHome {
                Button("Check measured energy…") { tool = .energy }
                    .accessibilityHint("Reads measured usage from your existing home connection.")
                Button("Review thermostats and active schedules…") { tool = .thermostats }
                    .accessibilityHint("Opens controls for review. Nothing changes when you open this.")
            } else if checkedConnections {
                StateNotice(text: "Measured energy and controls need a working home connection. You can still save a local heating plan.")
                if Sidebar.destinations(model.availability).contains(.lifeArea("Connections")) {
                    Button("Open Connections") {
                        onClose()
                        model.select(.lifeArea("Connections"))
                    }
                }
            } else {
                ProgressView("Checking whether a home connection is available…")
                    .accessibilityIdentifier("atlas-household-checking-connection")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onExitCommand(perform: onClose)
        .task {
            readsHeader = true
            await model.loadConnections()
            if !Task.isCancelled { checkedConnections = true }
        }
        .onChange(of: model.homeEnergyEpoch) { _, _ in
            if tool != .plan && tool != .schedule { tool = nil }
        }
        .sheet(item: $tool) { selected in
            switch selected {
            case .plan:
                HeatingDraftSheet(resolve: model.resolveLocalTime(_:zone:))
            case .schedule:
                HomeScheduleSheet(devices: [], read: model.readHeatingSchedule, arm: model.armHeatingSchedule(_:device:),
                                  stop: model.stopHeatingSchedule(_:), stopOnly: true)
                    .id(model.homeEnergyEpoch)
            case .energy:
                if canReadHome { HomeEnergyView(epoch: model.homeEnergyEpoch, read: model.readHomeEnergy) }
                else { StateNotice(text: "The home connection is no longer available.").padding(Space.xl) }
            case .thermostats:
                if canReadHome {
                    HomeDevicesSheet(epoch: model.homeEnergyEpoch, read: model.readHomeDevices,
                                     set: model.setHomeHeating(_:target:), undo: model.undoHomeHeating(_:),
                                     readSchedule: model.readHeatingSchedule, armSchedule: model.armHeatingSchedule(_:device:),
                                     stopSchedule: model.stopHeatingSchedule(_:))
                } else { StateNotice(text: "The home connection is no longer available.").padding(Space.xl) }
            }
        }
    }

    private var hasLocalHomeRecords: Bool {
        let visible = Sidebar.destinations(model.availability)
        return [OwnDomain.groceries, .inventory, .admin].contains { visible.contains(.lifeArea($0.title)) }
    }

    @ViewBuilder
    private func recordShortcut(_ domain: OwnDomain, label: String) -> some View {
        let destination = Destination.lifeArea(domain.title)
        if Sidebar.destinations(model.availability).contains(destination) {
            Button(label) {
                guard Sidebar.destinations(model.availability).contains(destination) else { return }
                onClose()
                model.select(destination)
            }
            .accessibilityHint("Opens your saved local records. No connector is needed.")
            .accessibilityIdentifier("atlas-household-" + domain.rawValue)
        }
    }
}
