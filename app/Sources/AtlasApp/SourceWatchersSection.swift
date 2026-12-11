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

    init(watcher: SourceWatcher, update: @escaping (SourceWatcherChange) async -> Void) {
        self.watcher = watcher
        self.update = update
        _cadence = State(initialValue: String(watcher.cadenceMinutes))
        _budget = State(initialValue: String(watcher.dailyBudget))
    }

    var body: some View {
        DisclosureGroup(SourceNames.title(watcher.id)) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text(watcher.state.label)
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
                        Button(watcher.state == .paused ? "Resume watcher" : "Pause watcher") {
                            Task { await update(.paused(watcher.state != .paused)) }
                        }
                    }
                }
                if limits == nil { Text("Enter whole numbers from 1 to 1440.") }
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
