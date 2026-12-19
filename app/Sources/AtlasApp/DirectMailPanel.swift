import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct DirectMailPanel: View {
    @ObservedObject var model: AppModel
    var initialPhrase = ""
    var initialQuestion = ""

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Search connected mail").font(.headline)
            Text("Search the mailbox where it lives. Atlas reads only the message you select and does not import your inbox.")
                .foregroundStyle(.secondary)
            ForEach(DirectMailProvider.allCases) { provider in
                DirectMailProviderRow(model: model, provider: provider, initialPhrase: initialPhrase, initialQuestion: initialQuestion)
            }
        }
        .atlasForegroundPrivacy(always: true)
    }
}

struct DirectMailAskSheet: View {
    @ObservedObject var model: AppModel
    let initialPhrase: String
    let initialQuestion: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .trailing, spacing: Space.sm) {
            ScrollView {
                DirectMailPanel(model: model, initialPhrase: initialPhrase, initialQuestion: initialQuestion).frame(maxWidth: .infinity, alignment: .leading)
            }
            Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
        }
        .padding(Space.xl)
        .frame(minWidth: 520, idealWidth: 620, minHeight: 340, idealHeight: 540)
    }
}

private struct DirectMailProviderRow: View {
    private struct DomainReceipt {
        let result: ProviderDomainEvidence
        let question: String
        let grant: String
    }

    private struct AttachmentOCR {
        let id = UUID()
        let page: Int?
        let scan: IngredientPhoto.Scan
    }

    private struct PickedComparison: Sendable {
        let url: URL
        let text: String
        let fileSHA: String
        let fileVersion: SelectedFileSnapshot.Version
        let textSHA: String
        let budget: Int
        let partial: Bool

        static func pick(_ file: URL) async -> PickedComparison? {
            guard let url = await SpotlightFileLookup.checkedFile(file), url.pathExtension.lowercased() != "eml" else { return nil }
            let suffix = url.pathExtension.lowercased()
            let binary = AttachmentPreviewWorker.documentExtensions.contains(suffix)
            let budget = binary ? AttachmentPreviewWorker.maxDocumentInput : ContextExcerpt.byteLimit
            guard let snapshot = try? SelectedFileSnapshot.readVersioned(url, maxBytes: budget) else { return nil }
            let raw = snapshot.data
            let document = binary ? (try? AttachmentPreviewWorker.document(raw, fileExtension: suffix)) : nil
            let candidate = binary ? document?.text : String(data: raw, encoding: .utf8)
            guard let candidate, let text = ContextExcerpt.acceptSelection([candidate]) else { return nil }
            return PickedComparison(url: url, text: text, fileSHA: AttachmentPreviewWorker.digest(raw),
                                    fileVersion: snapshot.version, textSHA: AttachmentPreviewWorker.digest(Data(text.utf8)), budget: budget,
                                    partial: binary && document?.more_text != false)
        }

        func unchanged() async -> Bool {
            guard let url = await SpotlightFileLookup.checkedFile(self.url),
                  let snapshot = try? SelectedFileSnapshot.readVersioned(url, maxBytes: budget) else { return false }
            return snapshot.version == fileVersion && AttachmentPreviewWorker.digest(snapshot.data) == fileSHA
        }
    }

    private static let comparisonTypes: [UTType] = [.plainText, .commaSeparatedText, .tabSeparatedText, .pdf]
        + ["md", "log", "docx", "odt", "ods", "odp", "xlsx", "pptx"].compactMap { UTType(filenameExtension: $0) }

    @ObservedObject var model: AppModel
    let provider: DirectMailProvider
    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var phase
    @State private var status: DirectMailStatus = .unavailable
    @State private var phrase = ""
    @State private var matches: DirectMailMatches?
    @State private var attachmentList: DirectMailAttachmentResult?
    @State private var attachmentPreview: DirectMailAttachmentResult?
    @State private var attachmentOCR: AttachmentOCR?
    @State private var preview: DirectMailOriginal?
    @State private var position: Int?
    @State private var question = ""
    @State private var localQuestionDraft: String
    @State private var evidence: [String] = []
    @State private var comparisonEvidence: [String] = []
    @State private var domainReceipt: DomainReceipt?
    @State private var domainRevision = UUID()
    @State private var comparison: PickedComparison?
    @State private var choosingComparison = false
    @State private var documentExcerptOpen = true
    @State private var notice: String?
    @State private var busy = false
    @State private var readID = UUID()

    init(model: AppModel, provider: DirectMailProvider, initialPhrase: String, initialQuestion: String) {
        self.model = model
        self.provider = provider
        _phrase = State(initialValue: initialPhrase)
        _localQuestionDraft = State(initialValue: ContextExcerpt.reviewQuestion(initialQuestion) ?? "")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                Text(provider.title).bold()
                Spacer()
                controls
            }
            if status == .connected && model.privateSnapshotsAvailable { searchForm }
            if let notice, model.privateSnapshotsAvailable { Text(notice).foregroundStyle(.secondary) }
        }
        .padding(.vertical, Space.sm)
        .task { await check() }
        .fileImporter(isPresented: $choosingComparison, allowedContentTypes: Self.comparisonTypes) { selection in
            if case .success(let file) = selection { Task { await pickComparison(file) } }
        }
        .onChange(of: phase) { _, value in
            if value != .active { clearSearch() }
        }
        .onChange(of: model.privateSnapshotEpoch) { _, _ in resetAccess() }
        .onChange(of: model.privateSnapshotsAvailable) { _, available in
            if !available { resetAccess() }
        }
        .onDisappear { clearSearch() }
    }

    @ViewBuilder private var controls: some View {
        switch status {
        case .unavailable:
            Button("Check availability") { Task { await check() } }
        case .notConfigured:
            Text("Not set up in this build").foregroundStyle(.secondary)
        case .notConnected:
            Button("Connect read-only…") { Task { await begin() } }.disabled(busy)
        case .waiting:
            Button("Check sign-in") { Task { await check() } }
            Button("Cancel sign-in") { Task { await disconnect() } }
        case .connected:
            Button("Check connection") { Task { await check() } }
                .disabled(busy)
            Button("Disconnect") { Task { await disconnect() } }
        }
    }

    private var searchForm: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                TextField("Words to search for in " + provider.title, text: $phrase)
                    .onChange(of: phrase) { _, _ in matches = nil; clearPreview() }
                Button("Search") { Task { await search() } }
                    .disabled(busy || phrase.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            if !localQuestionDraft.isEmpty && preview == nil {
                Text("Only the search words above go to your mail provider. Your question stays on this Mac.")
                    .foregroundStyle(.secondary)
            }
            if let matches {
                Text(matches.count == 0 ? "No matches returned." : (matches.partial ? "First \(matches.count) results. There may be more." : "\(matches.count) results returned."))
                ForEach(Array(0..<min(8, matches.count)), id: \.self) { index in
                    Button("Preview result \(index + 1)") { Task { await read(matches.ticket, position: index + 1) } }.disabled(busy)
                }
            }
            if let preview, let position, let matches {
                if let subject = preview.subject { Text(verbatim: subject).font(.headline) }
                attachments(ticket: matches.ticket, position: position, original: preview.originalSHA)
                if preview.attachmentOnly == true {
                    Text("No readable plain-text body. You can list attachments without opening the message body.")
                        .foregroundStyle(.secondary)
                } else {
                    reviewedMessageBody(preview, ticket: matches.ticket, position: position)
                }
            }
        }
    }

    private var questionInput: Binding<String> {
        Binding(get: { question }, set: { updated in
            question = updated
            localQuestionDraft = updated
        })
    }

    private func reviewedMessageBody(_ preview: DirectMailOriginal, ticket: String, position: Int) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Plain-text body only. Attachments and other message parts aren’t included.")
                .foregroundStyle(.secondary)
            Text(verbatim: preview.text).textSelection(.enabled)
            comparisonControls
            HStack {
                TextField(comparison == nil ? "Ask about this message" : "Ask about the message and file", text: questionInput)
                    .onChange(of: question) { _, _ in evidence = []; comparisonEvidence = []; clearDomainEvidence() }
                Button(comparison == nil ? "Find evidence" : "Compare locally") {
                    Task {
                        if let comparison { await compare(ticket, position: position, original: preview.originalSHA, file: comparison) }
                        else { await ask(ticket, position: position, original: preview.originalSHA) }
                    }
                }
                .disabled(busy || question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || question.count > 400)
            }
            domainControls(ticket: ticket, position: position, original: preview)
            if phase == .active, let domainReceipt,
               domainReceipt.question.utf8.elementsEqual(question.utf8),
               domainReceipt.result.originalSHA == preview.originalSHA,
               domainReceipt.result.documentSHA == comparison?.textSHA,
               model.pickedDomainGrant(domainReceipt.result.domain) == domainReceipt.grant {
                quoteSection(domainReceipt.result.mailQuotes, "From the selected message")
                if let comparison, let quotes = domainReceipt.result.documentQuotes {
                    quoteSection(quotes, "From " + comparison.url.lastPathComponent)
                }
                quoteSection(domainReceipt.result.domainCitations.map(\.quote),
                             "From " + domainReceipt.result.domain.title + " records")
            }
            quoteSection(evidence, comparisonEvidence.isEmpty ? nil : "From the selected message")
            quoteSection(comparisonEvidence, comparison.map { "From " + $0.url.lastPathComponent })
        }
    }

    private func attachments(ticket: String, position: Int, original: String) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Button("List attachments") {
                Task { await loadAttachment(ticket: ticket, position: position, original: original, part: nil) }
            }.disabled(busy)
            if let attachmentList, let choices = attachmentList.choices {
                if choices.isEmpty { Text("No attachments available to preview.").foregroundStyle(.secondary) }
                if let blocked = attachmentList.blocked, blocked > 0 {
                    Text("Some attachment labels couldn’t be shown.").foregroundStyle(.secondary)
                }
                ForEach(choices) { choice in
                    Button {
                        Task { await loadAttachment(ticket: ticket, position: position, original: original, part: choice.part) }
                    } label: { Text(verbatim: choice.name) }
                        .disabled(busy)
                }
            }
            if let preview = attachmentPreview, let name = preview.name {
                Text(verbatim: name).font(.headline)
                if preview.status == "previewed", let text = preview.text {
                    if preview.partial != false { Text("Showing only readable parts of this attachment.").foregroundStyle(.secondary) }
                    Text(verbatim: text).textSelection(.enabled)
                } else if preview.imageScan != true && (preview.scanPages ?? []).isEmpty {
                    Text("This attachment can’t be previewed as text here.").foregroundStyle(.secondary)
                }
                if let part = preview.part {
                    if let pages = preview.scanPages, !pages.isEmpty {
                        Menu("Read a scanned PDF page locally") {
                            ForEach(pages, id: \.self) { page in
                                Button("Page \(page)") {
                                    Task { await readAttachmentScan(ticket: ticket, position: position, original: original, part: part, page: page) }
                                }
                            }
                        }.disabled(busy)
                    } else if preview.imageScan == true {
                        Button("Read text in this image locally") {
                            Task { await readAttachmentScan(ticket: ticket, position: position, original: original, part: part, page: nil) }
                        }.disabled(busy)
                    }
                }
            }
            if let attachmentOCR {
                AttachmentScanFindView(scan: attachmentOCR.scan, page: attachmentOCR.page).id(attachmentOCR.id)
            }
        }
    }

    private func loadAttachment(ticket: String, position: Int, original: String, part: String?) async {
        guard !busy, phase == .active, matches?.ticket == ticket, self.position == position,
              preview?.originalSHA == original,
              part.map({ wanted in attachmentList?.choices?.contains(where: { $0.part == wanted }) == true }) ?? true else { return }
        busy = true
        defer { busy = false }
        let selected = provider, request = UUID()
        readID = request
        attachmentPreview = nil; attachmentOCR = nil; notice = nil
        if part == nil { attachmentList = nil }
        let result = await model.privateSnapshotOperation {
            try $0.directMailAttachments(selected, ticket: ticket, position: position, originalSHA: original, part: part)
        }
        guard request == readID, phase == .active, matches?.ticket == ticket, self.position == position,
              preview?.originalSHA == original else { return }
        guard let result, result.originalSHA == original,
              (part == nil ? result.status == "listed" : (result.part == part && ["previewed", "unavailable"].contains(result.status))) else {
            attachmentList = nil
            notice = "Atlas couldn’t confirm this attachment. Preview the message again."
            return
        }
        if part == nil { attachmentList = result } else { attachmentPreview = result }
    }

    private func readAttachmentScan(ticket: String, position: Int, original: String, part: String, page: Int?) async {
        guard !busy, phase == .active, matches?.ticket == ticket, self.position == position, preview?.originalSHA == original,
              let attachmentPreview, attachmentPreview.originalSHA == original, attachmentPreview.part == part,
              (page.map({ attachmentPreview.scanPages?.contains($0) == true }) ?? (attachmentPreview.imageScan == true)) else { return }
        busy = true
        defer { busy = false }
        let selected = provider, request = UUID(), scanPage = page ?? 0
        readID = request
        attachmentOCR = nil; notice = nil
        let result = await model.privateSnapshotOperation {
            try $0.directMailAttachments(selected, ticket: ticket, position: position, originalSHA: original,
                                         part: part, scanPage: scanPage)
        }
        guard request == readID, phase == .active, matches?.ticket == ticket, self.position == position,
              preview?.originalSHA == original else { return }
        guard let result, result.status == "scan_input", result.originalSHA == original, result.part == part,
              result.scanPage == scanPage, let encoded = result.scanBytes, let digest = result.payloadDigest else {
            notice = "Atlas couldn’t confirm the original scan. Preview the attachment again."
            return
        }
        let outcome = await Task.detached(priority: .userInitiated) { () throws -> IngredientPhoto.Scan in
            guard let bytes = Data(base64Encoded: encoded), bytes.count <= 2_000_000,
                  AttachmentPreviewWorker.digest(bytes) == digest else { throw AttachmentPreviewWorker.Failure.responseChanged }
            if let page, result.format == ".pdf" { return try IngredientPhoto.previewAttachmentPDF(bytes, pageNumber: page).scan }
            guard page == nil, [".png", ".jpg", ".jpeg", ".heic"].contains(result.format ?? "") else {
                throw AttachmentPreviewWorker.Failure.responseChanged
            }
            return try IngredientPhoto.previewAttachmentImage(bytes).scan
        }.result
        guard request == readID, phase == .active, matches?.ticket == ticket, self.position == position,
              preview?.originalSHA == original, model.privateSnapshotsAvailable else { return }
        if case .success(let scan) = outcome { attachmentOCR = AttachmentOCR(page: page, scan: scan) }
        else { notice = "Atlas couldn’t read the selected scan. Nothing was imported." }
    }

    private func domainControls(ticket: String, position: Int, original: DirectMailOriginal) -> some View {
        let enabled = PickedDomain.allCases.filter { model.pickedDomainGrant($0) != nil }
        return Group {
            if !enabled.isEmpty {
                Menu("Compare with private records…") {
                    ForEach(enabled) { domain in
                        Button("Ask with " + domain.title) {
                            Task { await compareWithDomain(domain, ticket: ticket, position: position, original: original) }
                        }
                    }
                }
                .disabled(busy || phase != .active || ContextExcerpt.reviewQuestion(question) == nil)
                .accessibilityHint("Checks the selected message, any reviewed document, and one private source on this Mac. The question and local sources don’t go to the mail provider.")
            }
        }
    }

    private var comparisonControls: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            if let comparison {
                DisclosureGroup("Review document excerpt: " + comparison.url.lastPathComponent, isExpanded: $documentExcerptOpen) {
                    ScrollView { Text(verbatim: comparison.text).textSelection(.enabled) }.frame(maxHeight: 140)
                }
                if comparison.partial {
                    Text("This preview is partial. Atlas can only compare the text shown above.")
                        .foregroundStyle(.secondary)
                }
                Button("Remove document") {
                    readID = UUID(); self.comparison = nil; comparisonEvidence = []; evidence = []
                    clearDomainEvidence()
                }.disabled(busy)
            } else {
                Button("Compare with one local document…") { choosingComparison = true }.disabled(busy)
            }
        }
    }

    private func quoteSection(_ quotes: [String], _ label: String?) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            if !quotes.isEmpty, let label { Text(verbatim: label).font(TextStyle.caption) }
            ForEach(Array(quotes.enumerated()), id: \.offset) { _, quote in
                Text(quote).textSelection(.enabled)
            }
        }
    }

    private func pickComparison(_ file: URL) async {
        guard !busy, preview != nil, phase == .active else { return }
        busy = true
        defer { busy = false }
        let request = UUID()
        readID = request
        let result = await Task.detached { await PickedComparison.pick(file) }.value
        guard request == readID, phase == .active, preview != nil else { return }
        comparison = result
        documentExcerptOpen = true
        clearDomainEvidence()
        evidence = []; comparisonEvidence = []
        notice = result == nil ? "Atlas couldn’t read this file." : "Review the document excerpt before comparing. The file stays on this Mac."
    }

    private func check() async {
        let selected = provider
        guard let result = await model.privateSnapshotOperation({ try $0.directMailStatus(selected) }) else { return }
        status = result
        if status != .connected {
            matches = nil; clearPreview()  // keep the unsent draft while this provider is being connected
        }
        notice = result == .waiting ? "Finish signing in in your browser, then check again." : nil
    }

    private func begin() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        let selected = provider
        if let url = await model.privateSnapshotOperation({ try $0.beginDirectMail(selected) }), phase == .active {
            status = .waiting
            notice = "After signing in, come back and choose Check sign-in. This connection lasts for this app session."
            openURL(url)
        } else {
            notice = "Atlas could not open this sign-in."
        }
    }

    private func disconnect() async {
        clearSearch()
        let selected = provider
        status = await model.privateSnapshotOperation({ try $0.disconnectDirectMail(selected) }) ?? .unavailable
        notice = status == .notConnected ? "Disconnected from Atlas. Remove Atlas in the provider’s settings to revoke access there too." : nil
    }

    private func resetAccess() {
        clearSearch()
        notice = nil
        status = .unavailable
    }

    private func clearSearch() {
        readID = UUID()
        phrase = ""
        localQuestionDraft = ""
        matches = nil
        clearPreview()
    }

    private func clearPreview() {
        attachmentList = nil; attachmentPreview = nil; attachmentOCR = nil
        preview = nil
        position = nil
        question = ""
        comparison = nil; comparisonEvidence = []
        evidence = []
        clearDomainEvidence()
    }

    private func clearDomainEvidence() {
        domainReceipt = nil
        domainRevision = UUID()
    }

    private func search() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        matches = nil; clearPreview(); notice = nil
        let sent = phrase, selected = provider, request = UUID()
        readID = request
        let result = await model.privateSnapshotResult({ try $0.searchDirectMail(selected, phrase: sent) })
        guard request == readID, phase == .active, sent == phrase else { return }
        switch result {
        case .some(.success(let found)): matches = found
        case .some(.failure(.core(code: "network_unavailable"))):
            notice = "The mail service didn’t respond. Try again in a moment."
        case .some(.failure(.core(code: "invalid_request"))):
            notice = "Enter a short search phrase without quotes or control characters."
        case .some(.failure(_)), .none:
            notice = "Atlas could not search this mailbox. Check the connection and try again."
        }
    }

    private func read(_ ticket: String, position: Int) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        clearPreview(); notice = nil
        let selected = provider, request = UUID()
        readID = request
        let result = await model.privateSnapshotResult({ try $0.previewDirectMail(selected, ticket: ticket, position: position) })
        guard request == readID, phase == .active, matches?.ticket == ticket else { return }
        switch result {
        case .some(.success(let found)):
            preview = found
            self.position = position
            question = localQuestionDraft
        case .some(.failure(.core(code: "network_unavailable"))):
            notice = "The mail service didn’t respond. Try opening the result again."
        case .some(.failure(_)), .none:
            notice = "This result expired or has no readable plain text. Search again to retry."
        }
    }

    private func ask(_ ticket: String, position: Int, original: String) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        let selected = provider, request = UUID(), sent = question
        readID = request
        evidence = []; notice = nil
        clearDomainEvidence()
        let result = await model.privateSnapshotOperation {
            try $0.questionDirectMail(selected, ticket: ticket, position: position, originalSHA: original, question: sent)
        }
        guard request == readID, phase == .active, matches?.ticket == ticket, sent == question else { return }
        if let result, result.originalSHA == original, result.status == "verified_quotes", !result.quotes.isEmpty {
            evidence = result.quotes
            notice = "Exact quotes from the selected message only."
        } else {
            notice = "Atlas could not verify relevant quotes from this exact message. Preview it again if it changed."
        }
    }


    private func compareWithDomain(_ domain: PickedDomain, ticket: String, position: Int, original: DirectMailOriginal) async {
        guard !busy, phase == .active, matches?.ticket == ticket, self.position == position,
              preview?.originalSHA == original.originalSHA, let submitted = ContextExcerpt.reviewQuestion(question),
              let grant = model.pickedDomainGrant(domain), let binding = PrivateAskBinding(draft: question, grantID: grant) else { return }
        busy = true
        defer { busy = false }
        clearDomainEvidence()
        let sent = question, selected = provider, request = UUID(), revision = domainRevision, file = comparison
        let document = file.map { (text: $0.text, digest: $0.textSHA) }
        readID = request
        evidence = []; comparisonEvidence = []; notice = nil

        func current() -> Bool {
            request == readID && revision == domainRevision && !Task.isCancelled && phase == .active
                && matches?.ticket == ticket && self.position == position && preview?.originalSHA == original.originalSHA
                && comparison?.textSHA == file?.textSHA && sent.utf8.elementsEqual(question.utf8)
                && binding.permits(draft: question, grantID: model.pickedDomainGrant(domain))
        }

        let before = await checkComparisonDocument(file)
        guard current() else { return }
        guard before else { discardChangedDocument(); return }
        let result = await model.privateSnapshotOperation {
            try $0.questionDirectMailDomain(selected, ticket: ticket, position: position, originalSHA: original.originalSHA,
                                            question: submitted, domain: domain, grantID: grant, document: document)
        }
        guard current() else { return }
        let after = await checkComparisonDocument(file)
        guard current() else { return }
        guard after else { discardChangedDocument(); return }
        if let result, result.matches(domain: domain, digest: original.originalSHA, preview: original.text, document: document) {
            domainReceipt = DomainReceipt(result: result, question: sent, grant: grant)
        } else {
            notice = "Atlas couldn’t verify matching quotes. Check that the selected sources haven’t changed."
        }
    }

    private func checkComparisonDocument(_ file: PickedComparison?) async -> Bool {
        guard let file else { return true }
        return await Task.detached { await file.unchanged() }.value
    }

    private func compare(_ ticket: String, position: Int, original: String, file: PickedComparison) async {
        guard !busy, phase == .active else { return }
        busy = true
        defer { busy = false }
        let selected = provider, request = UUID(), sent = question
        readID = request
        clearDomainEvidence()
        evidence = []; comparisonEvidence = []; notice = nil
        let before = await Task.detached { await file.unchanged() }.value
        guard before, request == readID, phase == .active, sent == question else {
            if request == readID && !before { discardChangedDocument() }
            return
        }
        let result = await model.privateSnapshotOperation {
            try $0.compareDirectMail(selected, ticket: ticket, position: position, mailSHA: original,
                                     text: file.text, documentSHA: file.textSHA, question: sent)
        }
        guard request == readID, phase == .active, matches?.ticket == ticket, sent == question else { return }
        let after = await Task.detached { await file.unchanged() }.value
        guard request == readID, phase == .active, matches?.ticket == ticket, sent == question else { return }
        guard after else { discardChangedDocument(); return }
        if let result, result.status == "verified_quotes", result.documentSHA == file.textSHA, result.mailSHA == original,
           !result.documentQuotes.isEmpty, !result.mailQuotes.isEmpty {
            comparisonEvidence = result.documentQuotes
            evidence = result.mailQuotes
            notice = file.partial ? "Exact quotes from the message and the partial document preview." : "Exact quotes from both reviewed sources."
        } else {
            notice = "Atlas couldn’t verify both sources. Choose the file and preview the message again if either changed."
        }
    }

    private func discardChangedDocument() {
        comparison = nil
        clearDomainEvidence()
        comparisonEvidence = []
        evidence = []
        notice = "The file changed or is unavailable. Choose it again."
    }
}
