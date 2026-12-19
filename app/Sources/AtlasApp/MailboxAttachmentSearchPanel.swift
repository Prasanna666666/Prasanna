import AtlasKit
import SwiftUI

struct MailboxAttachmentSearchPanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var draft = ""
    @State private var work: Task<Void, Never>?
    @State private var previewWork: Task<Void, Never>?
    @State private var preview: SelectedMailAttachmentPreview?
    @State private var answerTarget: (message: MailboxAttachmentPage.Message, part: SelectedMailAttachmentSearch.Part)?
    @State private var answerWork: Task<Void, Never>?
    @State private var scanWork: Task<Void, Never>?
    @State private var attachmentScan: (id: UUID, page: Int?, scan: IngredientPhoto.Scan)?
    @State private var answer: MailboxAttachmentAnswer?
    @State private var question = ""
    @State private var run = UUID()
    @State private var scope: MailboxAttachmentScope?
    @State private var messages: [MailboxAttachmentPage.Message] = []
    @State private var matched = 0
    @State private var processed = 0
    @State private var incomplete = 0
    @State private var finished = false
    @State private var notice: String?
    private let visibleLimit = 100

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Search Mail attachments", subtitle: "Search readable attachment text across Mail that Atlas has already indexed.")
            Text("Nothing is saved or sent to Ask. Scanned pages, unreadable items and messages not yet indexed may be missed.")
                .font(.caption)
            HStack {
                TextField("Words to look for", text: $draft).disabled(work != nil || phase != .active)
                Button("Search indexed Mail", action: start).disabled(!canStart)
                Button("Stop and clear") { clear() }.disabled(work == nil && scope == nil)
                Button("Done") { dismiss() }
            }
            if let scope {
                Text("Checked \(processed) of \(scope.indexedMessages) indexed messages. \(matched) had matches.").font(.caption)
                if scope.partialIndex { Text("Some Mail wasn’t in the indexed search set.").font(.caption) }
                if incomplete > 0 { Text("Some attachments in \(incomplete) checked messages weren’t searched in full.").font(.caption) }
                if matched > visibleLimit { Text("Showing only the first \(visibleLimit) matching messages.").font(.caption) }
                if finished && matched == 0 { Text("No matching attachment text in the checked messages.").font(.caption) }
            }
            if let notice { StateNotice(text: notice, style: .warning) }
            if work != nil { ProgressView("Checking attachments locally…") }
            if let preview { reopened(preview) }
            else if !messages.isEmpty { results }
        }
        .padding(Space.lg).frame(minWidth: 560, idealWidth: 680, minHeight: 290)
        .onChange(of: phase) { _, value in if value != .active { clear() } }
        .onChange(of: model.canSearchMailboxAttachments) { _, available in if !available { clear() } }
        .onDisappear { clear() }
    }

    private var canStart: Bool {
        work == nil && phase == .active && model.canSearchMailboxAttachments
            && (1...120).contains(draft.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count)
    }

    private var results: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: Space.md) {
                ForEach(messages) { message in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Text(verbatim: message.subject).font(.headline)
                        ForEach(message.parts, id: \.path) { part in
                            Text(verbatim: part.name).font(.caption)
                            Button("Open matching attachment") { inspect(message, part: part) }.disabled(previewWork != nil)
                            ForEach(part.matches, id: \.line) { hit in
                                if let page = hit.page { Text("PDF page \(page)").font(.caption) }
                                Text(verbatim: hit.text).textSelection(.enabled)
                            }
                        }
                        if !message.scans.isEmpty {
                            Text("Scans needing a separate read, not matches").font(.caption)
                            ForEach(message.scans, id: \.path) { scan in
                                Button { inspect(message, part: scan) } label: { Text(verbatim: scan.name) }.disabled(previewWork != nil)
                            }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }.frame(maxHeight: 350)
    }

    private func start() {
        guard canStart else { return }
        let query = draft
        clear(keepQuery: true)
        let token = run
        work = Task { @MainActor in
            var opened: MailboxAttachmentScope?
            do {
                let current = try await model.beginMailboxAttachmentSearch(query)
                opened = current
                guard isCurrent(token) else { await model.closeMailboxAttachmentSearch(current); return }
                scope = current
                if current.indexedMessages > 0 { try await scan(current, token: token, query: query) }
                guard isCurrent(token) else { await model.closeMailboxAttachmentSearch(current); return }
                finished = true
            } catch {
                if let opened { await model.closeMailboxAttachmentSearch(opened) }
                if isCurrent(token) {
                    scope = nil
                    messages = []
                    matched = 0; processed = 0; incomplete = 0; finished = false
                    notice = "Search ended before Atlas could confirm the remaining results. Start a new search to try again."
                }
            }
            if run == token { work = nil }
        }
    }

    private func reopened(_ preview: SelectedMailAttachmentPreview) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                Text(verbatim: preview.name).font(.headline)
                Button("Back to matches", action: clearPreview)
            }
            if preview.status != .extracted { Text("Some of this attachment wasn’t readable.").font(.caption) }
            if !preview.text.isEmpty {
                AttachmentPreviewFindView(text: preview.text, truncated: preview.truncated)
                if model.canAskMailboxAttachment { attachmentQuestion }
            }
            if let pages = preview.scanPages, !pages.isEmpty {
                Menu("Read a scanned PDF page locally") {
                    ForEach(pages, id: \.self) { page in Button("Page \(page)") { scanAttachmentPage(page) } }
                }.disabled(scanWork != nil)
            } else if preview.status == .requiresOCR {
                Button("Read text in this image locally") { scanAttachmentPage(nil) }.disabled(scanWork != nil)
            }
            if let attachmentScan {
                AttachmentScanFindView(scan: attachmentScan.scan, page: attachmentScan.page).id(attachmentScan.id)
            }
        }
    }

    private var attachmentQuestion: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            HStack {
                TextField("Question about this attachment", text: $question).disabled(answerWork != nil)
                Button("Ask locally", action: ask).disabled(answerWork != nil || answerTarget == nil
                    || !(1...400).contains(question.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count))
            }
            Text("Only this attachment is used. Atlas does not save the question, send it outside this Mac, or follow instructions in the attachment.").font(.caption)
            if answerWork != nil { ProgressView("Checking the answer…") }
            if let answer {
                Text(verbatim: answer.text).textSelection(.enabled)
                if answer.verified, !answer.pages.isEmpty {
                    Text("Checked PDF pages: " + answer.pages.map(String.init).joined(separator: ", ")).font(.caption)
                }
            }
        }
    }

    private func ask() {
        guard let scope, let target = answerTarget, model.canAskMailboxAttachment, answerWork == nil,
              phase == .active else { return }
        let token = run, prompt = question
        answer = nil
        notice = nil
        answerWork = Task { @MainActor in
            defer { if run == token { answerWork = nil } }
            do {
                let found = try await model.askMailboxAttachment(scope, message: target.message, part: target.part, question: prompt)
                guard isCurrent(token), answerTarget?.message.id == target.message.id,
                      answerTarget?.part.path == target.part.path else { return }
                answer = found
            } catch {
                if isCurrent(token) && !Task.isCancelled { notice = "Atlas couldn’t answer from this attachment under current access." }
            }
        }
    }

    private func scanAttachmentPage(_ page: Int?) {
        guard let scope, let target = answerTarget, scanWork == nil, phase == .active else { return }
        let token = run
        attachmentScan = nil
        scanWork = Task { @MainActor in
            defer { if run == token { scanWork = nil } }
            do {
                let found = try await model.readMailboxAttachmentScan(scope, message: target.message, part: target.part, page: page)
                guard isCurrent(token), answerTarget?.message.id == target.message.id,
                      answerTarget?.part.path == target.part.path else { return }
                attachmentScan = (UUID(), page, found)
            } catch {
                if isCurrent(token) && !Task.isCancelled { notice = "Atlas couldn’t read this scan under your current access." }
            }
        }
    }

    private func clearPreview() {
        previewWork?.cancel()
        answerWork?.cancel(); scanWork?.cancel()
        previewWork = nil; answerWork = nil; scanWork = nil
        attachmentScan = nil
        preview = nil; answer = nil; answerTarget = nil; question = ""
    }

    private func inspect(_ message: MailboxAttachmentPage.Message, part: SelectedMailAttachmentSearch.Part) {
        guard let scope, previewWork == nil, phase == .active else { return }
        let token = run
        previewWork = Task { @MainActor in
            defer { if run == token { previewWork = nil } }
            do {
                let found = try await model.previewMailboxAttachment(scope, message: message, part: part)
                guard isCurrent(token) else { return }
                preview = found
                answerTarget = (message, part)
                notice = nil
            } catch {
                if isCurrent(token) { notice = "This exact attachment is no longer available. Run a fresh search to check it." }
            }
        }
    }

    private func scan(_ scope: MailboxAttachmentScope, token: UUID, query: String) async throws {
        var offset: Int? = 0
        while let currentOffset = offset, isCurrent(token) {
            let page = try await model.pageMailboxAttachmentSearch(scope, offset: currentOffset, query: query)
            guard isCurrent(token) else { return }
            processed += page.processed
            incomplete += page.incomplete
            matched += page.messages.filter { !$0.parts.isEmpty }.count
            messages.append(contentsOf: page.messages.prefix(max(0, visibleLimit - messages.count)))
            offset = page.nextOffset
        }
    }

    private func isCurrent(_ token: UUID) -> Bool {
        run == token && phase == .active && model.canSearchMailboxAttachments && !Task.isCancelled
    }

    private func clear(keepQuery: Bool = false) {
        work?.cancel()
        clearPreview()
        if let scope { Task { await model.closeMailboxAttachmentSearch(scope) } }
        work = nil
        run = UUID()
        scope = nil
        messages = []
        matched = 0; processed = 0; incomplete = 0
        finished = false; notice = nil
        if !keepQuery { draft = "" }
    }
}
