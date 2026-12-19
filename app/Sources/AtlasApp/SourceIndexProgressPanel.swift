import AtlasKit
import SwiftUI

struct SourceIndexProgressPanel: View {
    @ObservedObject var model: AppModel
    let visibleSources: [String]
    @State private var opened = false

    var body: some View {
        DisclosureGroup("Indexing progress", isExpanded: $opened) {
            VStack(alignment: .leading, spacing: Space.sm) {
                if let notice = model.indexProgressNotice { StateNotice(text: notice) }
                let rows = model.indexProgress.filter { visibleSources.contains($0.id) }
                if rows.isEmpty && !model.readingIndexProgress && model.indexProgressNotice == nil {
                    Text("No indexing totals for these sources yet.")
                }
                ForEach(rows) { row in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Text(SourceNames.title(row.id)).font(.headline)
                        Text(row.line)
                        if let newest = row.newest { Text("Newest read: " + newest.formatted()).font(.caption) }
                    }.accessibilityElement(children: .combine)
                }
                if model.readingIndexProgress { ProgressView("Checking the index…") }
                Button("Refresh indexing progress") { Task { await model.refreshIndexProgress() } }
                    .disabled(model.readingIndexProgress)
                Text("You can keep using Atlas while sources are read. Only indexed items can appear in searches.").font(.caption)
            }
        }
        .task(id: opened) { if opened { await model.refreshIndexProgress() } }
    }
}
