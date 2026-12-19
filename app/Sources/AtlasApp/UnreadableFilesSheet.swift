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

    private var grantIDs: [String] {
        model.grants.compactMap { $0["grant_id"] as? String }.sorted()
    }

    var body: some View {
        sheetContents
            .padding(Space.lg)
            .frame(minWidth: 420, idealWidth: 530, minHeight: 220, idealHeight: 430)
            .task(id: selectedSource) {
                filter = nil
                await model.loadUnreadableFiles(source: selectedSource)
            }
            .sheet(item: $previewFile) { file in scanPreview(file) }
            .onChange(of: pageableSources) { _, available in
                if let selectedSource, !available.contains(selectedSource) { self.selectedSource = nil }
            }
            .onChange(of: grantIDs) { _, _ in previewFile = nil }
            .onChange(of: scannableIDs) { _, ids in
                if let file = previewFile, !ids.contains(file.id) { previewFile = nil }
            }
    }

    private var sheetContents: some View {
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
                listingRows(listing)
                if let page = listing.page, page.total > 0 {
                    pageControls(page, count: listing.files.count)
                } else if listing.truncated {
                    Text("Showing recent items only. Pick Documents or Mail to browse the rest.")
                }
            case .loading: ProgressView("Loading files…")
            default:
                if let notice = model.unreadableFiles.notice { StateNotice(text: notice) }
            }
            Button("Refresh") { Task { await model.loadUnreadableFiles(source: selectedSource) } }
        }
    }

    private func scanPreview(_ file: UnreadableFileRow) -> some View {
        let readIndexed: (@MainActor (Int, String?) async throws -> IngredientPhoto.PagePreview)?
        let changeReview: (@MainActor (Int, String, Bool) async throws -> Void)?
        if file.scanVersion != nil {
            readIndexed = { page, language in
                try await model.readIndexedPDFPage(file, page: page, language: language)
            }
        } else {
            readIndexed = nil
        }
        if model.canSearchDocumentOCRDrafts && file.scanVersion != nil {
            changeReview = { page, text, reviewed in
                try await model.changeDocumentOCRReview(file, page: page, text: text, reviewed: reviewed)
            }
        } else {
            changeReview = nil
        }
        return ScanPagePreview(explanation: file.explanation, reviewPages: file.reviewPages, readIndexed: readIndexed,
                               changeReview: changeReview)
            .atlasForegroundPrivacy(always: true)
    }

    @ViewBuilder private func listingRows(_ listing: UnreadableFileList) -> some View {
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
                    ForEach(visible) { file in fileRow(file) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private func fileRow(_ file: UnreadableFileRow) -> some View {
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
                Text(verbatim: location.text).textSelection(.enabled)
            }
        }
    }

    @ViewBuilder private func pageControls(_ page: UnreadableFileList.Page, count: Int) -> some View {
        let start = page.offset + 1
        let end = page.offset + count
        Text("Showing \(start)–\(end) of \(page.total) unreadable items.")
            .font(.caption).accessibilityAddTraits(.isHeader)
        HStack {
            if let previous = page.previous {
                Button("Previous unreadable items") { Task { await model.loadUnreadableFiles(source: page.source, cursor: previous) } }
            }
            if let next = page.next {
                Button("Next unreadable items") { Task { await model.loadUnreadableFiles(source: page.source, cursor: next) } }
            }
        }
    }

}
