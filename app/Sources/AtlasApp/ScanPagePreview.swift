import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

/// A temporary owner-initiated read of a separately selected file, not access to the indexed file.
struct ScanPagePreview: View {
    let explanation: String
    let reviewPages: [Int]
    let readIndexed: (@MainActor (Int, String?) async throws -> IngredientPhoto.PagePreview)?
    let changeReview: (@MainActor (Int, String, Bool) async throws -> Void)?
    @State private var reviewed = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var picking = false
    @State private var pdfPage: Int
    @State private var displayedPage: Int?
    @State private var batchPages: [IngredientPhoto.SuggestedPageBatch.Page] = []
    @State private var language = ""
    @State private var availableLanguages: [String] = []
    @State private var work: Task<Void, Never>?
    @State private var busy = false
    @State private var request = UUID()
    @State private var snapshot: IngredientPhoto.ScanSnapshot?
    @State private var result: IngredientPhoto.PagePreview?
    @State private var selectedLine: Int?
    @State private var notice: String?

    init(explanation: String, reviewPages: [Int],
         readIndexed: (@MainActor (Int, String?) async throws -> IngredientPhoto.PagePreview)? = nil,
         changeReview: (@MainActor (Int, String, Bool) async throws -> Void)? = nil) {
        self.explanation = explanation
        self.reviewPages = reviewPages
        self.readIndexed = readIndexed
        self.changeReview = changeReview
        _pdfPage = State(initialValue: reviewPages.first ?? 1)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            HStack {
                Text("Preview scanned page text").font(.title2).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            Text(explanation)
            if readIndexed == nil {
                Text("Choose a local image or PDF. The selection is separate from the indexed file. Atlas never saves this preview or adds it to search.")
            } else if changeReview == nil {
                Text("Pick a page from the exact PDF Atlas checked, or choose another local copy. Atlas never saves this preview or adds it to search.")
            } else {
                Text("Prepare a private draft from the indexed PDF. It won’t enter normal search or Ask unless you mark it checked. Another local copy is only a preview.")
            }
            if snapshot == nil, let readIndexed, !reviewPages.isEmpty {
                Menu(changeReview == nil ? "Read a page from this indexed PDF" : "Prepare a page for review") {
                    ForEach(reviewPages, id: \.self) { page in
                        Button("Page \(page)") { scanIndexed(page, reader: readIndexed) }
                    }
                }.disabled(busy || scenePhase != .active)
            }
            if let snapshot {
                LabeledContent("Selected copy") { Text(verbatim: snapshot.name) }
                if snapshot.isPDF {
                    if !reviewPages.isEmpty {
                        Menu("Suggested pages from the indexing report") {
                            ForEach(reviewPages, id: \.self) { page in
                                Button("Page \(page)") { pdfPage = page }
                            }
                        }.disabled(busy)
                    }
                    Stepper("PDF page: \(pdfPage)", value: $pdfPage, in: 1...9999).disabled(busy)
                }
            }
            if !availableLanguages.isEmpty {
                Picker("Text language", selection: $language) {
                    Text("Detect automatically").tag("")
                    ForEach(availableLanguages, id: \.self) { tag in
                        Text(Locale.current.localizedString(forIdentifier: tag) ?? tag).tag(tag)
                    }
                }.disabled(busy)
            }

            AdaptiveControlRow {
                Button("Choose JPEG, PNG, HEIC or PDF…") { clear(); picking = true }.disabled(busy)
                if let snapshot {
                    Button(snapshot.isPDF ? "Read selected page" : "Read selected image") { scan(snapshot) }
                        .disabled(busy || scenePhase != .active)
                    let suggested = IngredientPhoto.suggestedPDFPages(reviewPages)
                    if snapshot.isPDF && suggested.count > 1 {
                        Button("Read \(suggested.count) suggested pages") { scanSuggested(snapshot, pages: suggested) }
                            .disabled(busy || scenePhase != .active)
                    }
                    Button("Clear selection", action: clear).disabled(busy)
                }
            }
            if busy {
                HStack {
                    ProgressView("Reading the selected copy…")
                    Button("Stop preview", action: clearResult)
                }
            }
            if batchPages.count > 1 {
                Menu("Choose a scanned page to compare") {
                    ForEach(batchPages) { page in
                        Button("Page \(page.id)") { showBatchPage(page) }
                    }
                }
            }
            if let notice { StateNotice(text: notice) }
            if let result {
                let reviewLines = result.scan.reviewLineNumbers
                let flagged = Set(reviewLines)
                if let displayedPage { Text("PDF page \(displayedPage)").font(.headline) }
                if result.preparedWhileIndexing { Text("Draft prepared on this Mac. Compare it with the original before relying on it.") }
                if result.preparedWhileIndexing, result.scan.lines.count > 0, let changeReview {
                    Text(reviewed ? "You marked this transcript as checked." : "Mark it checked only if it matches the original. Checked text can appear in Atlas answers and Library searches.")
                    Button(reviewed ? "Remove checked mark" : "Mark this transcription checked") {
                        mark(result, using: changeReview)
                    }.disabled(busy || scenePhase != .active)
                }
                Text("Compare the transcription with the original. Select a line to show where it was read. Missing text cannot be marked.")
                if !reviewLines.isEmpty {
                    Text("Double-check lines " + reviewLines.map(String.init).joined(separator: ", ")
                         + ". If they’re unclear in the original, choose a sharper or better-lit copy.")
                }
                AdaptiveControlRow {
                    original(result)
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.xs) {
                            ForEach(Array(result.scan.lines.indices), id: \.self) { index in
                                let line = result.scan.lines[index]
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    Button("Show line \(index + 1) on the page") { selectedLine = index }
                                        .buttonStyle(.borderless)
                                    Text(verbatim: line.text).textSelection(.enabled)
                                    if flagged.contains(index + 1) {
                                        Text("Low recognition confidence").font(.caption)
                                    }
                                }
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(minHeight: 140, maxHeight: 320)
                }
            }
        }
        .padding(Space.lg)
        .frame(width: 700)
        .fileImporter(isPresented: $picking, allowedContentTypes: [.jpeg, .png, .heic, .pdf]) { selection in
            if case .success(let url) = selection { loadSnapshot(url) }
        }
        .task {
            let languages = await Task.detached { IngredientPhoto.availableRecognitionLanguages() }.value
            if !Task.isCancelled { availableLanguages = languages }
        }
        .onDisappear { clear() }
        .onChange(of: pdfPage) { _, _ in clearResult() }
        .onChange(of: language) { _, _ in clearResult() }
        .onChange(of: scenePhase) { _, phase in if phase != .active && !picking { clear() } }
    }

    private func original(_ result: IngredientPhoto.PagePreview) -> some View {
        let ratio = CGFloat(result.image.width) / CGFloat(result.image.height)
        let size = CGSize(width: min(320, 320 * ratio), height: min(320, 320 / ratio))
        return Image(decorative: result.image, scale: 1).resizable()
            .frame(width: size.width, height: size.height)
            .overlay(alignment: .topLeading) {
                if let selectedLine, result.scan.lines.indices.contains(selectedLine),
                   let region = IngredientPhoto.displayRegion(result.scan.lines[selectedLine].region, in: size) {
                    Rectangle().strokeBorder(.orange, lineWidth: 3)
                        .frame(width: region.width, height: region.height)
                        .offset(x: region.minX, y: region.minY)
                        .accessibilityHidden(true)
                }
            }
            .accessibilityLabel(selectedLine.map { "Selected page with line \($0 + 1) highlighted" } ?? "Selected page image")
    }

    private func clear() {
        clearResult()
        snapshot = nil
    }

    private func clearResult() {
        request = UUID()
        work?.cancel()
        work = nil
        busy = false
        result = nil
        batchPages = []
        notice = nil
        displayedPage = nil
        selectedLine = nil
    }

    private func loadSnapshot(_ url: URL) {
        guard scenePhase == .active else { return }
        clear()
        let current = request
        busy = true
        work = Task { @MainActor in
            let worker = Task.detached(priority: .userInitiated) { try IngredientPhoto.ScanSnapshot(url) }
            let opened = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled, request == current, scenePhase == .active else { return }
            busy = false
            work = nil
            switch opened {
            case .success(let file): snapshot = file
            case .failure(let error):
                if case .tooLarge? = error as? IngredientPhoto.Failure { notice = "The file exceeds 10 MB. Try a smaller copy." }
                else { notice = "Atlas couldn’t read a stable copy of this file. Select it again." }
            }
        }
    }

    private func showBatchPage(_ page: IngredientPhoto.SuggestedPageBatch.Page) {
        guard scenePhase == .active, batchPages.contains(where: { $0.id == page.id }) else { return }
        result = page.preview
        displayedPage = page.id
        selectedLine = nil
    }

    private func scanIndexed(_ page: Int, reader: @escaping @MainActor (Int, String?) async throws -> IngredientPhoto.PagePreview) {
        guard !busy, scenePhase == .active, reviewPages.contains(page) else { return }
        clearResult()
        let current = request, selectedLanguage = language.isEmpty ? nil : language
        busy = true
        work = Task { @MainActor in
            do {
                let fresh = try await reader(page, selectedLanguage)
                guard !Task.isCancelled, request == current, scenePhase == .active else { return }
                busy = false
                work = nil
                displayedPage = page
                reviewed = fresh.checkedTranscript
                result = fresh
            } catch {
                guard !Task.isCancelled, request == current, scenePhase == .active else { return }
                busy = false
                work = nil
                notice = "Atlas couldn’t read this exact indexed page under your current access. You can choose a local copy instead."
            }
        }
    }

    private func mark(_ selected: IngredientPhoto.PagePreview,
                      using update: @escaping @MainActor (Int, String, Bool) async throws -> Void) {
        guard !busy, scenePhase == .active, selected.preparedWhileIndexing, let page = displayedPage else { return }
        let current = request, intended = !reviewed
        busy = true
        work = Task { @MainActor in
            defer { if request == current { busy = false; work = nil } }
            do {
                try await update(page, selected.scan.text, intended)
                guard !Task.isCancelled, request == current, scenePhase == .active else { return }
                reviewed = intended
                notice = nil
            } catch {
                guard !Task.isCancelled, request == current, scenePhase == .active else { return }
                notice = "Atlas couldn’t confirm the change. Search again to check the current status."
            }
        }
    }

    private func scanSuggested(_ file: IngredientPhoto.ScanSnapshot, pages: [Int]) {
        guard !busy, scenePhase == .active, file.isPDF else { return }
        clearResult()
        busy = true
        let current = request, selectedLanguage = language.isEmpty ? nil : language
        work = Task { @MainActor in
            let worker = Task.detached(priority: .userInitiated) { try file.readSuggestedPages(pages, language: selectedLanguage) }
            let finished = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled, request == current, scenePhase == .active else { return }
            busy = false
            work = nil
            switch finished {
            case .success(let batch):
                batchPages = batch.pages
                if let first = batch.pages.first { showBatchPage(first) }
                if !batch.unavailable.isEmpty {
                    notice = "Read \(batch.pages.count) of \(pages.count) pages. Couldn’t show pages "
                        + batch.unavailable.map(String.init).joined(separator: ", ") + ". Try those pages one at a time."
                }
            case .failure:
                notice = "Atlas couldn’t read the selected pages. Nothing was imported."
            }
        }
    }

    private func scan(_ file: IngredientPhoto.ScanSnapshot) {
        guard !busy, scenePhase == .active else { return }
        clearResult()
        busy = true
        let number = pdfPage, current = request
        let requestedLanguage = language.isEmpty ? nil : language
        work = Task { @MainActor in
            let worker = Task.detached(priority: .userInitiated) {
                try file.read(page: number, language: requestedLanguage)
            }
            let outcome = await withTaskCancellationHandler {
                await worker.result
            } onCancel: { worker.cancel() }
            guard !Task.isCancelled, request == current, scenePhase == .active else { return }
            busy = false
            work = nil
            switch outcome {
            case .success(let scan):
                displayedPage = file.isPDF ? number : nil
                result = scan
            case .failure(let error):
                switch error as? IngredientPhoto.Failure {
                case .some(.noText): notice = "Atlas found no readable text on this page. Choose a sharper or better-lit copy."
                case .some(.tooMuchText): notice = "Too much text for one preview. Try a smaller crop."
                case .some(.tooLarge): notice = "The file exceeds 10 MB. Try a smaller copy."
                case .some(.missingPage): notice = "This PDF doesn’t contain the selected page number."
                case .some(.languageUnsupported): notice = "This Mac can’t read the selected text language. Try automatic detection or choose a language listed here."
                default: notice = "Atlas couldn’t read the selected file. Try another image or an unlocked PDF."
                }
            }
        }
    }
}
