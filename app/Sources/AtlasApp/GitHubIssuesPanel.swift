import AtlasKit
import SwiftUI

struct GitHubIssuesPanel: View {
    let epoch: UUID
    let read: () async throws -> GitHubIssueReport
    @Environment(\.scenePhase) private var phase
    @State private var expanded = false
    @State private var request: UUID?
    @State private var report: GitHubIssueReport?
    @State private var message: String?

    var body: some View {
        DisclosureGroup("GitHub issues from one repository", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Read-only. Atlas shows at most 30 recently updated issues. Issue text isn’t sent to a model or indexed.")
                    .font(TextStyle.caption)
                Button("Check GitHub issues") { Task { await load() } }.disabled(request != nil || phase != .active)
                if request != nil { ProgressView("Reading issue details…") }
                if let message { StateNotice(text: message) }
                if let report, let repository = report.repository {
                    Text(verbatim: repository).font(.headline)
                    if report.issues.isEmpty { Text("No issues were returned for this repository.") }
                    if report.more { Text("GitHub reports more issues than are shown here.").font(TextStyle.caption) }
                    ForEach(report.issues) { row in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(verbatim: "#\(row.number) · \(row.title)")
                            Text(verbatim: row.state.capitalized + " · updated " + String(row.updatedAt.prefix(10)) + " UTC")
                                .font(TextStyle.caption)
                            if row.titleShortened { Text("Title shortened.").font(TextStyle.caption) }
                        }.accessibilityElement(children: .contain)
                    }
                }
            }
        }
        .onChange(of: epoch) { _, _ in clear() }
        .onChange(of: expanded) { _, open in if !open { clear() } }
        .onChange(of: phase) { _, state in if state != .active { clear() } }
        .onDisappear(perform: clear)
        .task(id: report) {
            guard report != nil else { return }
            do { try await Task.sleep(for: .seconds(60)) } catch { return }
            report = nil
            message = "Read again to check the current issue list."
        }
    }

    private func clear() { request = nil; report = nil; message = nil }

    private func load() async {
        guard expanded, phase == .active, request == nil else { return }
        let id = UUID()
        clear()
        request = id
        defer { if request == id { request = nil } }
        do {
            let current = try await read()
            guard request == id, expanded, phase == .active, !Task.isCancelled else { return }
            if current.state == "available" { report = current }
            else if current.state == "not_connected" { message = "Connect GitHub issues in Connections first." }
            else { message = "GitHub didn’t return a usable list. Check the connection and permissions." }
        } catch {
            if request == id { message = "Atlas couldn’t confirm access to this repository." }
        }
    }
}
