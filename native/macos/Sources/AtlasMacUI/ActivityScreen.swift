import AtlasMacClient
import SwiftUI

/// Activity: decisions waiting for the owner, then active and recent tasks. Each approval shows the exact request before any decision.
@MainActor
struct ActivityScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Activity", context: "Decisions waiting for you, and your tasks and their outcomes.")
                content
            }
        }
        .task { await model.refreshApprovals(); await model.refreshHistory() }
        .sheet(item: $model.approvalReview) { review in
            ApprovalSheet(model: model, review: review)
        }
    }

    @ViewBuilder private var content: some View {
        let decisions = model.approvals?.items ?? []
        let tasks = model.history?.items ?? []
        if decisions.isEmpty && tasks.isEmpty {
            QuietLine(text: "Nothing is waiting. Ask Atlas something on Home and it appears here.")
        } else {
            VStack(alignment: .leading, spacing: 36) {
                if !decisions.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        Text("Waiting for you").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .padding(.bottom, 8)
                        ForEach(decisions) { entry in
                            HairlineRule()
                            HStack(spacing: 16) {
                                Text(display(entry.action)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                Spacer()
                                Button("Review") { Task { await model.openApproval(entry) } }
                                    .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                                    .disabled(model.reviewBusy)
                            }
                            .padding(.vertical, 14)
                        }
                        HairlineRule()
                    }
                }
                if !tasks.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        Text("Tasks").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .padding(.bottom, 8)
                        ForEach(tasks) { entry in
                            HairlineRule()
                            Button { Task { await model.openHistory(entry) } } label: {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(entry.question).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).lineLimit(2)
                                    Text(entry.state.lifecycleLabel).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 14)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                        HairlineRule()
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        }
    }
}

/// The exact request the owner is asked to decide. Nothing runs from this sheet beyond the recorded decision.
@MainActor
private struct ApprovalSheet: View {
    @ObservedObject var model: WorkspaceModel
    let review: ApprovalReview

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            Text(display(review.action)).font(AtlasStyle.display(26)).foregroundStyle(AtlasStyle.text)
            Text("Expires \(review.expiresAt)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            Text(review.responseText).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 20) {
                Button("Not now") { model.approvalReview = nil }
                    .buttonStyle(.plain).foregroundStyle(AtlasStyle.muted)
                Spacer()
                Button("Decline") { Task { await model.decideApproval(.decline) } }
                    .buttonStyle(.plain).foregroundStyle(AtlasStyle.text)
                    .disabled(model.reviewBusy)
                Button("Approve exactly this") { Task { await model.decideApproval(.approve) } }
                    .buttonStyle(.plain).font(AtlasStyle.body.weight(.semibold)).foregroundStyle(AtlasStyle.accent)
                    .disabled(model.reviewBusy)
            }
        }
        .padding(32).frame(minWidth: 520, minHeight: 320, alignment: .topLeading)
        .background(AtlasStyle.canvas)
    }
}
