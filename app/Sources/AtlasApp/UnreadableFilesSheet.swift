import AtlasKit
import SwiftUI

struct UnreadableFilesSheet: View {
    @ObservedObject var model: AppModel
    var sources: Set<String>? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var retrying = false
    @State private var retryMessage: String?
    @State private var previewFile: UnreadableFileRow?
    @State private var filter: UnreadableCategory?
    @State private var selectedSource: String?

    private var pageableSources: [String] {
        ["documents", "mail"].filter { model.scope.contains($0) && (sources?.contains($0) ?? true) }
    }

    private var scannableIDs: Set<String> {
        guard case .loaded(let listing) = model.unreadableFiles else { return [] }
        return Set(listing.files.filter { $0.canPreviewPageImage && (sources?.contains($0.sourceType) ?? true) }.map(\.id))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            HStack {
                Text("Files and messages Atlas could not read").font(.title2).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if let retryMessage { StateNotice(text: retryMessage) }
            if !pageableSources.isEmpty {
                Picker("Source", selection: $selectedSource) {
                    Text("Recent across sources").tag(String?.none)
                    ForEach(pageableSources, id: \.self) { source in Text(SourceNames.title(source)).tag(Optional(source)) }
                }
            }
            switch model.unreadableFiles {
            case .loaded(let listing):
                let selected = listing.files.filter { sources?.contains($0.sourceType) ?? true }
                if selected.isEmpty {
                    Text("No unreadable items are listed for these sources. Check indexing status for coverage.")
                } else {
                    Picker("Reason", selection: $filter) {
                        Text("All reasons").tag(UnreadableCategory?.none)
                        ForEach(UnreadableCategory.allCases, id: \.self) { Text($0.rawValue).tag(Optional($0)) }
                    }
                    let visible = selected.filter { filter == nil || $0.category == filter }
                    if visible.isEmpty { Text("No matches on this page.") }
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: Space.md) {
                            ForEach(visible) { file in
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    Text(file.explanation)
                                    if file.identifiable {
                                        Button("Identify file") { Task { await model.identifyUnreadableFile(file) } }
                                            .accessibilityLabel("Identify file. \(file.explanation)")
                                    }
                                    if file.canPreviewPageImage {
                                        Button("Preview text from a PDF or image…") { previewFile = file }
                                    }
                                    if file.retryable {
                                        Button("Retry indexing") {
                                            retrying = true
                                            Task {
                                                retryMessage = await model.retryUnreadableFile(file)
                                                retrying = false
                                            }
                                        }.disabled(retrying)
                                    }
                                    if let location = model.unreadableLocation, location.id == file.id {
                                        Text(location.text).textSelection(.enabled)
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                if let page = listing.page, page.total > 0 {
                    Text("Showing \(page.offset + 1)–\(page.offset + listing.files.count) of \(page.total) unreadable items.")
                        .font(.caption).accessibilityAddTraits(.isHeader)
                    HStack {
                        if let previous = page.previous {
                            Button("Previous unreadable items") { Task { await model.loadUnreadableFiles(source: page.source, cursor: previous) } }
                        }
                        if let next = page.next {
                            Button("Next unreadable items") { Task { await model.loadUnreadableFiles(source: page.source, cursor: next) } }
                        }
                    }
                } else if listing.truncated {
                    Text("Showing recent items only. Pick Documents or Mail to browse the rest.")
                }
            case .loading: ProgressView("Loading files…")
            default:
                if let notice = model.unreadableFiles.notice { StateNotice(text: notice) }
            }
            Button("Refresh") { Task { await model.loadUnreadableFiles(source: selectedSource) } }
        }
        .padding(Space.lg)
        .frame(minWidth: 420, idealWidth: 530, minHeight: 220, idealHeight: 430)
        .task(id: selectedSource) {
            filter = nil
            await model.loadUnreadableFiles(source: selectedSource)
        }
        .sheet(item: $previewFile) { file in
            ScanPagePreview(explanation: file.explanation, reviewPages: file.reviewPages, readIndexed: file.scanVersion == nil ? nil : { page, language in
                try await model.readIndexedPDFPage(file, page: page, language: language)
            }, changeReview: model.canSearchDocumentOCRDrafts && file.scanVersion != nil ? { page, text, reviewed in
                try await model.changeDocumentOCRReview(file, page: page, text: text, reviewed: reviewed)
            } : nil).atlasForegroundPrivacy(always: true)
        }
        .onChange(of: pageableSources) {
            if let selectedSource, !pageableSources.contains(selectedSource) { self.selectedSource = nil }
        }
        .onChange(of: model.grants.compactMap { $0["grant_id"] as? String }.sorted()) { previewFile = nil }
        .onChange(of: scannableIDs) {
            if let file = previewFile, !scannableIDs.contains(file.id) { previewFile = nil }
        }
    }
}
