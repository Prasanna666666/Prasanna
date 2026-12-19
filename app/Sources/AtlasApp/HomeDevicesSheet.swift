import AtlasKit
import SwiftUI

struct HomeDevicesSheet: View {
    let epoch: UUID
    let read: () async throws -> HomeDeviceReport
    let set: (HomeDeviceReport.Device, Int) async throws -> String
    let undo: (String) async throws -> Void
    let readSchedule: () async throws -> HomeScheduleStatus
    let armSchedule: (HeatingPlan, HomeDeviceReport.Device) async throws -> HomeScheduleStatus
    let stopSchedule: (String) async throws -> HomeScheduleStatus
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var generation = UUID()
    @State private var busy = false
    @State private var report: HomeDeviceReport?
    @State private var choice: HomeDeviceReport.Device?
    @State private var target = ""
    @State private var suggested: HeatingPlan.ActiveTarget?
    @State private var copiedPlan: HeatingPlan.ActiveTarget?
    @State private var confirming = false
    @State private var receipt: String?
    @State private var message: String?
    @State private var showsSchedule = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Thermostats", subtitle: "Reported by your connected home bridge. Changes are limited to the specific thermostat you choose.")
            if let message { StateNotice(text: message, style: .info) }
            if let report, report.state == "available", !report.devices.isEmpty {
                ScrollView {
                    ForEach(report.devices) { device in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(device.id).font(.headline)
                            LabeledContent("Target and mode", value: Self.temperature(device.target) + " · " + device.mode)
                            Text("Reported " + device.observedAt.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                            Button("Change this target…") { choice = device; target = ""; copiedPlan = nil; suggested = activePlanTarget() }
                                .disabled(busy || !device.canChange || receipt != nil)
                        }.padding(.bottom, Space.sm)
                    }
                }.frame(maxHeight: 225)
            }
            if let choice {
                TextField("New target in °C (5–35)", text: $target)
                if let suggested, suggested.tenths != choice.target {
                    Button("Use the current plan’s " + Self.temperature(suggested.tenths)) {
                        target = HomeEnergyReport.decimalTenths(suggested.tenths)
                        copiedPlan = suggested
                    }.disabled(busy)
                    let start = HeatingInterval.label(suggested.starts)
                    let end = HeatingInterval.label(suggested.ends)
                    Text("Plan interval: \(start) to \(end) (\(suggested.zone)). This only fills in the target; it does not apply or automate the plan.")
                        .font(.caption)
                }
                Button("Review change") { confirming = true }.disabled(nextTarget == nil || busy)
                Text("Target for " + choice.id + " only. A changed or stale device reading will stop the request.").font(.caption)
            }
            if let receipt {
                Button("Undo last target change") { Task { await restore(receipt) } }.disabled(busy)
                Text("Undo will refuse if someone changed the target again.").font(.caption)
            }
            HStack {
                if busy { ProgressView() }
                Button("Refresh") { Task { await refresh() } }.disabled(busy)
                Button("Heating program…") { showsSchedule = true }.disabled(busy)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(Space.xl).frame(width: 490)
        .task { await refresh() }
        .sheet(isPresented: $showsSchedule) {
            HomeScheduleSheet(devices: report?.devices ?? [], read: readSchedule, arm: armSchedule, stop: stopSchedule)
            .atlasForegroundPrivacy(always: true)
        }
        .onChange(of: epoch) { _, _ in clear() }
        .onChange(of: scenePhase) { _, phase in if phase == .background { clear() } }
        .onDisappear { clear() }
        .confirmationDialog("Change the thermostat target?", isPresented: $confirming) {
            if let device = choice, let new = nextTarget {
                Button("Set " + device.id + " to " + Self.temperature(new)) {
                    Task { await apply(device, new) }
                }
            }
        } message: {
            if let chosen = choice, let new = nextTarget {
                Text("Change the reported target from " + Self.temperature(chosen.target) + " to " + Self.temperature(new) + ".")
            }
        }
    }

    private var nextTarget: Int? {
        let raw = target.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: ",", with: ".")
        guard raw.range(of: #"^[0-9]{1,2}(\.[0-9])?$"#, options: .regularExpression) != nil,
              let decimal = Decimal(string: raw, locale: Locale(identifier: "en_US_POSIX")) else { return nil }
        let value = NSDecimalNumber(decimal: 10 * decimal).intValue
        return (50...350).contains(value) && value != choice?.target ? value : nil
    }

    private static func temperature(_ tenths: Int) -> String { HomeEnergyReport.decimalTenths(tenths) + " °C" }

    private func activePlanTarget() -> HeatingPlan.ActiveTarget? {
        (try? HeatingPlanStore.read())?.activeTarget(at: Date())
    }

    private func clear() {
        generation = UUID(); report = nil; choice = nil; target = ""; receipt = nil
        busy = false; message = nil; confirming = false; suggested = nil; copiedPlan = nil; showsSchedule = false
    }

    private func refresh() async {
        guard !busy, scenePhase == .active else { return }
        let token = generation
        busy = true
        defer { if generation == token { busy = false } }
        choice = nil; target = ""; suggested = nil; copiedPlan = nil
        let current = try? await read()
        guard generation == token, !Task.isCancelled else { return }
        report = current
        message = current?.state == "available" && current?.devices.isEmpty == false ? nil : "No usable thermostat readings were supplied. No change was made."
    }

    private func apply(_ device: HomeDeviceReport.Device, _ value: Int) async {
        guard !busy, scenePhase == .active, choice == device, nextTarget == value else { return }
        if let plan = copiedPlan, plan.tenths == value, activePlanTarget() != plan {
            suggested = activePlanTarget()
            copiedPlan = nil
            target = ""
            message = "The active heating plan changed. Nothing was sent. Review the current target again."
            return
        }
        let token = generation
        busy = true; choice = nil; target = ""; report = nil
        defer { if generation == token { busy = false } }
        do {
            let saved = try await set(device, value)
            guard generation == token else { return }
            receipt = saved
            message = "The bridge confirmed the new target."
        } catch {
            if generation == token { message = "Atlas couldn’t confirm a change. Refresh the device before trying again." }
        }
    }

    private func restore(_ action: String) async {
        guard !busy, receipt == action, scenePhase == .active else { return }
        let token = generation
        busy = true; receipt = nil; report = nil
        defer { if generation == token { busy = false } }
        do {
            try await undo(action)
            if generation == token { message = "The bridge confirmed the previous target was restored." }
        } catch {
            if generation == token { message = "Atlas couldn’t confirm undo. Refresh the device to check its current target." }
        }
    }
}
