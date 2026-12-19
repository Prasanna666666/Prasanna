import AtlasKit
import SwiftUI

struct SourceWatchersSection: View {
    @ObservedObject var model: AppModel

    var body: some View {
        Group {
            switch model.sourceWatchers {
            case .idle, .loading: ProgressView("Loading source watchers…")
            case .empty: Text("No source watchers are available.")
            case .loaded(let watchers), .partial(let watchers, _):
                ForEach(watchers) { watcher in
                    SourceWatcherRow(watcher: watcher) { change in
                        await model.updateSourceWatcher(watcher, change: change)
                    }
                    .disabled(model.savingWatcher)
                }
                Button("Refresh watchers") { Task { await model.loadSourceWatchers() } }.disabled(model.savingWatcher)
            default:
                if let notice = model.sourceWatchers.notice { StateNotice(text: notice) }
                Button("Retry") { Task { await model.loadSourceWatchers() } }
            }
            if let message = model.watcherMessage { Text(message) }
        }
        .task(id: model.scope) { await model.loadSourceWatchers() }
    }
}

private struct SourceWatcherRow: View {
    let watcher: SourceWatcher
    let update: (SourceWatcherChange) async -> Void
    @State private var cadence: String
    @State private var budget: String
    @State private var mode: SourceWatcher.AlertMode
    @State private var endEnabled: Bool
    @State private var endDate: Date
    @State private var confirmsPreparation = false

    init(watcher: SourceWatcher, update: @escaping (SourceWatcherChange) async -> Void) {
        self.watcher = watcher
        self.update = update
        _cadence = State(initialValue: String(watcher.cadenceMinutes))
        _budget = State(initialValue: String(watcher.dailyBudget))
        _mode = State(initialValue: watcher.alertMode)
        _endEnabled = State(initialValue: watcher.stopAfter != nil)
        _endDate = State(initialValue: watcher.stopAfter ?? Date().addingTimeInterval(24 * 60 * 60))
    }

    var body: some View {
        DisclosureGroup(watcher.title) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text(watcher.statusLabel)
                if watcher.isConnector {
                    Text("When enabled, Atlas asks this linked service for a revision code at your chosen interval. It does not retrieve the service’s records or change anything.")
                        .font(TextStyle.caption)
                }
                if watcher.notificationPending {
                    StateNotice(text: "A change was recorded. Atlas will retry saving its alert before checking the source again.", style: .warning)
                }
                if watcher.lastPollUnavailable { StateNotice(text: "The service didn’t provide a usable revision in the last check.", style: .warning) }
                Text("Checks today: \(watcher.pollsToday) of \(watcher.dailyBudget). Changes seen: \(watcher.changesSeen).")
                TextField("Minutes between checks", text: $cadence).textFieldStyle(.roundedBorder)
                TextField("Maximum checks per day", text: $budget).textFieldStyle(.roundedBorder)
                HStack {
                    Button("Save limits") {
                        guard let limits else { return }
                        Task { await update(limits) }
                    }
                    .disabled(limits == nil)
                    if watcher.state != .stopped {
                        Button(watcher.state == .paused ? (watcher.isConnector ? "Start watching" : "Resume watcher") : "Pause watcher") {
                            Task { await update(.paused(watcher.state != .paused)) }
                        }
                    }
                }
                if limits == nil { Text("Enter whole numbers from 1 to 1440.") }
                if !watcher.isConnector {
                    Picker("Notify me about", selection: $mode) {
                        ForEach(SourceWatcher.AlertMode.allCases, id: \.self) { Text($0.label).tag($0) }
                    }
                }
                Toggle("Stop watching at a date and time", isOn: $endEnabled)
                if endEnabled { DatePicker("Stop at", selection: $endDate) }
                Button("Save notification rule") {
                    Task { await update(.alertRule(watcher.isConnector ? .anyChange : mode, stopAfter: endEnabled ? endDate : nil)) }
                }
                .disabled(endEnabled && endDate <= Date())
                if let preparing = watcher.prepareReview {
                    Button(preparing ? "Stop preparing draft reviews" : "Prepare a draft review after changes…") {
                        if preparing { Task { await update(.prepareReview(false)) } }
                        else { confirmsPreparation = true }
                    }
                    .disabled(watcher.state == .stopped && !preparing)
                    .confirmationDialog("Prepare local draft reviews for this source?", isPresented: $confirmsPreparation) {
                        Button("Enable local draft reviews") { Task { await update(.prepareReview(true)) } }
                        Button("Cancel", role: .cancel) {}
                    } message: {
                        Text("Atlas can prepare one draft a day in Ask history from up to 12 new or changed items that match this rule. Nothing is sent or changed outside Atlas.")
                    }
                }
                Text("The watcher never exposes the changed text in a notification. An ended watch does not restart on its own.").font(.caption)
            }
            .padding(.vertical, Space.sm)
        }
    }

    private var limits: SourceWatcherChange? {
        let range = SourceWatcherChange.allowedRange
        guard let minutes = Int(cadence), range.contains(minutes), let daily = Int(budget), range.contains(daily) else { return nil }
        return .limits(cadenceMinutes: minutes, dailyBudget: daily)
    }
}
