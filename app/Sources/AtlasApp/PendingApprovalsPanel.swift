import AtlasKit
import SwiftUI

struct PendingApprovalsPanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var page: PendingApprovalPage?
    @State private var error: String?
    @State private var reviewing = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                Text("Waiting for your decision").font(.headline)
                Spacer()
                Button("Refresh approvals") { Task { await load() } }.disabled(reviewing)
            }
            if let error { StateNotice(text: error, style: .warning) }
            if scenePhase == .active, let page {
                TimelineView(.periodic(from: .now, by: 1)) { tick in
                    let current = page.items.filter { $0.expiresAt > tick.date }
                    if current.isEmpty { Text("No current approvals.") }
                    ForEach(current) { entry in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(verbatim: entry.title)
                                Text("Expires at " + entry.expiresAt.formatted(date: .omitted, time: .shortened)).font(.caption)
                            }
                            Spacer()
                            Button("Review…") { Task { await review(entry) } }
                                .accessibilityLabel("Review " + entry.title)
                                .disabled(reviewing || model.approval != nil)
                        }
                    }
                }
                if page.truncated { Text("More approvals exist. Refresh after reviewing the earliest ones.").font(.caption) }
            }
        }
        .task(id: model.approval?.summary.approvalID) { if model.approval == nil { await load() } }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await load() } } else { page = nil; error = nil }
        }
        .onDisappear { page = nil; error = nil }
    }

    private func load() async {
        guard scenePhase == .active, model.approval == nil else { return }
        do {
            let found = try await model.readPendingApprovals()
            guard scenePhase == .active, !Task.isCancelled else { return }
            page = found; error = nil
        } catch {
            guard scenePhase == .active, !Task.isCancelled else { return }
            page = nil; self.error = "Atlas couldn’t confirm pending approvals."
        }
    }

    private func review(_ entry: PendingApprovalPage.Entry) async {
        guard !reviewing, scenePhase == .active else { return }
        reviewing = true
        let opened = await model.reopenPendingApproval(entry)
        reviewing = false
        if !opened, scenePhase == .active {
            await load()
            error = "That approval changed or expired. No action was taken."
        }
    }
}
