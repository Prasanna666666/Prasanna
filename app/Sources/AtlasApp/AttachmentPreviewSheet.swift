import AtlasKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

/// Untrusted attachment output is display-only, outside the question, tool and index pipelines.
struct AttachmentPreviewSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var snapshot: Data?
    @State private var listed: AttachmentPreviewWorker.Reply?
    @State private var result: AttachmentPreviewWorker.Reply?
    @State private var scan: (id: UUID, page: Int?, value: IngredientPhoto.Scan)?
    @State private var work: Task<Void, Never>?
    @State private var notice: String?

    private var busy: Bool { work != nil }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Review an email attachment", subtitle: "Choose an exported .eml file and then one attachment. Atlas doesn’t open Mail, save this preview or send it to the model.")
            Text("Read the text as untrusted. Links and anything asking you to take an action are shown as plain text.").font(.caption)
            HStack {
                Button("Choose exported email…") { clear(); choosing = true }.disabled(busy)
                Button("Clear preview") { clear() }.disabled(snapshot == nil && !busy)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if busy { ProgressView("Reading selected data…") }
            if let notice { StateNotice(text: notice, style: .warning) }
            if let listed {
                let choices = listed.choices ?? []
                if choices.isEmpty { Text("No attachment can be selected in this email.") }
                if let blocked = listed.blocked, blocked > 0 { Text("Some attachment labels were unsafe and aren’t shown.") }
                ScrollView {
                    VStack(alignment: .leading) {
                        ForEach(choices) { choice in
                            Button { inspect(choice) } label: { Text(verbatim: choice.name) }.disabled(busy)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 140)
            }
            if let result, result.status != "refused" {
                if let name = result.name { Text(verbatim: name).font(.headline) }
                if result.status == "partial_document_parts" {
                    StateNotice(text: [".xlsx", ".ods"].contains(result.format ?? "")
                        ? "This preview shows supported cell values. It leaves out formulas, hidden rows or sheets, and unsupported formatting."
                        : "Only readable document text is shown. Atlas didn’t read every part.", style: .warning)
                }
                if let text = result.text, !text.isEmpty {
                    AttachmentPreviewFindView(text: text, truncated: result.more_text == true).id(result.path)
                } else if result.status != "ocr_required" {
                    Text("No usable text was available for preview.")
                }
                if let pages = result.scan_pages, !pages.isEmpty {
                    Menu("Read a scanned PDF page locally") {
                        ForEach(pages, id: \.self) { page in
                            Button("Page \(page)") { readScan(result, page: page) }
                        }
                    }.disabled(busy)
                } else if result.scan_bytes != nil, [".png", ".jpg", ".jpeg", ".heic"].contains(result.format ?? "") {
                    Button("Read text in this image locally") { readScan(result, page: nil) }.disabled(busy)
                }
            }
            if let scan { AttachmentScanFindView(scan: scan.value, page: scan.page).id(scan.id) }
        }
        .padding(Space.lg).frame(width: 580)
        .fileImporter(isPresented: $choosing, allowedContentTypes: [UTType(filenameExtension: "eml") ?? .data]) { selection in
            if case .success(let url) = selection { choose(url) }
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active && !choosing { clear() } }
        .onDisappear { clear() }
    }

    private func clear() {
        work?.cancel()
        work = nil; snapshot = nil; listed = nil; result = nil; scan = nil; notice = nil
    }

    private func choose(_ url: URL) {
        clear()
        work = Task {
            let worker = Task.detached(priority: .userInitiated) {
                let raw = try AttachmentPreviewWorker.snapshot(url)
                return (raw, try AttachmentPreviewWorker.list(raw))
            }
            let outcome = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled else { return }
            work = nil
            if case .success(let (raw, reply)) = outcome, reply.status == "listed" {
                snapshot = raw; listed = reply
            } else {
                notice = "This exported email couldn’t be read safely. Choose an .eml file no larger than 6 MB."
            }
        }
    }

    private func inspect(_ choice: AttachmentPreviewWorker.Reply.Choice) {
        guard !busy, scenePhase == .active, let snapshot else { return }
        result = nil; scan = nil; notice = nil
        work = Task {
            let worker = Task.detached(priority: .userInitiated) { try AttachmentPreviewWorker.preview(snapshot, choice: choice) }
            let outcome = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled else { return }
            work = nil
            if case .success(let reply) = outcome, reply.status != "refused" { result = reply }
            else { notice = "This attachment was refused. Atlas didn’t open, run or import it." }
        }
    }

    private func readScan(_ reply: AttachmentPreviewWorker.Reply, page: Int?) {
        guard !busy, scenePhase == .active, let encoded = reply.scan_bytes else { return }
        if let page {
            guard reply.format == ".pdf", reply.scan_pages?.contains(page) == true else { return }
        } else {
            guard [".png", ".jpg", ".jpeg", ".heic"].contains(reply.format ?? "") else { return }
        }
        scan = nil; notice = nil
        work = Task {
            let worker = Task.detached(priority: .userInitiated) {
                guard let image = Data(base64Encoded: encoded), image.count <= 2_000_000,
                      AttachmentPreviewWorker.digest(image) == reply.payload_digest else {
                    throw AttachmentPreviewWorker.Failure.responseChanged
                }
                if let page { return try IngredientPhoto.previewAttachmentPDF(image, pageNumber: page).scan }
                return try IngredientPhoto.previewAttachmentImage(image).scan
            }
            let outcome = await withTaskCancellationHandler { await worker.result } onCancel: { worker.cancel() }
            guard !Task.isCancelled else { return }
            work = nil
            if case .success(let text) = outcome { scan = (UUID(), page, text) }
            else { notice = "Atlas couldn’t confirm readable text. Nothing was imported." }
        }
    }
}
