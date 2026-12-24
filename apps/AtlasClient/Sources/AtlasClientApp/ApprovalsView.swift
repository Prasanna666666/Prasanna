import AtlasRemoteKit
import SwiftUI

struct ApprovalsView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        List {
            if !model.isOwner {
                Text("Approvals are given on the home Mac. A paired device is not allowed to approve.")
            } else {
                Section("Waiting") {
                    ForEach(model.pending) { row in
                        Button(row.title) { Task { await model.openReview(row.id) } }
                    }
                }
                if let review = model.review {
                    Section(review.title) {
                        ForEach(Array(review.rows.enumerated()), id: \.offset) { item in
                            LabeledContent(item.element.label, value: item.element.value)
                        }
                        Text(review.consequence).bold()
                        Button("Approve exactly this") { Task { await model.decide(approve: true) } }
                        Button("Decline", role: .destructive) { Task { await model.decide(approve: false) } }
                    }
                }
                Section("Earlier decisions") { RowList(rows: model.decisions) }
            }
        }
        .task(id: model.link) { if model.link == .connected { await model.loadApprovals() } }
    }
}
