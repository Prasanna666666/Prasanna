import AtlasKit
import SwiftUI

struct HomeScheduleSheet: View {
    let devices: [HomeDeviceReport.Device]
    let read: () async throws -> HomeScheduleStatus
    let arm: (HeatingPlan, HomeDeviceReport.Device) async throws -> HomeScheduleStatus
    let stop: (String) async throws -> HomeScheduleStatus
    var stopOnly = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var current: HomeScheduleStatus?
    @State private var plan: HeatingPlan?
    @State private var selected = ""
    @State private var notice: String?
    @State private var confirming = false
    @State private var busy = false

    private var device: HomeDeviceReport.Device? { devices.first { $0.id == selected && $0.canChange } }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(
                title: "One-week heating program",
                subtitle: stopOnly ? "Check or stop the program saved on this Mac, even with no bridge connection."
                    : "Atlas changes only the selected thermostat toward your saved plan, at the beginning of each listed interval."
            )
            if !stopOnly {
                Text("No missed changes catch up. Clock-change days are skipped. The bridge must still be connected and the device fresh. Stops automatically after seven days.")
                    .font(.caption)
            }
            if let current { Text(statusLabel(current)).font(.headline) }
            if let notice { StateNotice(text: notice, style: .warning) }
            if current?.state == "not_armed", !stopOnly, let plan {
                Picker("Thermostat", selection: $selected) {
                    Text("Choose one thermostat").tag("")
                    ForEach(devices.filter(\.canChange)) { Text($0.id).tag($0.id) }
                }
                Text("Plan time zone: " + plan.zone).font(.caption)
                ScrollView {
                    ForEach(plan.intervals) { slot in
                        Text(weekday(slot.weekday) + " at " + HeatingInterval.label(slot.startMinute)
                             + ": " + NSDecimalNumber(decimal: slot.celsius).stringValue + " °C")
                    }
                }.frame(maxHeight: 140)
                if let device, plan.scheduleBody(device: device.id, version: device.version) != nil {
                    Button("Review and arm…") { confirming = true }.disabled(busy)
                } else {
                    Text("Choose a device with a current reading. Every automatic target must be within 12–26 °C.").font(.caption)
                }
            } else if current?.state == "not_armed" {
                Text(stopOnly ? "No automatic changes are programmed." : "Create and save a private weekly heating plan first.")
            } else if let id = current?.programID {
                Button("Stop future changes", role: .destructive) { Task { await removeProgram(id) } }.disabled(busy)
            }
            HStack {
                if busy { ProgressView() }
                Button("Refresh") { Task { await refresh() } }.disabled(busy)
                Spacer()
                Button("Done") { dismiss() }.disabled(busy)
            }
        }
        .padding(Space.xl).frame(width: 490)
        .confirmationDialog("Allow this thermostat to follow the listed starts for seven days?", isPresented: $confirming) {
            if !stopOnly, let plan, let device {
                Button("Arm only " + device.id) { Task { await armProgram(plan, device) } }
            }
        } message: {
            Text("This allows future automatic target changes on this one thermostat. Use Stop to prevent future changes; it won’t undo a change already applied.")
        }
        .task { await refresh() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { confirming = false } }
    }

    private func weekday(_ day: Int) -> String {
        let names = Calendar(identifier: .gregorian).shortWeekdaySymbols
        return names[day % 7]
    }

    private func statusLabel(_ current: HomeScheduleStatus) -> String {
        switch current.state {
        case "armed": return "Armed: " + (current.device ?? "") + " · last result: " + (current.lastResult ?? "none").replacingOccurrences(of: "_", with: " ")
        case "expired": return "Expired. No future changes."
        case "link_changed": return "Bridge link changed. No future changes."
        case "owner_changed": return "The owner who armed this program no longer has access. Stop it and review a new program to use it again."
        default: return "Not armed"
        }
    }

    private func refresh() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            current = try await read()
            plan = stopOnly ? nil : (try HeatingPlanStore.read())
            notice = nil
        }
        catch { current = nil; notice = "Atlas couldn’t confirm the program or read the saved plan." }
    }

    private func armProgram(_ reviewed: HeatingPlan, _ device: HomeDeviceReport.Device) async {
        guard !stopOnly, !busy, scenePhase == .active, (try? HeatingPlanStore.read()) == reviewed else { return }
        busy = true
        defer { busy = false }
        do { current = try await arm(reviewed, device); notice = nil }
        catch { notice = "No program was confirmed. Refresh and check the thermostat before trying again." }
    }

    private func removeProgram(_ id: String) async {
        guard !busy, scenePhase == .active, current?.programID == id else { return }
        busy = true
        defer { busy = false }
        do { current = try await stop(id); notice = nil }
        catch { notice = "Atlas couldn’t confirm that future changes stopped. Refresh the program state." }
    }
}
