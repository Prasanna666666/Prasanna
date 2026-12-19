import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

/// A separate offline review, never a network client. Imported text is always inert.
struct XArchivePanel: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.locale) private var locale
    @Environment(\.scenePhase) private var phase
    @State private var choosing = false
    @State private var preview: XArchivePreview?
    @State private var draft = ""
    @State private var notice: String?
    @State private var ticket = UUID()
    @State private var reading: Task<Void, Never>?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "X posts", subtitle: "Review your own exported posts privately. This is not a live feed.")
            Text("Atlas does not sign in, fetch a timeline, use a paid API or open archive HTML. Choose only posts data from the same extracted archive. Atlas can’t verify account ownership. Up to five files, 2 MB each and 8 MB total. No direct messages are read.")
                .font(.caption)
            AdaptiveControlRow {
                Button("Choose X posts files…") { clear(); choosing = true }.disabled(reading != nil)
                Button("Clear preview", action: clear).disabled(preview == nil && reading == nil)
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if reading != nil { ProgressView("Opening the selected local posts files…") }
            if let notice { StateNotice(text: notice, style: .warning) }
            if let preview { postList(preview) }
        }.padding(Space.xl).frame(minWidth: 450, maxWidth: 600, minHeight: 420)
            .fileImporter(isPresented: $choosing, allowedContentTypes: [.json, .data], allowsMultipleSelection: true) { selection in
                if case .success(let files) = selection { load(files) }
            }
            .onChange(of: phase) { _, value in if value != .active && !choosing { clear() } }
            .onDisappear(perform: clear)
    }

    private func postList(_ items: XArchivePreview) -> some View {
        let rows = items.matching(draft, locale: locale)
        return VStack(alignment: .leading, spacing: Space.sm) {
            TextField("Filter these posts", text: $draft)
            if draft.unicodeScalars.count > 150 { Text("Use up to 150 characters to filter.").font(.caption) }
            Text("Showing \(min(rows.count, XArchivePreview.visibleLimit)) of \(rows.count) matches from \(items.posts.count) supported posts. \(items.omitted) entries were not shown.")
                .font(.caption)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: Space.md) {
                    ForEach(rows.prefix(XArchivePreview.visibleLimit)) { post in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(post.date.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                            Text(verbatim: post.text).textSelection(.enabled)
                        }
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private func clear() {
        reading?.cancel(); reading = nil; ticket = UUID()
        preview = nil; draft = ""; notice = nil
    }

    private func load(_ files: [URL]) {
        guard phase == .active else { return }
        clear()
        let current = ticket
        reading = Task { @MainActor in
            let worker = Task.detached { try XArchivePreview.readParts(files) }
            let result = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled, ticket == current, phase == .active else { return }
            reading = nil
            switch result {
            case .success(let items): preview = items
            case .failure: notice = "Atlas couldn’t read this selection. Choose up to five posts files from the same archive, within the displayed size limits."
            }
        }
    }
}
