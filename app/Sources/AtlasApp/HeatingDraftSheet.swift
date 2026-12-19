import AtlasKit
import SwiftUI

struct HeatingDraftSheet: View {
    let resolve: (String, String) async throws -> LocalTimePreview
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var zone = TimeZone.current.identifier
    @State private var weekday = 1
    @State private var start = ""
    @State private var end = ""
    @State private var temperature = ""
    @State private var day = ""
    @State private var ratedWatts = ""
    @State private var intervals: [HeatingInterval] = []
    @State private var preview: [String] = []
    @State private var request: UUID?
    @State private var notice: String?
    @State private var storageNotice: String?
    @State private var loadedPlan = false
    @State private var hasSavedPlan = false
    @State private var savedBaseline: HeatingPlan?
    @State private var confirmsRemoval = false
    private let days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Heating schedule draft", subtitle: "Save a private plan on this Mac. Saving never changes a thermostat.")
            TextField("Home time zone (e.g. Europe/Amsterdam)", text: $zone)
            Picker("Day of week", selection: $weekday) {
                ForEach(days.indices, id: \.self) { index in Text(days[index]).tag(index + 1) }
            }
            HStack {
                TextField("From HH:MM", text: $start)
                TextField("To HH:MM", text: $end)
                TextField("Temperature °C", text: $temperature)
            }
            Text("For a range across midnight, end the first day at 24:00 and start the next day at 00:00.").font(.caption)
            Button("Add interval to draft") { add() }.disabled(intervals.count >= 24)
            ScrollView {
                VStack(alignment: .leading, spacing: Space.sm) {
                    ForEach(intervals) { item in
                        HStack {
                            Text("\(days[item.weekday - 1]) · \(HeatingInterval.label(item.startMinute))–\(HeatingInterval.label(item.endMinute)) · \(item.celsius.formatted()) °C")
                            Spacer()
                            Button("Remove", role: .destructive) {
                                intervals.removeAll { $0.id == item.id }
                                resetPreview()
                            }.accessibilityLabel("Remove \(days[item.weekday - 1]) interval at \(HeatingInterval.label(item.startMinute))")
                        }
                    }
                }
            }.frame(maxHeight: 180)
            if !intervals.isEmpty {
                DisclosureGroup("Compare with continuous operation") {
                    TextField("Total rated input of the heaters (watts)", text: $ratedWatts)
                    if let ceiling = HeatingInterval.nominalWeekKWh(intervals: intervals, ratedWatts: ratedWatts) {
                        LabeledContent("If all heaters ran at rated input throughout", value: ceiling.formatted(.number.precision(.fractionLength(2))) + " kWh")
                        if let savedBaseline, savedBaseline.zone == zone.trimmingCharacters(in: .whitespacesAndNewlines),
                           let previous = HeatingInterval.nominalWeekKWh(intervals: savedBaseline.intervals, ratedWatts: ratedWatts) {
                            LabeledContent("Saved plan at the same rated input", value: energyLabel(previous))
                            LabeledContent("Draft minus saved plan", value: energyLabel(ceiling - previous))
                            Text("Compares scheduled running time, not the effect of different temperatures.").font(.caption)
                        }
                        Text("A nominal week, not measured usage or a cost forecast. Actual cycling and clock changes can alter consumption.").font(.caption)
                    } else if !ratedWatts.isEmpty {
                        Text("Enter total rated input as whole watts, from 1 to 30,000.").font(.caption)
                    }
                }
            }
            TextField("Date to check for clock changes (YYYY-MM-DD)", text: $day)
            Button("Check time on that date") { check() }
                .disabled(request != nil || intervals.isEmpty || scenePhase != .active)
            if let notice { StateNotice(text: notice, style: .warning) }
            if request != nil { ProgressView("Checking local clock times…") }
            ForEach(Array(preview.enumerated()), id: \.offset) { _, line in Text(line).font(.caption) }
            if let storageNotice { Text(storageNotice).font(.caption) }
            HStack {
                Button("Save on this Mac") { save() }.disabled(!loadedPlan || intervals.isEmpty || scenePhase != .active)
                if hasSavedPlan {
                    Button("Delete saved plan…", role: .destructive) { confirmsRemoval = true }
                        .disabled(scenePhase != .active)
                } else if !loadedPlan {
                    Button("Retry saved plan") { load() }.disabled(scenePhase != .active)
                }
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(Space.xl).frame(minWidth: 540)
        .onChange(of: zone) { _, _ in resetPreview() }
        .onChange(of: day) { _, _ in resetPreview() }
        .onAppear { if scenePhase == .active { load() } }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { load() } else { clear() }
        }
        .confirmationDialog("Delete the saved heating plan?", isPresented: $confirmsRemoval) {
            Button("Delete saved plan", role: .destructive) { remove() }
        }
        .onDisappear { clear() }
    }

    private func energyLabel(_ kWh: Decimal) -> String {
        kWh.formatted(.number.precision(.fractionLength(2))) + " kWh"
    }

    private func load() {
        do {
            let plan = try HeatingPlanStore.read()
            savedBaseline = plan
            if let plan { zone = plan.zone; intervals = plan.intervals }
            hasSavedPlan = plan != nil
            loadedPlan = true
            storageNotice = nil
        } catch {
            loadedPlan = false
            savedBaseline = nil
            storageNotice = "Atlas couldn’t read the saved plan. It won’t overwrite it."
        }
    }

    private func save() {
        guard loadedPlan, scenePhase == .active else { return }
        guard let plan = HeatingPlan(zone: zone.trimmingCharacters(in: .whitespacesAndNewlines), intervals: intervals) else {
            storageNotice = "Use a named time zone such as Europe/Amsterdam and at least one valid interval."
            return
        }
        do {
            try HeatingPlanStore.save(plan)
            savedBaseline = plan
            hasSavedPlan = true
            storageNotice = "Saved on this Mac. No device settings changed."
        } catch {
            storageNotice = "Atlas couldn’t save this plan. No save was confirmed."
        }
    }

    private func remove() {
        guard loadedPlan, hasSavedPlan, scenePhase == .active else { return }
        do {
            try HeatingPlanStore.remove()
            clear()
            loadedPlan = true
            storageNotice = "Saved plan deleted. No device settings changed."
        } catch {
            storageNotice = "Atlas couldn’t confirm deletion."
        }
    }

    private func add() {
        guard intervals.count < 24, let interval = HeatingInterval(weekday: weekday, start: start, end: end, celsius: temperature) else {
            notice = "Enter two same-day 24-hour times and a temperature from 5 to 35 °C."
            return
        }
        guard !intervals.contains(where: { $0.overlaps(interval) }) else {
            notice = "That interval overlaps another draft for the same day."
            return
        }
        intervals.append(interval)
        intervals.sort { ($0.weekday, $0.startMinute) < ($1.weekday, $1.startMinute) }
        resetPreview()
    }

    private func clear() {
        loadedPlan = false; hasSavedPlan = false; confirmsRemoval = false
        savedBaseline = nil
        storageNotice = nil
        zone = TimeZone.current.identifier
        intervals = []
        start = ""; end = ""; temperature = ""; day = ""; ratedWatts = ""
        resetPreview()
    }

    private func resetPreview() { request = nil; preview = []; notice = nil }

    private func check() {
        let civil = day.trimmingCharacters(in: .whitespacesAndNewlines)
        let home = zone.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let weekday = HeatingInterval.weekday(on: civil), TimeZone(identifier: home) != nil else {
            notice = "Enter a real date and a named time zone such as Europe/Amsterdam."
            return
        }
        let items = intervals.filter { $0.weekday == weekday }
        guard !items.isEmpty else { notice = "There are no draft intervals on that weekday."; return }
        resetPreview()
        let id = UUID()
        request = id
        Task {
            defer { if request == id { request = nil } }
            do {
                var lines = ["\(civil) · \(home)"]
                for interval in items {
                    var boundaries: [LocalTimePreview] = []
                    for minute in [interval.startMinute, interval.endMinute] {
                        guard request == id, scenePhase == .active else { return }
                        let wall = HeatingInterval.label(minute)
                        guard let local = HeatingInterval.wallInput(date: civil, minute: minute) else {
                            throw AtlasError.core(code: "internal_error")
                        }
                        let result = try await resolve(local, home)
                        guard result.localMinute == local, result.timeZone == home else {
                            throw AtlasError.core(code: "internal_error")
                        }
                        boundaries.append(result)
                        switch result.state {
                        case .exact: lines.append(wall + " · " + (result.choices.first?.offsetLabel ?? "Offset unknown"))
                        case .ambiguous:
                            lines.append(wall + " occurs twice (" + result.choices.map(\.offsetLabel).joined(separator: ", ") + "). No time chosen.")
                        case .nonexistent: lines.append(wall + " does not occur on this date. Change this interval before using the draft.")
                        }
                    }
                    if boundaries.count == 2, let seconds = HeatingInterval.elapsedSeconds(from: boundaries[0], to: boundaries[1]) {
                        let hours = (Decimal(seconds) / Decimal(3600)).formatted(.number.precision(.fractionLength(2)))
                        let nominal = (interval.endMinute - interval.startMinute) * 60
                        lines.append("Elapsed: " + hours + " h" + (seconds == nominal ? "" : " (differs from clock times)"))
                    } else {
                        lines.append("Elapsed time not confirmed. No offset was guessed.")
                    }
                }
                if request == id, scenePhase == .active { preview = lines }
            } catch {
                if request == id, scenePhase == .active { notice = "Atlas couldn’t check the clock change. It has not assumed an offset." }
            }
        }
    }
}
