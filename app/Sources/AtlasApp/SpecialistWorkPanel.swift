import AtlasKit
import SwiftUI

struct SpecialistWorkPanel: View {
    let taskID: String
    let allowed: Set<String>
    let accessEpoch: UUID
    let read: (String) async throws -> SpecialistWork
    @Environment(\.scenePhase) private var scenePhase
    @State private var opened = false
    @State private var work: SpecialistWork?
    @State private var notice: String?
    @State private var loading = false
    @State private var ticket = UUID()

    var body: some View {
        DisclosureGroup("Specialist work", isExpanded: $opened) {
            if loading { ProgressView("Checking specialist status…") }
            if let notice { Text(notice).font(.caption) }
            if scenePhase == .active, let work, work.allowed(in: allowed) {
                ForEach(work.rows) { row in
                    LabeledContent(row.role + " · " + SourceNames.title(row.id), value: row.message)
                }
            }
            Button("Refresh status") { Task { await load() } }.disabled(loading)
        }
        .task(id: opened) { if opened && scenePhase == .active { await load() } else { clear() } }
        .onChange(of: allowed) { clear() }
        .onChange(of: accessEpoch) { clear() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear { clear() }
    }

    private func clear() {
        work = nil
        notice = nil
        loading = false
        ticket = UUID()
    }

    private func load() async {
        guard !loading, opened, scenePhase == .active else { return }
        let request = UUID()
        ticket = request
        loading = true
        do {
            let result = try await read(taskID)
            guard ticket == request, opened, scenePhase == .active, !Task.isCancelled else { return }
            if result.allowed(in: allowed) { work = result; notice = nil }
        } catch {
            guard ticket == request, opened, scenePhase == .active, !Task.isCancelled else { return }
            work = nil
            notice = "No specialist status is available for this question."
        }
        if ticket == request { loading = false }
    }
}
