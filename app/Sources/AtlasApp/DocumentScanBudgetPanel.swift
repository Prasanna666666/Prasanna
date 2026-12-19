import AtlasKit
import SwiftUI

struct DocumentScanBudgetPanel: View {
    @ObservedObject var model: AppModel
    let grantID: String
    @State private var budget: DocumentScanBudget?
    @State private var draft = ""
    @State private var busy = false
    @State private var error: String?

    private var requested: Int? {
        guard let budget, let value = Int(draft.trimmingCharacters(in: .whitespacesAndNewlines)),
              (budget.minimum...budget.maximum).contains(value), value != budget.limit else { return nil }
        return value
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Documents scan limit").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            if let budget {
                Text("Atlas looks at up to \(budget.limit.formatted()) files per scan. Folders with more than \(budget.directoryMaximum.formatted()) entries aren’t fully listed.")
                TextField("Files per scan", text: $draft).disabled(busy)
                Text("Enter \(budget.minimum.formatted()) to \(budget.maximum.formatted()). Changing this setting doesn’t change your files.").font(.caption)
                Button("Apply scan limit") {
                    guard let requested, !busy else { return }
                    Task { await load(requested) }
                }.disabled(busy || requested == nil)
                if budget.refreshPending { Text("Documents coverage is still being checked.").font(.caption) }
            }
            if busy { ProgressView("Checking the scan limit…") }
            if let error {
                StateNotice(text: error)
                Button("Reload scan limit") { Task { await load(nil) } }.disabled(busy)
            }
        }
        .task(id: grantID) { await load(nil) }
    }

    private func load(_ amount: Int?) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let result = try await model.documentScanBudget(expectedGrant: grantID, limit: amount)
            guard !Task.isCancelled, model.documentScanGrantID == grantID else { return }
            budget = result
            draft = String(result.limit)
            if amount != nil { await model.refreshIndexProgress() }
        } catch {
            guard !Task.isCancelled, model.documentScanGrantID == grantID else { return }
            budget = nil
            self.error = "Atlas couldn’t confirm the Documents scan limit."
        }
    }
}
