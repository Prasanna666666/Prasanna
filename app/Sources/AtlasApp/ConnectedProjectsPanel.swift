import AtlasKit
import SwiftUI

struct ConnectedProjectsPanel: View {
    let epoch: UUID
    let read: () async throws -> ConnectedWorkProjects
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var ticket: UUID?
    @State private var snapshot: ConnectedWorkProjects?
    @State private var issue: String?

    var body: some View {
        DisclosureGroup("Projects from your work connection", isExpanded: $expanded) {
            Text("Read-only. Atlas doesn’t sync this report, edit work projects, or send your local plans.")
                .font(.caption)
            Button("Read connected projects") { Task { await load() } }
                .disabled(ticket != nil || scenePhase != .active)
            if ticket != nil { ProgressView("Reading projects…") }
            if let issue { StateNotice(text: issue, style: .warning) }
            if let snapshot, snapshot.state == "available" {
                if snapshot.projects.isEmpty { Text("No projects were reported.") }
                if snapshot.more { Text("The work service says this report is incomplete.").font(.caption) }
                ForEach(snapshot.projects) { project in
                    DisclosureGroup(project.title) {
                        LabeledContent("Reported stage", value: project.stage.capitalized)
                        LabeledContent("Deadline", value: project.due ?? "Not reported")
                        if !project.deliverable.isEmpty { LabeledContent("Deliverable", value: project.deliverable) }
                        if !project.blocker.isEmpty { LabeledContent("Blocker", value: project.blocker) }
                        if let note = project.dependencyNote { StateNotice(text: note, style: .info) }
                        ForEach(project.dependsOn, id: \.self) { id in
                            Text(snapshot.projects.first(where: { $0.id == id })?.title ?? "Prerequisite not included")
                                .font(.caption)
                        }
                    }
                }
            }
        }
        .onChange(of: epoch) { _, _ in clear(); issue = "The work connection changed. Read a new report to continue." }
        .onChange(of: expanded) { _, open in if !open { clear() } }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear { clear() }
    }

    private func load() async {
        guard expanded, scenePhase == .active, ticket == nil else { return }
        let current = UUID()
        ticket = current; snapshot = nil; issue = nil
        defer { if ticket == current { ticket = nil } }
        do {
            let fresh = try await read()
            guard ticket == current, expanded, scenePhase == .active, !Task.isCancelled else { return }
            if fresh.state == "available" { snapshot = fresh }
            else if fresh.state == "not_connected" { issue = "Connect a work service in Connections first." }
            else { issue = "The work service did not return a usable project report." }
        } catch {
            if ticket == current { issue = "Atlas couldn’t confirm access to the project report." }
        }
    }

    private func clear() { ticket = nil; snapshot = nil; issue = nil }
}
