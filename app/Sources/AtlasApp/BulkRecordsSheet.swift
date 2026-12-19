import AtlasKit
import SwiftUI

struct BulkRecordsSheet: View {
    @ObservedObject var model: AppModel
    let domain: OwnDomain
    let rows: [OwnRecord]
    @Environment(\.dismiss) private var dismiss
    @State private var selected: Set<String> = []
    @State private var kind: BulkKind = .rename
    @State private var find = ""
    @State private var replacement = ""
    @State private var organiseField = "location"
    @State private var organiseValue = ""
    @State private var preview: BulkPreview?
    @State private var busy = false
    @State private var submitted = false
    @State private var message: String?
    @State private var failedIDs: [String] = []

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            Text("Change multiple records").font(.title2).accessibilityAddTraits(.isHeader)
            if let message { StateNotice(text: message) }
            if !failedIDs.isEmpty {
                ForEach(rows.filter { failedIDs.contains($0.id) }) { row in Text("Unchanged: \(row.title)") }
            }
            if let preview { previewContent(preview) }
            else if !submitted { selectionContent }
            HStack {
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction).disabled(busy)
                Spacer()
                if let preview {
                    Button("Edit selection") { self.preview = nil }.disabled(busy)
                    Button(preview.confirmTitle) { Task { await execute(preview) } }.disabled(busy || !preview.canConfirm)
                } else if !submitted {
                    Button("Preview changes") { Task { await loadPreview() } }.disabled(busy || !canPreview)
                }
            }
        }
        .padding(Space.xl)
        .frame(minWidth: 450, idealWidth: 550, minHeight: 350)
        .interactiveDismissDisabled(busy)
    }

    private var canPreview: Bool {
        guard !selected.isEmpty, selected.count <= 200 else { return false }
        switch kind {
        case .rename: return !find.isEmpty && find.count <= 200 && replacement.count <= 200
        case .archive: return true
        case .setField: return domain == .inventory && organiseValue.unicodeScalars.count <= 200
        }
    }

    private var selectionContent: some View {
        Group {
            Picker("Change", selection: $kind) {
                Text("Rename").tag(BulkKind.rename)
                Text("Archive").tag(BulkKind.archive)
                if domain == .inventory { Text("Organise inventory").tag(BulkKind.setField) }
            }
            if kind == .rename {
                TextField("Find in titles", text: $find).textFieldStyle(.roundedBorder)
                TextField("Replace with", text: $replacement).textFieldStyle(.roundedBorder)
            }
            if kind == .setField {
                Picker("Field", selection: $organiseField) {
                    Text("Location").tag("location")
                    Text("Category").tag("category")
                }
                TextField("New value (blank clears it)", text: $organiseValue).textFieldStyle(.roundedBorder)
            }
            Text("\(selected.count) selected")
            if selected.count > 200 { StateNotice(text: "Choose 200 records or fewer.") }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: Space.sm) {
                    ForEach(rows) { row in
                        Toggle(row.title, isOn: Binding(get: { selected.contains(row.id) }, set: { chosen in
                            if chosen { selected.insert(row.id) } else { selected.remove(row.id) }
                        }))
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .disabled(busy)
    }

    private func previewContent(_ preview: BulkPreview) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(preview.confirmTitle).font(.headline)
            if preview.kind == .setField, let field = preview.field {
                Text("Set " + field + " for the listed inventory items.").font(TextStyle.caption)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: Space.sm) {
                    ForEach(preview.items) { item in
                        VStack(alignment: .leading) {
                            if preview.kind == .setField { Text(item.title).font(.headline) }
                            Text(item.line)
                        }
                    }
                    ForEach(Array(preview.leftAlone.enumerated()), id: \.offset) { _, item in
                        Text("\(rows.first { $0.id == item.id }?.title ?? "Selected record"): \(item.reason)")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private func loadPreview() async {
        guard !busy, canPreview else { return }
        busy = true
        message = nil
        defer { busy = false }
        let change: [String: String]
        switch kind {
        case .rename: change = ["find": find, "replace": replacement]
        case .archive: change = [:]
        case .setField:
            change = ["field": organiseField, "value": organiseValue.split(whereSeparator: \.isWhitespace).joined(separator: " ")]
        }
        do { preview = try await model.previewBulk(domain, kind: kind, selected: selected, change: change) }
        catch { message = (error as? AtlasError)?.message ?? "Atlas could not prepare a preview." }
    }

    private func execute(_ shown: BulkPreview) async {
        guard !busy, preview == shown, shown.canConfirm else { return }
        busy = true
        submitted = true
        preview = nil
        defer { busy = false }
        do {
            let result = try await model.executeBulk(shown)
            message = result.text
            failedIDs = result.failedIDs
        } catch { message = "Atlas could not confirm what changed. Check the records before trying again." }
    }
}
