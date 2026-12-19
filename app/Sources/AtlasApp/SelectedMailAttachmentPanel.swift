import AtlasKit
import SwiftUI

struct SelectedMailAttachmentControls {
    typealias Lookup = @MainActor (SelectedMailAttachmentChoices, [SelectedMailAttachmentChoices.Choice], String) async throws -> SelectedMailAttachmentSearch
    let open: @MainActor () async throws -> SelectedMailAttachmentChoices
    let preview: @MainActor (SelectedMailAttachmentChoices, SelectedMailAttachmentChoices.Choice) async throws -> SelectedMailAttachmentPreview
    let readScan: @MainActor (SelectedMailAttachmentChoices, SelectedMailAttachmentChoices.Choice, Int?) async throws -> IngredientPhoto.Scan
    let lookup: Lookup?
    let close: @MainActor (SelectedMailAttachmentChoices) async -> Void
}

struct SelectedMailAttachmentPanel: View {
    let controls: SelectedMailAttachmentControls
    @Environment(\.scenePhase) private var phase
    @State private var review: SelectedMailAttachmentChoices?
    @State private var result: SelectedMailAttachmentPreview?
    @State private var choice: SelectedMailAttachmentChoices.Choice?
    @State private var scan: (id: UUID, page: Int?, value: IngredientPhoto.Scan)?
    @State private var checked: Set<[Int]> = []
    @State private var query = ""
    @State private var matches: SelectedMailAttachmentSearch?
    @State private var notice: String?
    @State private var request: UUID?
    @State private var work: Task<Void, Never>?
    @State private var expiry: Task<Void, Never>?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            if let review {
                Text("Choose one attachment").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                if review.choices.isEmpty { Text("No attachment can be selected in this message.") }
                if review.blocked > 0 { Text("Some attachment names couldn’t be shown safely.").font(.caption) }
                ForEach(review.choices, id: \.path) { choice in
                    HStack {
                        Button { inspect(choice, within: review) } label: { Text(verbatim: choice.name) }
                            .disabled(request != nil || phase != .active)
                        if controls.lookup != nil {
                            Toggle(isOn: Binding(get: { checked.contains(choice.path) }, set: { setChecked(choice.path, $0) })) {
                                Text("Include in search")
                            }
                            .accessibilityLabel("Include \(choice.name) in search")
                            .toggleStyle(.checkbox)
                            .disabled(request != nil || phase != .active || (!checked.contains(choice.path) && checked.count >= 3))
                        }
                    }
                }
                if let lookup = controls.lookup, !review.choices.isEmpty {
                    attachmentSearch(review, lookup: lookup)
                }
                Button("Close attachment review") { clear() }
            } else {
                Button("Review attachments from this message") { begin() }.disabled(request != nil || phase != .active)
            }
            if request != nil { ProgressView("Opening the selected item…") }
            if let result {
                Text(verbatim: result.name).font(.headline)
                if result.status == .partialDocumentParts { StateNotice(text: "Some document parts are not shown.") }
                if let review, let choice, let pages = result.scanPages {
                    Menu("Read selected PDF page locally") {
                        ForEach(pages, id: \.self) { page in
                            Button("Page \(page)") { readScan(review, choice: choice, page: page) }
                        }
                    }.disabled(request != nil || phase != .active)
                } else if let review, let choice, result.status == .requiresOCR,
                          [".png", ".jpg", ".jpeg", ".heic"].contains(where: { choice.name.lowercased().hasSuffix($0) }) {
                    Button("Read text in this image locally") { readScan(review, choice: choice, page: nil) }
                        .disabled(request != nil || phase != .active)
                }
                if result.status == .unavailable { StateNotice(text: "Atlas couldn’t read this kind of attachment.") }
                if !result.text.isEmpty {
                    AttachmentPreviewFindView(text: result.text, truncated: result.truncated).id(choice?.path)
                }
                Text("This text is untrusted. It isn’t saved or sent to Ask.").font(.caption)
            }
            if let scan { AttachmentScanFindView(scan: scan.value, page: scan.page).id(scan.id) }
            if let notice { StateNotice(text: notice) }
        }
        .onChange(of: phase) { _, state in if state != .active { clear() } }
        .onDisappear { clear() }
    }

    private func attachmentSearch(_ review: SelectedMailAttachmentChoices, lookup: @escaping SelectedMailAttachmentControls.Lookup) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text("Search checked attachments").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text("Choose up to three. Atlas searches their readable preview text, not your whole mailbox.").font(.caption)
            TextField("Words to find", text: $query).textFieldStyle(.roundedBorder)
                .disabled(request != nil || phase != .active)
                .onChange(of: query) { _, _ in matches = nil }
            Button("Search checked attachments") { runLookup(review, lookup: lookup) }
                .disabled(checked.isEmpty || !canSearch || request != nil || phase != .active)
            if let matches {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        ForEach(matches.parts, id: \.path) { part in
                            Text(verbatim: part.name).font(.headline)
                            if part.status == .unavailable || part.status == .requiresOCR {
                                Text("No readable preview text was available to search.").font(.caption)
                            } else {
                                if part.status != .extracted || part.limited { Text("Search results cover only part of this attachment.").font(.caption) }
                                if part.matches.isEmpty { Text("No matching text in this preview.").font(.caption) }
                            }
                            ForEach(part.matches, id: \.line) { match in
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    if let page = match.page {
                                        Text(match.clipped ? "PDF page \(page) (excerpt)" : "PDF page \(page)").font(.caption)
                                    } else {
                                        Text(match.clipped ? "Preview line \(match.line) (excerpt)" : "Preview line \(match.line)").font(.caption)
                                    }
                                    Text(verbatim: match.text).textSelection(.enabled)
                                }
                            }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 240)
                if matches.remaining > 0 { Text("Some checked attachments weren’t searched. Search fewer at a time to try again.").font(.caption) }
            }
        }
    }

    private var canSearch: Bool {
        (1...120).contains(query.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count)
            && !query.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
    }

    private func setChecked(_ path: [Int], _ enabled: Bool) {
        guard request == nil, phase == .active else { return }
        if enabled, checked.count < 3 { checked.insert(path) }
        if !enabled { checked.remove(path) }
        matches = nil
    }

    private func runLookup(_ selected: SelectedMailAttachmentChoices, lookup: @escaping SelectedMailAttachmentControls.Lookup) {
        guard request == nil, phase == .active, review == selected, canSearch else { return }
        let choices = selected.choices.filter { checked.contains($0.path) }
        guard (1...3).contains(choices.count) else { return }
        let ticket = UUID(), literal = query.trimmingCharacters(in: .whitespacesAndNewlines)
        request = ticket
        matches = nil
        result = nil
        scan = nil
        notice = nil
        work = Task { @MainActor in
            do {
                let found = try await lookup(selected, choices, literal)
                guard !Task.isCancelled, request == ticket, phase == .active, review == selected else { return }
                request = nil
                work = nil
                matches = found
            } catch {
                guard request == ticket, phase == .active else { return }
                clear()
                notice = "Atlas couldn’t search these checked attachments under your current access. Open the message review to try again."
            }
        }
    }

    private func clear() {
        request = nil
        work?.cancel()
        work = nil
        expiry?.cancel()
        expiry = nil
        result = nil
        choice = nil
        scan = nil
        matches = nil
        checked = []
        query = ""
        notice = nil
        if let closing = review {
            review = nil
            let close = controls.close
            Task { await close(closing) }
        }
    }

    private func begin() {
        guard request == nil, review == nil, phase == .active else { return }
        let ticket = UUID()
        request = ticket
        notice = nil
        work = Task { @MainActor in
            do {
                let opened = try await controls.open()
                guard !Task.isCancelled, request == ticket, phase == .active else { await controls.close(opened); return }
                review = opened
                request = nil
                work = nil
                expiry = Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 180_000_000_000)
                    if !Task.isCancelled, review == opened { clear() }
                }
            } catch {
                guard request == ticket, phase == .active else { return }
                clear()
                notice = "Atlas couldn’t open attachments from this exact message under your current access."
            }
        }
    }

    private func inspect(_ choice: SelectedMailAttachmentChoices.Choice, within selected: SelectedMailAttachmentChoices) {
        guard request == nil, phase == .active, review == selected, selected.choices.contains(choice) else { return }
        let ticket = UUID()
        request = ticket
        result = nil
        self.choice = nil
        scan = nil
        notice = nil
        work = Task { @MainActor in
            do {
                let found = try await controls.preview(selected, choice)
                guard !Task.isCancelled, request == ticket, phase == .active, review == selected else { return }
                request = nil
                work = nil
                result = found
                self.choice = choice
            } catch {
                guard request == ticket, phase == .active else { return }
                clear()
                notice = "The attachment could not be verified. Open the message review again to try another item."
            }
        }
    }

    private func readScan(_ review: SelectedMailAttachmentChoices, choice: SelectedMailAttachmentChoices.Choice, page: Int?) {
        guard phase == .active, request == nil, self.review == review, self.choice == choice else { return }
        let ticket = UUID()
        request = ticket
        scan = nil
        notice = nil
        work = Task { @MainActor in
            do {
                let found = try await controls.readScan(review, choice, page)
                guard !Task.isCancelled, request == ticket, phase == .active, self.review == review, self.choice == choice else { return }
                request = nil
                work = nil
                scan = (UUID(), page, found)
            } catch {
                guard request == ticket, phase == .active else { return }
                clear()
                notice = "Atlas couldn’t confirm the scan under your current access. Nothing was imported."
            }
        }
    }

}
