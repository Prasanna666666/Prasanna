import AtlasRemoteKit
import SwiftUI

struct RowList: View {
    let rows: [AppModel.Row]
    var body: some View {
        if rows.isEmpty { Text("Nothing to show.").foregroundStyle(.secondary) }
        ForEach(rows) { row in
            VStack(alignment: .leading) {
                Text(row.title)
                Text(row.detail).font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

struct DashboardView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        List {
            Section("Home Atlas") {
                Text(model.link == .connected ? "Connected" : "Not connected")
                if let updated = model.dashboardUpdatedAt {
                    Text("Last updated: " + updated.formatted(date: .abbreviated, time: .standard))
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    Text("Last updated: not yet").font(.caption).foregroundStyle(.secondary)
                }
                if model.dashboardRefreshFailed {
                    Text("Refresh failed. Showing the last successful data.")
                        .font(.caption).foregroundStyle(.red)
                }
                Button("Refresh now") { Task { await model.loadDashboard() } }
                    .disabled(model.link != .connected)
            }
            if model.isOwner {
                Section("Waiting for your approval") { RowList(rows: model.pending) }
                Section("Needs attention") { RowList(rows: model.attention) }
            } else {
                Section("Shared with this device") {
                    ForEach(model.shared) { row in
                        Button(row.title + " — " + row.detail) { Task { await model.openShared(row) } }
                    }
                }
                Section("Asked from this device") {
                    ForEach(model.ownTasks) { task in
                        Button(task.question) { Task { await model.follow(task.id, question: task.question) } }
                    }
                }
            }
        }
        .task(id: model.link) {
            guard model.link == .connected else { return }
            await model.loadDashboard()
            while !Task.isCancelled {
                do {
                    try await Task.sleep(nanoseconds: 3_600_000_000_000)
                } catch {
                    return
                }
                if !Task.isCancelled { await model.loadDashboard() }
            }
        }
        .refreshable { await model.loadDashboard() }
    }
}
