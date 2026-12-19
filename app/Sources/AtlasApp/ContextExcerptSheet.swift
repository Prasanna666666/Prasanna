import AppKit
import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct ContextExcerptSheet: View {
    private struct Original: Sendable {
        let url: URL
        let folder: URL?
        let root: SpotlightFileLookup.RootIdentity?
        let version: SelectedFileSnapshot.Version
        let fingerprint: String
        let budget: Int

        func unchanged() async -> Bool {
            let scoped = folder?.startAccessingSecurityScopedResource() ?? false
            defer { if scoped { folder?.stopAccessingSecurityScopedResource() } }
            guard folder.map({ root?.matches($0) == true }) ?? true,
                  let checked = await SpotlightFileLookup.checkedFile(url, under: folder),
                  let snapshot = try? SelectedFileSnapshot.readVersioned(checked, maxBytes: budget),
                  snapshot.version == version else { return false }
            return (folder.map { root?.matches($0) == true } ?? true) && AttachmentPreviewWorker.digest(snapshot.data) == fingerprint
        }
    }

    private struct SelectedText: Sendable {
        let text: String
        let partial: Bool
        let original: Original
    }

    private enum FileRead: Sendable {
        case text(SelectedText), unavailable, binaryNeedsExcerpt
    }

    private static let plainSuffixes: Set<String> = ["txt", "md", "log", "csv", "tsv"]
    private static let plainFileTypes: [UTType] = [.plainText, .commaSeparatedText, .tabSeparatedText]
        + ["md", "log"].compactMap { UTType(filenameExtension: $0) }
    private static let fileTypes: [UTType] = plainFileTypes + [.pdf]
        + ["eml", "docx", "odt", "ods", "odp", "xlsx", "pptx"].compactMap { UTType(filenameExtension: $0) }

    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var rejectedSelection = false
    @State private var draft = ""
    @State private var question = ""
    @State private var quotes: [String] = []
    @State private var joinedEvidence: PickedDomainEvidence?
    @State private var joinedGrant: String?
    @State private var joinedQuestion: String?
    @State private var joinRevision = UUID()
    @State private var literalRows: [ContextExcerpt.Highlight] = []
    @State private var highlights: [ContextExcerpt.Highlight] = []
    @State private var choosesFile = false
    @State private var textExportOnly = false
    @State private var offersTextExport = false
    @State private var choosesFolder = false
    @State private var previewsScannedPage = false
    @State private var folder: URL?
    @State private var folderIdentity: SpotlightFileLookup.RootIdentity?
    @State private var words = ""
    @State private var matches: [URL] = []
    @State private var notice: String?
    @State private var fileLabel: String?
    @State private var exactReadText: String?
    @State private var original: Original?
    @State private var action: UUID?
    @State private var running: Task<Void, Never>?

    init(model: AppModel, initialQuestion: String = "") {
        self.model = model
        _question = State(initialValue: ContextExcerpt.reviewQuestion(initialQuestion) ?? "")
    }

    private var tooLarge: Bool { draft.utf8.count > ContextExcerpt.byteLimit }
    private var hasExactReviewedFile: Bool {
        guard original != nil, let exactReadText else { return false }
        return exactReadText.utf8.elementsEqual(draft.utf8)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Read a file or selected text", subtitle: "Pick one document, find it with Spotlight, or paste an excerpt. Atlas doesn’t scan your folder.")
            filePickerControls
            Text("Review the text before you continue. Nothing is sent or saved in Ask history.")
                .font(TextStyle.caption)
            TextEditor(text: $draft)
                .frame(minHeight: 140)
                .accessibilityLabel("Text to review")
                .onChange(of: draft) { _, newText in
                    highlights = []
                    quotes = []
                    invalidateJoinedEvidence()
                    literalRows = []
                    if fileLabel != nil, exactReadText?.utf8.elementsEqual(newText.utf8) != true {
                        fileLabel = nil; exactReadText = nil; original = nil
                        notice = "Edited excerpt. Atlas no longer treats it as an exact copy of the file."
                    }
                }
            Text("Drop one text selection here")
                .frame(maxWidth: .infinity, minHeight: 40)
                .background(Color.secondary.opacity(0.10), in: RoundedRectangle(cornerRadius: Radius.medium))
                .dropDestination(for: String.self) { items, _ in
                    guard scenePhase == .active else { return false }
                    guard let text = ContextExcerpt.acceptSelection(items) else {
                        rejectedSelection = true
                        return false
                    }
                    guard draft.isEmpty else {
                        rejectedSelection = true
                        return false
                    }
                    highlights = []
                    rejectedSelection = false
                    draft = text
                    return true
                }
            if rejectedSelection {
                StateNotice(text: "Clear the draft first, then drop one plain-text selection of up to 12 KB.", style: .warning)
            }
            if tooLarge {
                StateNotice(text: "Use a shorter excerpt (up to 12 KB).", style: .warning)
            }
            HStack {
                Button("Summarise reviewed text") { summarise() }
                    .disabled(running != nil || scenePhase != .active || tooLarge || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Button("Clear") { clear() }.disabled(draft.isEmpty)
                Spacer()
                Button("Done") { clear(); dismiss() }
            }
            if !draft.isEmpty {
                HStack {
                    TextField("Ask about the reviewed text", text: $question)
                        .onChange(of: question) { _, _ in quotes = []; literalRows = []; invalidateJoinedEvidence() }
                    Button("Find evidence") { findEvidence() }
                        .disabled(tooLarge || running != nil || scenePhase != .active || ContextExcerpt.reviewQuestion(question) == nil)
                    Button("Find exact words") { findLiteral() }
                        .disabled(tooLarge || running != nil || scenePhase != .active || ContextExcerpt.reviewQuestion(question) == nil)
                        .accessibilityHint("Finds the entered phrase in the preview without a model.")
                }
                if hasExactReviewedFile {
                    Button("Reveal original in Finder") { revealOriginal() }
                        .disabled(running != nil || scenePhase != .active || !model.privateSnapshotsAvailable)
                        .accessibilityHint("Selects this file in Finder without opening it.")
                    reviewedDomainControls
                    if scenePhase == .active, let joinedEvidence, let joinedGrant,
                       joinedQuestion?.utf8.elementsEqual(question.utf8) == true,
                       model.pickedDomainGrant(joinedEvidence.domain) == joinedGrant {
                        domainEvidencePanel(joinedEvidence)
                    }
                }
                if !literalRows.isEmpty {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.sm) {
                            Text("First matching preview lines (up to six). No model used.").font(TextStyle.caption)
                            if let fileLabel { Text(verbatim: fileLabel).font(TextStyle.caption).foregroundStyle(.secondary) }
                            ForEach(literalRows) { hit in
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    Text("Preview line \(hit.line)").font(TextStyle.caption)
                                    Text(verbatim: hit.text).textSelection(.enabled)
                                }.accessibilityElement(children: .combine)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 180)
                }
                if !quotes.isEmpty {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.sm) {
                            Text("Exact quotes from the reviewed text only.").font(TextStyle.caption)
                            if let fileLabel { Text(verbatim: fileLabel).font(TextStyle.caption).foregroundStyle(.secondary) }
                            ForEach(Array(quotes.enumerated()), id: \.offset) { _, quote in
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    if let line = ContextExcerpt.uniqueQuoteLine(quote, in: draft) {
                                        Text("Preview line \(line)").font(TextStyle.caption).foregroundStyle(.secondary)
                                    }
                                    Text(verbatim: quote).textSelection(.enabled)
                                }
                                .accessibilityElement(children: .combine)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 180)
                }
            }
            if !highlights.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        if let fileLabel { Text(verbatim: fileLabel).font(TextStyle.caption) }
                        Text("Extractive summary from the reviewed text, not a fact check.").font(TextStyle.caption)
                        ForEach(highlights) { item in
                            VStack(alignment: .leading, spacing: Space.xs) {
                                Text("Line \(item.line)\(item.shortened ? " (excerpt)" : "")").font(TextStyle.caption)
                                Text(item.text).textSelection(.enabled)
                            }.accessibilityElement(children: .combine)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 240)
            }
        }
        .padding(Space.xl)
        .frame(minWidth: 470, idealWidth: 575)
        .fileImporter(isPresented: $choosesFile, allowedContentTypes: textExportOnly ? Self.plainFileTypes : Self.fileTypes) { selection in
            if case .success(let file) = selection { openTextFile(file, plainTextOnly: textExportOnly) }
        }
        .fileImporter(isPresented: $choosesFolder, allowedContentTypes: [.folder]) { selection in
            clearLookup()
            if case .success(let picked) = selection, scenePhase == .active {
                folder = nil; folderIdentity = nil
                guard let identity = SpotlightFileLookup.pin(picked) else {
                    notice = "Choose an available folder on this Mac."
                    return
                }
                folder = picked; folderIdentity = identity
            }
        }
        .sheet(isPresented: $previewsScannedPage) {
            ScanPagePreview(explanation: "Read a selected page from a PDF or image without adding it to a library.", reviewPages: [])
                .atlasForegroundPrivacy(always: true)
        }
        .onDisappear { clear() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onChange(of: model.privateSnapshotEpoch) { _, _ in clear() }
        .onChange(of: model.privateSnapshotsAvailable) { _, available in
            if !available { clear() }
        }
    }

    private var reviewedDomainControls: some View {
        let enabled = PickedDomain.allCases.filter { model.pickedDomainGrant($0) != nil }
        return Group {
            if !enabled.isEmpty {
                Menu("Compare with private records…") {
                    ForEach(enabled) { domain in
                        Button("Ask with " + domain.title) { compareWithDomain(domain) }
                    }
                }
                .disabled(running != nil || scenePhase != .active || tooLarge || ContextExcerpt.reviewQuestion(question) == nil)
                .accessibilityHint("Checks the reviewed file and one selected source on this Mac. Nothing is saved.")
            }
        }
    }

    private func domainEvidencePanel(_ evidence: PickedDomainEvidence) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Exact quotes from the file preview and matching records only.").font(TextStyle.caption)
                Text(verbatim: fileLabel ?? "Selected file").font(.headline)
                ForEach(Array(evidence.fileQuotes.enumerated()), id: \.offset) { _, quote in
                    VStack(alignment: .leading) {
                        if let line = ContextExcerpt.uniqueQuoteLine(quote, in: draft) {
                            Text("Preview line \(line)").font(TextStyle.caption)
                        }
                        Text(verbatim: quote).textSelection(.enabled)
                    }.accessibilityElement(children: .combine)
                }
                Text(evidence.domain.title + " records").font(.headline)
                ForEach(Array(evidence.domainCitations.enumerated()), id: \.offset) { _, citation in
                    Text(verbatim: citation.quote).textSelection(.enabled)
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }.frame(maxHeight: 220)
    }

    private var filePickerControls: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            AdaptiveControlRow {
                Button("Choose one document or exported email…") { textExportOnly = false; choosesFile = true }
                    .disabled(running != nil || scenePhase != .active)
                Button("Choose a folder for Spotlight…") { choosesFolder = true }.disabled(running != nil || scenePhase != .active)
            }
            Button("Preview one PDF page or image…") { previewsScannedPage = true }
                .disabled(running != nil || scenePhase != .active)
            if let folder {
                HStack {
                    TextField("Words to find in " + folder.lastPathComponent, text: $words)
                        .onChange(of: words) { _, _ in clearLookup() }
                    Button("Find files") { findFiles(in: folder) }
                        .disabled(running != nil || scenePhase != .active || SpotlightFileLookup.allowedQuery(words) == nil)
                }
                if !matches.isEmpty {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.xs) {
                            ForEach(matches, id: \.self) { file in
                                Button { openTextFile(file, in: folder) } label: {
                                    Text(verbatim: visibleFileName(file))
                                }
                                .disabled(running != nil || scenePhase != .active)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 100)
                }
            }
            if running != nil { ProgressView("Opening or finding your selection…") }
            if let notice { Text(notice).font(.caption) }
            if offersTextExport && draft.isEmpty {
                Button("Choose a plain-text export…") { textExportOnly = true; choosesFile = true }
                    .accessibilityIdentifier("atlas-picked-document-text-fallback")
                    .disabled(running != nil || scenePhase != .active)
            }
        }
    }

    private func visibleFileName(_ file: URL) -> String {
        guard let folderIdentity else { return file.lastPathComponent }
        return SpotlightFileLookup.displayName(file, under: folderIdentity, in: matches)
    }

    private func findFiles(in selected: URL) {
        guard scenePhase == .active, running == nil, folder == selected, let identity = folderIdentity,
              let query = SpotlightFileLookup.allowedQuery(words) else { return }
        clearLookup()
        let current = UUID()
        action = current
        running = Task { @MainActor in
            let result = await SpotlightFileLookup.search(folder: selected, identity: identity, words: query)
            guard action == current, !Task.isCancelled, folder == selected, folderIdentity == identity, scenePhase == .active else { return }
            running = nil
            matches = result?.files ?? []
            if result == nil { notice = "Spotlight couldn’t finish this search. Choose the file directly." }
            else if matches.isEmpty { notice = "Spotlight didn’t find matching documents in this folder. You can still choose a file directly." }
            else { notice = result?.reachedLimit == true ? "Showing a limited list. Refine the search or choose a file directly." : "Choose one result to open. No files have been read by Atlas." }
        }
    }

    private func openTextFile(_ file: URL, in selectedFolder: URL? = nil, plainTextOnly: Bool = false) {
        guard scenePhase == .active, running == nil,
              selectedFolder == nil || (folder == selectedFolder && matches.contains(file)) else { return }
        guard draft.isEmpty else { notice = "Clear the current text before opening a different file."; return }
        let current = UUID(), identity = selectedFolder == nil ? nil : folderIdentity
        let selectedName = selectedFolder == nil ? file.lastPathComponent : visibleFileName(file)
        let allowedPlainSuffixes = Self.plainSuffixes
        action = current
        running = Task { @MainActor in
            defer { if action == current { running = nil } }
            let result = await Task.detached { () -> FileRead in
                let scoped = selectedFolder?.startAccessingSecurityScopedResource() ?? false
                defer { if scoped { selectedFolder?.stopAccessingSecurityScopedResource() } }
                guard selectedFolder.map({ identity?.matches($0) == true }) ?? true,
                      let url = await SpotlightFileLookup.checkedFile(file, under: selectedFolder) else { return FileRead.unavailable }
                let suffix = url.pathExtension.lowercased()
                guard !plainTextOnly || allowedPlainSuffixes.contains(suffix) else { return .unavailable }
                let structured = AttachmentPreviewWorker.documentExtensions.contains(suffix)
                let budget = suffix == "eml" ? AttachmentPreviewWorker.maxInput
                    : (structured ? AttachmentPreviewWorker.maxDocumentInput : ContextExcerpt.byteLimit)
                guard let snapshot = try? SelectedFileSnapshot.readVersioned(url, maxBytes: budget) else { return .unavailable }
                let bytes = snapshot.data
                let original = Original(url: url, folder: selectedFolder, root: identity, version: snapshot.version,
                                        fingerprint: AttachmentPreviewWorker.digest(bytes), budget: budget)
                if suffix == "eml", selectedFolder == nil {
                    guard let body = try? AttachmentPreviewWorker.plainMessage(bytes),
                          let text = ContextExcerpt.acceptSelection([body]) else { return .unavailable }
                    return .text(SelectedText(text: text, partial: true, original: original))
                }
                if structured {
                    guard let response = try? AttachmentPreviewWorker.document(bytes, fileExtension: suffix), let body = response.text,
                          let text = ContextExcerpt.acceptSelection([body]) else { return .binaryNeedsExcerpt }
                    return .text(SelectedText(text: text, partial: response.more_text != false, original: original))
                }
                guard let body = String(data: bytes, encoding: .utf8), let text = ContextExcerpt.acceptSelection([body]) else { return .unavailable }
                return .text(SelectedText(text: text, partial: false, original: original))
            }.value
            guard action == current, !Task.isCancelled, scenePhase == .active, draft.isEmpty else { return }
            let selection: SelectedText
            switch result {
            case .text(let picked): selection = picked
            case .binaryNeedsExcerpt:
                offersTextExport = true
                notice = "Atlas couldn’t safely read text from this file. Copy the passage from the original and paste it here, or choose a UTF-8 text export of up to 12 KB. Atlas won’t index it or claim the pasted text is the original."
                return
            case .unavailable:
                notice = plainTextOnly ? "Choose a readable UTF-8 text export (TXT, MD, LOG, CSV or TSV) of up to 12 KB." :
                    "Atlas couldn’t read this selection. If you moved the folder, choose it again."
                return
            }
            let unchanged = await isOriginalCurrent(selection.original)
            guard action == current, !Task.isCancelled, scenePhase == .active, draft.isEmpty else { return }
            guard unchanged else { discardChangedOriginal(); return }
            offersTextExport = false
            exactReadText = selection.text
            original = selection.original
            fileLabel = selectedName
            draft = selection.text
            notice = selection.partial ? "Showing only readable text from this file. Some parts weren’t included." :
                "Opened only the selected file. Review its text below."

        }
    }

    private func revealOriginal() {
        guard running == nil, scenePhase == .active, NSApp.isActive, model.privateSnapshotsAvailable,
              hasExactReviewedFile, let picked = original else { return }
        let current = UUID(), epoch = model.privateSnapshotEpoch
        action = current
        running = Task { @MainActor in
            defer { if action == current { running = nil } }
            let unchanged = await isOriginalCurrent(picked)
            guard action == current, !Task.isCancelled, scenePhase == .active, NSApp.isActive,
                  model.privateSnapshotEpoch == epoch, model.privateSnapshotsAvailable, hasExactReviewedFile else { return }
            let scope = picked.folder ?? picked.url
            let scoped = scope.startAccessingSecurityScopedResource()
            defer { if scoped { scope.stopAccessingSecurityScopedResource() } }
            guard unchanged, picked.folder.map({ picked.root?.matches($0) == true }) ?? true,
                  let file = SpotlightFileLookup.checkedFile(picked.url, under: picked.folder),
                  SelectedFileSnapshot.isCurrent(picked.version, at: file) else {
                discardChangedOriginal()
                return
            }
            NSWorkspace.shared.activateFileViewerSelecting([file])
        }
    }

    private func summarise() {
        guard running == nil, !tooLarge, scenePhase == .active, !draft.isEmpty else { return }
        guard let picked = original else { highlights = ContextExcerpt.highlights(draft); return }
        let current = UUID(), text = draft
        action = current
        running = Task { @MainActor in
            defer { if action == current { running = nil } }
            let unchanged = await isOriginalCurrent(picked)
            guard action == current, !Task.isCancelled, scenePhase == .active, text == draft else { return }
            guard unchanged else { discardChangedOriginal(); return }
            highlights = ContextExcerpt.highlights(text)
        }
    }

    private func findLiteral() {
        guard running == nil, !tooLarge, scenePhase == .active, let phrase = ContextExcerpt.reviewQuestion(question) else { return }
        let current = UUID(), text = draft, sent = question, picked = original
        action = current
        quotes = []; literalRows = []
        running = Task { @MainActor in
            defer { if action == current { running = nil } }
            let unchanged = await isOriginalCurrent(picked)
            guard action == current, !Task.isCancelled, scenePhase == .active, text == draft, sent == question else { return }
            guard unchanged else { discardChangedOriginal(); return }
            let rows = ContextExcerpt.literalMatches(phrase, in: text)
            literalRows = rows
            notice = rows.isEmpty ? "Those exact words aren’t in the reviewed preview." : nil
        }
    }

    private func findEvidence() {
        guard running == nil, !tooLarge, scenePhase == .active, let text = ContextExcerpt.acceptSelection([draft]),
              let submitted = ContextExcerpt.reviewQuestion(question) else { return }
        let current = UUID(), sent = question, picked = original
        let sha = AttachmentPreviewWorker.digest(Data(text.utf8))
        action = current
        quotes = []; literalRows = []
        running = Task { @MainActor in
            defer { if action == current { running = nil } }
            let before = await isOriginalCurrent(picked)
            guard action == current, !Task.isCancelled, scenePhase == .active, text == draft, sent == question else { return }
            guard before else { discardChangedOriginal(); return }
            let result = await model.privateSnapshotOperation {
                try $0.questionPickedText(text, originalSHA: sha, question: submitted)
            }
            guard action == current, !Task.isCancelled, scenePhase == .active, text == draft, sent == question else { return }
            let after = await isOriginalCurrent(picked)
            guard action == current, !Task.isCancelled, scenePhase == .active, text == draft, sent == question else { return }
            guard after else { discardChangedOriginal(); return }
            if let result, result.status == "verified_quotes", result.originalSHA == sha, !result.quotes.isEmpty {
                quotes = result.quotes
            } else {
                notice = "Atlas couldn’t verify relevant quotes from this selection."
            }
        }
    }

    private func compareWithDomain(_ domain: PickedDomain) {
        guard running == nil, !tooLarge, scenePhase == .active, let picked = original, hasExactReviewedFile,
              let text = ContextExcerpt.acceptSelection([draft]), let submitted = ContextExcerpt.reviewQuestion(question),
              let grant = model.pickedDomainGrant(domain), let binding = PrivateAskBinding(draft: question, grantID: grant) else { return }
        invalidateJoinedEvidence()
        let current = UUID(), revision = joinRevision, sent = question
        let sha = AttachmentPreviewWorker.digest(Data(text.utf8))
        action = current
        quotes = []; literalRows = []; highlights = []; notice = nil
        running = Task { @MainActor in
            defer { if action == current { running = nil } }
            let before = await isOriginalCurrent(picked)
            guard canShowDomainEvidence(current, revision: revision, sent: sent, text: text, domain: domain, binding: binding) else { return }
            guard before else { discardChangedOriginal(); return }
            let result = await model.privateSnapshotOperation {
                try $0.questionPickedDomain(text, originalSHA: sha, question: submitted, domain: domain, grantID: grant)
            }
            guard canShowDomainEvidence(current, revision: revision, sent: sent, text: text, domain: domain, binding: binding) else { return }
            let after = await isOriginalCurrent(picked)
            guard canShowDomainEvidence(current, revision: revision, sent: sent, text: text, domain: domain, binding: binding) else { return }
            guard after else { discardChangedOriginal(); return }
            if let result, result.matches(domain: domain, digest: sha, preview: text) {
                joinedGrant = grant
                joinedQuestion = sent
                joinedEvidence = result
            } else {
                notice = "Atlas couldn’t verify matching quotes from both sources."
            }
        }
    }

    private func canShowDomainEvidence(_ current: UUID, revision: UUID, sent: String, text: String,
                                       domain: PickedDomain, binding: PrivateAskBinding) -> Bool {
        action == current && revision == joinRevision && !Task.isCancelled && scenePhase == .active && hasExactReviewedFile
            && sent.utf8.elementsEqual(question.utf8) && text.utf8.elementsEqual(draft.utf8)
            && binding.permits(draft: question, grantID: model.pickedDomainGrant(domain))
    }

    private func invalidateJoinedEvidence() {
        joinedEvidence = nil
        joinedGrant = nil
        joinedQuestion = nil
        joinRevision = UUID()
    }

    private func discardChangedOriginal() {
        fileLabel = nil
        exactReadText = nil
        original = nil
        draft = ""
        quotes = []
        literalRows = []
        highlights = []
        invalidateJoinedEvidence()
        notice = "The original changed or can’t be opened. Choose it again."
    }

    private func isOriginalCurrent(_ picked: Original?) async -> Bool {
        guard let picked else { return true }  // a pasted or edited excerpt only claims what the owner reviewed
        return await Task.detached { await picked.unchanged() }.value
    }

    private func clearLookup() {
        action = nil
        running?.cancel()
        running = nil
        matches = []
        notice = nil
        offersTextExport = false
    }

    private func clear() {
        clearLookup()
        folder = nil
        folderIdentity = nil
        words = ""
        fileLabel = nil
        exactReadText = nil
        original = nil
        draft = ""
        question = ""
        quotes = []
        literalRows = []
        highlights = []
        invalidateJoinedEvidence()
        rejectedSelection = false
    }
}
