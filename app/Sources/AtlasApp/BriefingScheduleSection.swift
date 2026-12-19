import AtlasKit
import SwiftUI

struct BriefingScheduleSection: View {
    @ObservedObject var model: AppModel

    var body: some View {
        Group {
            switch model.briefingSchedule {
            case .idle, .loading:
                ProgressView("Loading briefing schedule…")
            case .loaded(let status), .partial(let status, _):
                BriefingScheduleForm(status: status, saving: model.savingBriefingSchedule) { schedule in
                    await model.setBriefingSchedule(schedule)
                }
                .id(status.schedule)
            case .failed(let message), .denied(let message):
                Text(message)
                Button("Retry") { Task { await model.loadBriefingSchedule() } }
            case .empty, .unavailable:
                Text("Briefing schedules are unavailable.")
            }
            if let message = model.briefingScheduleMessage { Text(message) }
        }
        .task { await model.loadBriefingSchedule() }
    }
}

private struct BriefingScheduleForm: View {
    let status: BriefingScheduleStatus
    let saving: Bool
    let save: (BriefingSchedule?) async -> Void
    @State private var cadence: BriefingSchedule.Cadence
    @State private var hour: Int
    @State private var minute: Int
    @State private var weekday: Int
    @State private var areas: Set<BriefingSchedule.Area>
    private let days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

    init(status: BriefingScheduleStatus, saving: Bool, save: @escaping (BriefingSchedule?) async -> Void) {
        self.status = status
        self.saving = saving
        self.save = save
        _cadence = State(initialValue: status.schedule?.cadence ?? .daily)
        _hour = State(initialValue: status.schedule?.hour ?? 8)
        _minute = State(initialValue: status.schedule?.minute ?? 0)
        _weekday = State(initialValue: status.schedule?.weekday ?? 0)
        let local = Set(BriefingSchedule.Area.choices)
        let defaults = Set(BriefingSchedule.Area.localChoices).subtracting([.plannedBills])
        _areas = State(initialValue: (status.schedule?.areas ?? defaults).intersection(local))
    }

    var body: some View {
        if let nextAt = status.nextAt {
            Text("Next briefing: \(nextAt.formatted(date: .abbreviated, time: .shortened))")
        } else if status.schedule == nil {
            Text("Scheduled briefings are off.")
        }
        Picker("Repeat", selection: $cadence) {
            ForEach(BriefingSchedule.Cadence.allCases, id: \.self) { Text($0.label).tag($0) }
        }
        if cadence == .weekly {
            Picker("Day", selection: $weekday) {
                ForEach(days.indices, id: \.self) { Text(days[$0]).tag($0) }
            }
        }
        Stepper(value: $hour, in: 0...23) { Text("Hour (local time): \(hour)") }
        Stepper(value: $minute, in: 0...59) { Text("Minute: \(minute)") }
        DisclosureGroup("Include in this briefing") {
            Text("Mark individual messages in Library. Connected weather and travel are off unless you select them here and link a service in Connections.")
                .font(.caption)
            ForEach(BriefingSchedule.Area.choices, id: \.self) { area in
                Toggle(area.label, isOn: Binding(get: { areas.contains(area) }, set: {
                    if $0 { areas.insert(area) } else { areas.remove(area) }
                }))
            }
        }
        HStack {
            Button("Save schedule") {
                guard let schedule = BriefingSchedule(cadence: cadence, hour: hour, minute: minute,
                                                      weekday: cadence == .weekly ? weekday : nil, areas: areas) else { return }
                Task { await save(schedule) }
            }.disabled(areas.isEmpty)
            if status.schedule != nil {
                Button("Turn off schedule") { Task { await save(nil) } }
            }
        }
        .disabled(saving)
    }
}
