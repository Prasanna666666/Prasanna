import AtlasKit
import SwiftUI

/// The search box exists only inside the private preview. No query or result leaves this view.
struct AttachmentPreviewFindView: View {
    let text: String
    let truncated: Bool
    @Environment(\.scenePhase) private var phase
    @State private var query = ""

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            TextField("Find in this preview", text: $query)
                .textFieldStyle(.roundedBorder)
                .disabled(phase != .active)
            switch AttachmentPreviewFind.find(query, in: text) {
            case .noQuery:
                preview(text)
            case .queryTooLong:
                Text("Search with 120 characters or fewer.").font(.caption)
            case .previewTooLong:
                preview(text)
            case .matches(let snippets, let more):
                if snippets.isEmpty {
                    Text("No matching text in this preview.").font(.caption)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.sm) {
                            ForEach(snippets.indices, id: \.self) { position in
                                Text(verbatim: snippets[position]).textSelection(.enabled)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 240)
                    if more { Text("Only the first 20 matching lines are shown.").font(.caption) }
                }
            }
            if truncated { Text("Search and preview cover only the beginning of this attachment.").font(.caption) }
        }
        .onChange(of: phase) { _, state in if state != .active { query = "" } }
        .onChange(of: text) { _, _ in query = "" }
        .onDisappear { query = "" }
    }

    private func preview(_ value: String) -> some View {
        ScrollView {
            Text(verbatim: value).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }.frame(maxHeight: 240)
    }
}

/// Local-only filtering of one recognised page or image. Neither the query nor the scan enters Ask or the index.
struct AttachmentScanFindView: View {
    let scan: IngredientPhoto.Scan
    let page: Int?
    @Environment(\.scenePhase) private var phase
    @State private var query = ""

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(page.map { "Recognised text · PDF page \($0)" } ?? "Recognised text · selected image").font(.headline)
            Text("Search covers only this scan, and the recognition can be wrong.").font(.caption)
            TextField("Find in this scan", text: $query).disabled(phase != .active)
            switch AttachmentPreviewFind.scanLineMatches(query, lines: scan.lines.map(\.text)) {
            case .noQuery:
                rows(Array(scan.lines.indices))
            case .queryTooLong:
                Text("Search with 120 characters or fewer.").font(.caption)
            case .previewTooLong:
                Text("This scan is too large to search here.").font(.caption)
                rows(Array(scan.lines.indices))
            case .matches(let found, let more):
                if found.isEmpty { Text("No matching text in this scan.").font(.caption) }
                else { rows(found) }
                if more { Text("Only the first 20 matching lines are shown.").font(.caption) }
            }
        }
        .onChange(of: phase) { _, state in if state != .active { query = "" } }
        .onDisappear { query = "" }
    }

    private func rows(_ positions: [Int]) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: Space.xs) {
                ForEach(positions, id: \.self) { position in
                    let line = scan.lines[position]
                    Text(verbatim: line.text).textSelection(.enabled)
                    if line.confidence < 0.5 { Text("Low recognition confidence").font(.caption) }
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }.frame(maxHeight: 190)
    }
}
