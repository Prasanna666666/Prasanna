import AppKit
import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct LegacyVaultPanel: View {
    let source: URL?
    let kind: LegacyInventory.Kind?
    let inspectedSourceDigest: String?
    var importProject: (@MainActor (LegacyTaskProject) async -> Bool)? = nil
    var importProjectBatch: (@MainActor (URL, String, [LegacyTaskProject]) async -> Bool)? = nil
    var importCommitment: (@MainActor (LegacyCommitmentTask) async -> Bool)? = nil
    var importLibraryProject: (@MainActor (URL, String, LegacyLibraryProject, String) async -> Bool)? = nil
    var importEvent: (@MainActor (LegacyCalendarEvent) async -> Bool)? = nil
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var choosingVault = false
    @State private var recoveringOriginals = false
    @State private var recoveryCaseID: Int?
    @State private var choosingFolder = false
    @State private var vault: URL?
    @State private var phrase = ""
    @State private var confirmation = ""
    @State private var oldKey = ""
    @State private var outputName = "Atlas-legacy"
    @State private var request: UUID?
    @State private var receipt: LegacyVaultReceipt?
    @State private var coverage: LegacyInventory?
    @State private var financePreview: LegacyFinancePreview?
    @State private var confirmsFinanceImport = false
    @State private var importing = false
    @State private var table = ""
    @State private var page: LegacyVaultPage?
    @State private var note: LegacyFinanceNote?
    @State private var noteRequest: UUID?
    @State private var pendingProject: LegacyTaskProject?
    @State private var selectedProjects: [LegacyTaskProject] = []
    @State private var reviewsProjectGroup = false
    @State private var projectReviewRequest: UUID?
    @State private var commitmentReviewRequest: UUID?
    @State private var pendingCommitment: LegacyCommitmentTask?
    @State private var eventReviewRequest: UUID?
    @State private var caseRequest: UUID?
    @State private var checkedCase: LegacyLibraryProject?
    @State private var caseTitle = ""
    @State private var caseConfirmation = false
    @State private var taskPlan: LegacyTaskCopyPlan?
    @State private var taskPlanRequest: UUID?
    @State private var titleQuery = ""
    @State private var titleResults: LegacyVaultTitleSearch?
    @State private var titleSearchRequest: UUID?
    @State private var rememberedDigest: String?
    @State private var notice: String?

    private var ready: Bool {
        request == nil && !importing && (source != nil || vault != nil) && phrase.count >= 12 && BackupInspection.acceptsPhrase(phrase)
            && (source == nil || (phrase == confirmation && BackupInspection.acceptsPhrase(oldKey)))
    }

    private var reviewedWriteDigest: String? {
        let digest = source == nil ? rememberedDigest : inspectedSourceDigest
        guard let digest, digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
        return digest
    }

    private var validName: Bool {
        outputName.range(of: #"\A[A-Za-z0-9][A-Za-z0-9 _-]{0,63}\z"#, options: .regularExpression) != nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: source == nil ? "Open an encrypted legacy vault" : "Protect the whole old catalogue",
                       subtitle: "Copies the catalogue itself, including tables Atlas can’t import. Your original files, permissions and connected apps aren’t changed.")
            if source == nil {
                Button("Choose an Atlas vault…") { choosingVault = true }.disabled(request != nil)
                if let vault { LabeledContent("Selected vault", value: vault.lastPathComponent) }
            }
            if source != nil {
                SecureField("Old database key (if encrypted)", text: $oldKey)
            }
            SecureField("Vault recovery phrase", text: $phrase)
            if source != nil {
                SecureField("Repeat the new recovery phrase", text: $confirmation)
                Text("Use at least 12 characters. Keep this phrase separately. The vault can preserve the old database key, but Atlas can’t recover a forgotten vault phrase.").font(TextStyle.caption)
            }
            TextField("New filename without extension", text: $outputName)
            if source == nil {
                Text("An exact recovered copy is still encrypted if the old catalogue was encrypted. Keep it private. Verify or inspect the vault before recovering it.").font(TextStyle.caption)
            }
            if let receipt {
                LabeledContent(receipt.kind.title, value: ByteCountFormatter.string(fromByteCount: Int64(receipt.bytes), countStyle: .file))
                Text(verbatim: "SHA-256: " + receipt.digest).font(TextStyle.caption).textSelection(.enabled)
                if receipt.sourceKeyPreserved { Text("The old catalogue key is kept inside the encrypted vault.").font(TextStyle.caption) }
            }
            if let coverage {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.xs) {
                        ForEach(coverage.knownTables.keys.sorted(), id: \.self) { table in
                            LabeledContent(table, value: String(coverage.knownTables[table, default: 0]))
                        }
                        LabeledContent("Other tables, preserved without importing", value: String(coverage.otherTableCount))
                    }
                }.frame(maxHeight: 180)
                if coverage.kind == .finance { financeReview }
            }
            if source == nil, let coverage, reviewedWriteDigest != nil { tableBrowser(coverage) }
            if let note, phase == .active { notePreview(note) }
            if let checkedCase, phase == .active { caseProjectControls(checkedCase) }
            if let notice { StateNotice(text: notice) }
            HStack {
                if request != nil { ProgressView("Checking the exact catalogue…") }
                if importing { ProgressView("Checking and importing the reviewed Finance records…") }
                if source == nil {
                    Button("Verify file") { inspectVault(includeInventory: false) }.disabled(!ready)
                    Button("Inspect tables") { inspectVault(includeInventory: true) }.disabled(!ready)
                }
                Button(source == nil ? "Recover into a private folder…" : "Save in a private folder…") { choosingFolder = true }
                    .disabled(!ready || !validName || reviewedWriteDigest == nil)
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction).disabled(request != nil || importing)
            }
        }
        .padding(Space.xl).frame(width: 560)
        .disabled(request != nil || importing)
        .interactiveDismissDisabled(request != nil || importing)
        .fileImporter(isPresented: $choosingVault, allowedContentTypes: [.data]) { selection in
            clear()
            if case .success(let picked) = selection, picked.pathExtension.lowercased() == "atlasvault" { vault = picked }
            else { notice = "Choose a file ending in .atlasvault." }
        }
        .fileImporter(isPresented: $choosingFolder, allowedContentTypes: [.folder]) { selection in
            if case .success(let folder) = selection { writeVaultOrRecovery(to: folder) }
        }
        .confirmationDialog("Copy to Projects?", isPresented: Binding(
            get: { pendingProject != nil }, set: { if !$0 { pendingProject = nil } }
        ), presenting: pendingProject) { item in
            Button("Copy this task") { copyReviewedProject(item) }
        } message: { item in
            Text(verbatim: item.title + (item.dueOn.isEmpty ? "" : " · " + item.dueOn)
                 + (item.done ? " · Done" : " · Open")
                 + ". The old vault stays unchanged. No account is connected.")
        }
        .onChange(of: phase) { _, state in
            if state != .active { clearNote() }
            if state != .active { cancelProjectReview(); clearTitleSearch(); clearTaskPlan(); clearCaseProject() }
            if state == .background { clear() }
        }
        .onDisappear(perform: clear)
    }

    private func clear() {
        clearNote()
        cancelProjectReview()
        clearTitleSearch()
        clearTaskPlan()
        clearCaseProject()
        request = nil
        vault = nil
        recoveringOriginals = false
        recoveryCaseID = nil
        phrase = ""
        confirmation = ""
        oldKey = ""
        receipt = nil
        coverage = nil
        financePreview = nil
        confirmsFinanceImport = false
        table = ""
        page = nil
        rememberedDigest = nil
        notice = nil
    }

    private func clearNote() {
        if let noteRequest, request == noteRequest { request = nil }
        noteRequest = nil
        note = nil
    }

    private var financeReview: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            LegacyFinancePreviewSummary(preview: financePreview)
            if source == nil, let preview = financePreview, preview.mappingReconciled, preview.mappedRows > 0 {
                Button("Import reviewed Finance records…") { confirmsFinanceImport = true }
                    .disabled(!ready)
                    .confirmationDialog("Import \(preview.mappedRows) reviewed Finance records?", isPresented: $confirmsFinanceImport) {
                        Button("Import reviewed records") { importReviewedFinance() }
                        Button("Cancel", role: .cancel) { phrase = "" }
                    } message: {
                        Text("Atlas will unlock and recheck this exact database. The vault stays unchanged. No account is connected and conflicting records aren’t overwritten.")
                    }
            }
        }
    }

    private func importReviewedFinance() {
        guard ready, phase != .background, source == nil, let vault,
              let preview = financePreview, preview.mappingReconciled else { return }
        let entered = phrase
        phrase = ""
        notice = nil
        coverage = nil
        financePreview = nil
        page = nil
        importing = true
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                Launcher.importReviewedLegacyFinance(vault, key: "", phrase: entered, preview: preview)
            }.value
            importing = false
            notice = result.message
        }
    }

    private func tableBrowser(_ inventory: LegacyInventory) -> some View {
        let options = inventory.knownTables.keys.filter { LegacyVaultPage.tables(for: inventory.kind).contains($0) }.sorted()
        return VStack(alignment: .leading, spacing: Space.sm) {
            if !options.isEmpty {
                Picker("Legacy metadata table", selection: $table) {
                    Text("Choose a table").tag("")
                    ForEach(options, id: \.self) { Text($0.replacingOccurrences(of: "_", with: " ")).tag($0) }
                }
                .onChange(of: table) { _, _ in page = nil; clearNote(); cancelProjectReview(); clearCaseProject() }
                Button("Read first page") { browse(offset: 0) }.disabled(!ready || !options.contains(table))
            }
            if source == nil, let vault, let digest = reviewedWriteDigest, [.library, .images, .aperture].contains(coverage.kind) {
                Button("Recover originals from this vault…") { recoveryCaseID = nil; recoveringOriginals = true }
                    .disabled(importing || request != nil || phase != .active)
                    .sheet(isPresented: $recoveringOriginals) {
                        VStack(alignment: .leading, spacing: Space.sm) {
                            LegacyRecoveryPanel(source: vault, kind: coverage.kind, vaultDigest: digest, caseID: recoveryCaseID)
                            Button("Done") { recoveringOriginals = false }
                        }
                        .padding(Space.xl).frame(minWidth: 450)
                        .atlasForegroundPrivacy(always: true)
                    }
            }
            if LegacyVaultTitleSearch.tables.contains(table) { titleSearchControls(coverage) }
            if coverage.kind == .finance, table == "tasks", importProject != nil { taskPlanControls }
            if let pendingCommitment, table == "tasks" { commitmentPreview(pendingCommitment) }
            if coverage.kind == .finance, table == "events", importEvent != nil {
                Text("Only confirmed sports and events with an exact time and time offset at both ends can be copied. Other entries stay in the vault.")
                    .font(TextStyle.caption)
            }
            if let page {
                Text(page.total == 0 ? "No rows in this table." : "Showing \(page.offset + 1)–\(page.offset + page.rows.count) of \(page.total) legacy rows.")
                    .font(TextStyle.caption)
                if page.fieldsNotShown > 0 { Text("Some private or unsupported fields remain only in the sealed catalogue.").font(TextStyle.caption) }
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        ForEach(page.rows.indices, id: \.self) { row in
                            archiveTableRow(page, row: row)
                            Divider()
                        }
                    }
                }.frame(maxHeight: 180)
                if importProjectBatch != nil, page.table == "tasks" { projectBatchControls }
                HStack {
                    if let previous = page.previous { Button("Previous rows") { browse(offset: previous) }.disabled(!ready) }
                    if let next = page.next { Button("Next rows") { browse(offset: next) }.disabled(!ready) }
                }
            }
        }
    }

    private func archiveTableRow(_ page: LegacyVaultPage, row: Int) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            VStack(alignment: .leading) {
                ForEach(page.columns.indices, id: \.self) { column in
                    let cell = page.rows[row][column]
                    LabeledContent(page.columns[column].replacingOccurrences(of: "_", with: " ")) {
                        Text(verbatim: (cell.text ?? "Not shown") + (cell.partial ? " (partial)" : ""))
                    }
                }
            }.accessibilityElement(children: .combine)
            if importProject != nil, let item = LegacyTaskProject.reviewedRow(page, row: row) {
                Button("Copy this task to Projects…") { pendingProject = item }
                    .disabled(!ready || phase != .active)
            }
            if importProjectBatch != nil, let item = LegacyTaskProject.reviewedRow(page, row: row) {
                let selected = selectedProjects.contains(item)
                Button(selected ? "Remove from project batch" : "Choose for project batch") {
                    if selected { selectedProjects.removeAll { $0 == item } }
                    else { selectedProjects.append(item) }
                }
                .disabled(!ready || phase != .active || (!selected && selectedProjects.count >= LegacyTaskProject.maxBatch))
                .accessibilityLabel((selected ? "Remove " : "Choose ") + item.title)
            }
            if importCommitment != nil, let task = LegacyCommitmentTask.reviewedRow(page, row: row) {
                Button("Review linked task for Commitments…") { reviewCommitment(task) }
                    .disabled(!ready || phase != .active)
            }
            if importEvent != nil, let event = LegacyCalendarEvent.reviewedRow(page, row: row) {
                LegacyEventCopyChoice(event: event, allowed: ready && phase == .active) { copyReviewedEvent(event) }
            }
            if let id = archiveRowID(page, row) {
                if page.kind == .finance, page.table == "notes" {
                    Button("Read note \(id) privately") { showNote(id) }.disabled(!ready || phase != .active)
                }
                if page.kind == .library, page.table == "cases" {
                    Button("Read old case summary \(id) privately") { showNote(id, libraryCase: true) }
                        .disabled(!ready || phase != .active)
                    if source == nil, reviewedWriteDigest != nil {
                        if importLibraryProject != nil {
                            Button("Review case \(id) for Projects") { prepareCaseProject(id) }.disabled(!ready || phase != .active)
                        }
                        Button("Recover all case \(id) originals…") { recoveryCaseID = id; recoveringOriginals = true }
                            .disabled(!ready || phase != .active)
                    }
                }
            }
        }
    }

    private func caseProjectControls(_ item: LegacyLibraryProject) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text("Case \(item.caseID) has \(item.catalogueMembers) file references. This only copies a reference into Projects, not summaries or files.")
                .font(.caption)
            TextField("Name this new project", text: $caseTitle)
                .onChange(of: caseTitle) { _, _ in caseConfirmation = false }
            Button("Copy this case reference to Projects…") { caseConfirmation = true }
                .disabled(!ready || phase != .active || item.draft(title: caseTitle) == nil)
                .confirmationDialog("Copy case \(item.caseID) to Projects?", isPresented: $caseConfirmation) {
                    Button("Copy reference") { copyCaseProject(item, title: caseTitle) }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text(verbatim: caseTitle + "\nThe original stays unchanged. No files are restored or indexed.")
                }
        }
    }

    private func clearCaseProject() {
        if let caseRequest, request == caseRequest { request = nil }
        caseRequest = nil
        checkedCase = nil
        caseTitle = ""
        caseConfirmation = false
    }

    private func prepareCaseProject(_ id: Int) {
        guard ready, phase == .active, NSApplication.shared.isActive, let vault, let digest = reviewedWriteDigest,
              let page, page.table == "cases", page.kind == .library,
              page.rows.indices.contains(where: { archiveRowID(page, $0) == id }) else { return }
        clearCaseProject()
        let token = UUID(), entered = phrase
        request = token
        caseRequest = token
        notice = nil
        Task { @MainActor in
            let checked = await Task.detached { Launcher.verifyLegacyLibraryProject(vault, phrase: entered, id: id, digest: digest) }.value
            guard request == token, caseRequest == token, self.page == page, self.vault == vault,
                  phase == .active, NSApplication.shared.isActive, reviewedWriteDigest == digest else { return }
            request = nil
            caseRequest = nil
            checkedCase = checked
            if checked == nil { notice = "This case’s exact file references couldn’t be verified. Nothing was copied." }
        }
    }

    private func copyCaseProject(_ item: LegacyLibraryProject, title: String) {
        guard checkedCase == item, caseTitle == title, item.draft(title: title) != nil,
              let copy = importLibraryProject, let vault, let page, page.table == "cases", ready,
              phase == .active, NSApplication.shared.isActive, reviewedWriteDigest == item.digest else { return }
        let token = UUID(), entered = phrase
        phrase = ""
        request = token
        caseRequest = token
        notice = nil
        Task { @MainActor in
            guard request == token, caseRequest == token, self.page == page, self.vault == vault,
                  phase == .active, NSApplication.shared.isActive, checkedCase == item, caseTitle == title,
                  reviewedWriteDigest == item.digest else { return }
            let saved = await copy(vault, entered, item, title)
            guard request == token, caseRequest == token, phase == .active else { return }
            clearCaseProject()
            notice = saved ? "Copied the case reference to Projects. The vault was not changed." : "Atlas couldn’t confirm a new copy. Check Projects before trying again."
        }
    }

    private var taskPlanControls: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Button("Check which tasks can be copied") { previewTaskPlan() }.disabled(!ready || phase != .active)
            if let taskPlan {
                Text("Checked \(taskPlan.inspected) old tasks. \(taskPlan.eligible) can be copied as Projects. Nothing has been copied.")
                if taskPlan.limited { Text("Some tasks were beyond this check’s limit. They haven’t been assessed.") }
                if taskPlan.stayed > 0 { Text("Keep \(taskPlan.stayed) in the archive:") }
                ForEach(taskPlan.keptLines, id: \.self) { Text($0) }
                if taskPlan.eligible > 0 { Text("Review one row, or choose several tasks to copy together. Existing projects won’t be replaced.") }
            }
        }.font(TextStyle.caption)
    }

    private func clearTaskPlan() {
        if let taskPlanRequest, request == taskPlanRequest { request = nil }
        taskPlanRequest = nil
        taskPlan = nil
    }

    private func previewTaskPlan() {
        guard ready, phase == .active, table == "tasks", coverage?.kind == .finance,
              let vault, let digest = reviewedWriteDigest else { return }
        let ticket = UUID(), entered = phrase
        request = ticket
        taskPlanRequest = ticket
        taskPlan = nil
        notice = nil
        Task { @MainActor in
            let plan = await Task.detached(priority: .userInitiated) {
                Launcher.previewLegacyFinanceTaskPlan(vault, phrase: entered, digest: digest)
            }.value
            guard request == ticket, taskPlanRequest == ticket, phase == .active, self.vault == vault,
                  table == "tasks", reviewedWriteDigest == digest else {
                if taskPlanRequest == ticket { clearTaskPlan() }
                return
            }
            request = nil
            taskPlanRequest = nil
            taskPlan = plan
            if plan == nil { notice = "This vault’s task format could not be checked. The archive was not changed." }
        }
    }

    private func titleSearchControls(_ inventory: LegacyInventory) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            HStack {
                TextField("Search old titles or names", text: $titleQuery).onChange(of: titleQuery) { titleResults = nil }
                Button("Find in this table") { findTitles(kind: inventory.kind) }
                    .disabled(!ready || phase != .active || !LegacyVaultTitleSearch.accepts(titleQuery))
            }
            if let report = titleResults {
                Text(report.found.isEmpty ? "No matching titles in the rows checked." : "\(report.found.count) matching rows.")
                    .font(TextStyle.caption)
                if report.partial { Text("Search reached its review limit. More matching titles may be available.").font(TextStyle.caption) }
                if !report.found.isEmpty {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.xs) {
                            ForEach(report.found) { hit in
                                Button { browse(offset: hit.offset) } label: { Text(verbatim: hit.label) }
                                    .disabled(!ready || phase != .active)
                                    .accessibilityHint("Opens the archived table page for this match.")
                            }
                        }
                    }.frame(maxHeight: 140)
                }
            }
        }
    }

    private func clearTitleSearch() {
        if let titleSearchRequest, request == titleSearchRequest { request = nil }
        titleSearchRequest = nil
        titleResults = nil
        titleQuery = ""
    }

    private func findTitles(kind: LegacyInventory.Kind) {
        guard ready, phase == .active, let vault, let digest = reviewedWriteDigest, coverage?.kind == kind,
              LegacyVaultTitleSearch.tables.contains(table), LegacyVaultTitleSearch.accepts(titleQuery) else { return }
        let ticket = UUID(), selected = table, entered = phrase, query = titleQuery
        request = ticket
        titleSearchRequest = ticket
        titleResults = nil
        notice = nil
        Task { @MainActor in
            let report = await Task.detached(priority: .userInitiated) {
                Launcher.searchLegacyVaultTitles(vault, phrase: entered, table: selected, kind: kind, title: query, digest: digest)
            }.value
            guard request == ticket, titleSearchRequest == ticket, phase == .active, self.vault == vault,
                  table == selected, reviewedWriteDigest == digest, titleQuery == query else {
                if titleSearchRequest == ticket { clearTitleSearch() }
                return
            }
            request = nil
            titleSearchRequest = nil
            titleResults = report
            if report == nil { notice = "Atlas couldn’t check titles in this table. It may have no searchable title field, or the vault may have changed." }
        }
    }

    private func browse(offset: Int) {
        guard ready, let vault, let expected = reviewedWriteDigest, let inspected = coverage,
              LegacyVaultPage.tables(for: inspected.kind).contains(table) else { return }
        clearNote()
        cancelProjectReview(keepBatchSelection: !selectedProjects.isEmpty && selectedProjects.allSatisfy { $0.digest == expected } && table == "tasks")
        let current = UUID(), selected = table, entered = phrase
        request = current
        page = nil
        notice = nil
        Task { @MainActor in
            let found = await Task.detached(priority: .userInitiated) {
                Launcher.browseLegacyVault(vault, phrase: entered, table: selected, offset: offset, digest: expected)
            }.value
            guard request == current, phase != .background, self.vault == vault, table == selected else { return }
            request = nil
            page = found.flatMap { $0.kind == inspected.kind ? $0 : nil }
            if page == nil {
                cancelProjectReview()
                rememberedDigest = nil
                coverage = nil
                financePreview = nil
                notice = "Atlas couldn’t confirm that page belongs to the reviewed vault. Inspect the vault again before reading more."
            }
        }
    }

    private func cancelProjectReview(keepBatchSelection: Bool = false) {
        pendingProject = nil
        if !keepBatchSelection { selectedProjects = [] }
        reviewsProjectGroup = false
        pendingCommitment = nil
        if let commitmentReviewRequest, request == commitmentReviewRequest { request = nil }
        commitmentReviewRequest = nil
        if let projectReviewRequest, request == projectReviewRequest { request = nil }
        projectReviewRequest = nil
        if let eventReviewRequest, request == eventReviewRequest { request = nil }
        eventReviewRequest = nil
    }

    private var projectBatchControls: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            if reviewsProjectGroup {
                ForEach(selectedProjects, id: \.id) { item in
                    Text(verbatim: item.title + (item.dueOn.isEmpty ? "" : " · " + item.dueOn) + (item.done ? " · Done" : " · Open"))
                }
                Text("Copies all of these projects together, or none. It won’t replace an existing project.")
                HStack {
                    Button("Copy these projects", action: copyReviewedProjectBatch).disabled(!ready || phase != .active)
                    Button("Back to selection") { reviewsProjectGroup = false }
                }
            } else if !selectedProjects.isEmpty {
                HStack {
                    if (2...LegacyTaskProject.maxBatch).contains(selectedProjects.count) {
                        Button("Review \(selectedProjects.count) projects…") { reviewsProjectGroup = true }
                            .disabled(!ready || phase != .active)
                    } else {
                        Text("1 project selected. Choose another task to copy them together.")
                    }
                    Button("Clear project selection") { selectedProjects = [] }
                }
            }
        }.font(.caption)
    }

    private func copyReviewedProjectBatch() {
        let items = selectedProjects
        guard ready, reviewsProjectGroup, phase == .active, NSApplication.shared.isActive, let vault,
              let importProjectBatch, let page, page.table == "tasks", table == page.table,
              (2...LegacyTaskProject.maxBatch).contains(items.count), reviewedWriteDigest == page.digest,
              items.allSatisfy({ $0.digest == page.digest })
        else { return }
        let ticket = UUID(), entered = phrase
        phrase = ""
        request = ticket
        projectReviewRequest = ticket
        notice = nil
        Task { @MainActor in
            guard request == ticket, projectReviewRequest == ticket, phase == .active, NSApplication.shared.isActive,
                  self.vault == vault, self.page == page, table == page.table, reviewedWriteDigest == page.digest,
                  selectedProjects == items else {
                if projectReviewRequest == ticket { cancelProjectReview() }
                return
            }
            let saved = await importProjectBatch(vault, entered, items)
            guard request == ticket, phase == .active else { return }
            cancelProjectReview()
            notice = saved ? "Copied \(items.count) projects. The vault was not changed." : "Atlas couldn’t confirm the copy. Check Projects before trying again."
        }
    }

    private func copyReviewedProject(_ item: LegacyTaskProject) {
        guard ready, phase == .active, NSApplication.shared.isActive, let importProject, let vault,
              let page, page.table == table, reviewedWriteDigest == item.digest,
              page.rows.indices.contains(where: { LegacyTaskProject.reviewedRow(page, row: $0) == item }) else { return }
        let ticket = UUID(), entered = phrase
        phrase = ""
        pendingProject = nil
        notice = nil
        request = ticket
        projectReviewRequest = ticket
        Task { @MainActor in
            let fresh = await Task.detached(priority: .userInitiated) {
                Launcher.verifyLegacyFinanceTask(vault, phrase: entered, expecting: item)
            }.value
            guard request == ticket, projectReviewRequest == ticket, self.vault == vault, self.page == page,
                  table == "tasks", phase == .active, NSApplication.shared.isActive, reviewedWriteDigest == item.digest else {
                if projectReviewRequest == ticket { cancelProjectReview() }
                return
            }
            projectReviewRequest = nil
            guard fresh == item else {
                request = nil
                notice = "Atlas couldn’t check the exact archived task again. Nothing was copied."
                return
            }
            let saved = await importProject(item)
            guard request == ticket else { return }
            request = nil
            if phase == .active {
                notice = saved ? "Copied to Projects. The vault was not changed." : "Atlas couldn’t confirm a new copy. Check Projects before trying again."
            }
        }
    }

    private func copyReviewedEvent(_ item: LegacyCalendarEvent) {
        guard ready, phase == .active, NSApplication.shared.isActive, let importEvent, let vault,
              let page, page.table == table, reviewedWriteDigest == item.digest,
              page.rows.indices.contains(where: { LegacyCalendarEvent.reviewedRow(page, row: $0) == item }) else { return }
        let ticket = UUID(), entered = phrase
        phrase = ""
        request = ticket
        eventReviewRequest = ticket
        notice = nil
        Task { @MainActor in
            let fresh = await Task.detached(priority: .userInitiated) {
                Launcher.verifyLegacyFinanceEvent(vault, phrase: entered, expecting: item)
            }.value
            guard request == ticket, eventReviewRequest == ticket, self.vault == vault, self.page == page,
                  table == "events", reviewedWriteDigest == item.digest,
                  phase == .active, NSApplication.shared.isActive else {
                if eventReviewRequest == ticket { cancelProjectReview() }
                return
            }
            eventReviewRequest = nil
            guard fresh == item else {
                request = nil
                notice = "Atlas couldn’t recheck the archived event. Nothing was copied."
                return
            }
            let saved = await importEvent(item)
            guard request == ticket, phase == .active else { return }
            request = nil
            notice = saved ? "Copied to your local Calendar. Nothing was sent." : "Atlas couldn’t confirm the copy. Check your local Calendar before trying again."
        }
    }

    private func commitmentPreview(_ item: LegacyCommitmentTask) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text("Review local commitment").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text(verbatim: item.title)
            LabeledContent("Person", value: item.person)
            LabeledContent("Due", value: item.dueOn.isEmpty ? "No due date" : item.dueOn)
            LabeledContent("Status", value: item.done ? "Done" : "Open")
            Text("The vault stays unchanged. This copy does not connect Contacts, schedule a message or send anything.").font(.caption)
            Button("Copy to local Commitments") { copyReviewedCommitment(item) }
                .disabled(!ready || phase != .active)
            Button("Cancel") { pendingCommitment = nil }
        }
        .atlasForegroundPrivacy(always: true)
    }

    private func reviewCommitment(_ selection: LegacyCommitmentTask.Selection) {
        guard ready, phase == .active, NSApplication.shared.isActive, let vault, let page,
              reviewedWriteDigest == selection.digest, page.rows.indices.contains(where: {
                  LegacyCommitmentTask.reviewedRow(page, row: $0) == selection
              })
        else { return }
        let ticket = UUID(), entered = phrase
        pendingCommitment = nil
        notice = nil
        request = ticket
        commitmentReviewRequest = ticket
        Task { @MainActor in
            let found = await Task.detached(priority: .userInitiated) {
                Launcher.previewLegacyFinanceCommitment(vault, phrase: entered, selection: selection)
            }.value
            guard request == ticket, commitmentReviewRequest == ticket, self.vault == vault, self.page == page,
                  phase == .active, NSApplication.shared.isActive, reviewedWriteDigest == selection.digest
            else { return }
            request = nil
            commitmentReviewRequest = nil
            pendingCommitment = found
            if found == nil { notice = "This linked task can’t be copied as a local commitment. It remains in the vault." }
        }
    }

    private func copyReviewedCommitment(_ item: LegacyCommitmentTask) {
        guard ready, pendingCommitment == item, phase == .active, NSApplication.shared.isActive,
              let importCommitment, let vault, let page, reviewedWriteDigest == item.digest,
              page.rows.indices.contains(where: { LegacyCommitmentTask.reviewedRow(page, row: $0) == item.selection })
        else { return }
        let ticket = UUID(), entered = phrase
        phrase = ""
        pendingCommitment = nil
        notice = nil
        request = ticket
        commitmentReviewRequest = ticket
        Task { @MainActor in
            let fresh = await Task.detached(priority: .userInitiated) {
                Launcher.previewLegacyFinanceCommitment(vault, phrase: entered, selection: item.selection)
            }.value
            guard request == ticket, commitmentReviewRequest == ticket, self.vault == vault, self.page == page,
                  phase == .active, NSApplication.shared.isActive, reviewedWriteDigest == item.digest
            else { return }
            guard fresh == item else {
                request = nil
                commitmentReviewRequest = nil
                notice = "The exact linked task couldn’t be confirmed. Nothing was copied."
                return
            }
            let saved = await importCommitment(item)
            guard request == ticket, phase == .active else { return }
            request = nil
            commitmentReviewRequest = nil
            notice = saved ? "Copied to your local Commitments. No message was sent." : "Atlas couldn’t confirm the copy. Check Commitments before trying again."
        }
    }

    private func archiveRowID(_ page: LegacyVaultPage, _ row: Int) -> Int? {
        guard let column = page.columns.firstIndex(of: "id"), !page.rows[row][column].partial,
              let text = page.rows[row][column].text, let id = Int(text), id > 0 else { return nil }
        return id
    }

    private func notePreview(_ note: LegacyFinanceNote) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(note.archiveExcerpt == "library_case" ? "Archived case summary \(note.id)" : "Archived Finance note \(note.id)")
                .font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text(note.archiveExcerpt == "library_case"
                 ? "This was generated by the old app and hasn’t been verified. Atlas doesn’t import it, use it for answers, or open its sources."
                 : "Read-only text from the exact selected vault. Nothing is imported or sent.").font(TextStyle.caption)
            ScrollView {
                Text(verbatim: note.body).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }.frame(maxHeight: 180)
            Button("Close archive preview", action: clearNote)
        }
    }

    private func showNote(_ id: Int, libraryCase: Bool = false) {
        let expectedKind: LegacyInventory.Kind = libraryCase ? .library : .finance
        let expectedTable = libraryCase ? "cases" : "notes"
        guard ready, phase == .active, source == nil, let vault, let digest = reviewedWriteDigest,
              coverage?.kind == expectedKind, table == expectedTable,
              let page, page.digest == digest, page.kind == expectedKind, page.table == expectedTable,
              page.rows.indices.contains(where: { archiveRowID(page, $0) == id }) else { return }
        let entered = phrase, ticket = UUID()
        phrase = ""
        clearNote()
        noteRequest = ticket
        request = ticket
        notice = nil
        Task { @MainActor in
            let result = await Task.detached(priority: .userInitiated) {
                libraryCase
                    ? Launcher.readLegacyLibraryCase(vault, phrase: entered, id: id, digest: digest)
                    : Launcher.readLegacyFinanceNote(vault, phrase: entered, id: id, digest: digest)
            }.value
            guard request == ticket, noteRequest == ticket, phase == .active, self.vault == vault,
                  reviewedWriteDigest == digest, table == expectedTable, self.page == page else { return }
            request = nil
            noteRequest = nil
            note = result
            if result == nil { notice = "Atlas couldn’t open this exact archive item. It may be empty, altered, unreadable, or too large. It stays in the archive." }
        }
    }

    private func inspectVault(includeInventory: Bool) {
        guard ready, let vault else { return }
        clearNote()
        let current = UUID(), entered = phrase
        phrase = ""
        receipt = nil
        coverage = nil
        rememberedDigest = nil
        financePreview = nil
        page = nil
        table = ""
        notice = nil
        request = current
        Task { @MainActor in
            if includeInventory {
                let (found, preview) = await Task.detached(priority: .userInitiated) {
                    let found = Launcher.inspectLegacyVault(vault, phrase: entered)
                    guard case .inspected(let inventory) = found else { return (found, nil as LegacyFinancePreview?) }
                    return (found, Launcher.previewLegacyFinance(vault, key: "", phrase: entered, inventory: inventory))
                }.value
                guard request == current, phase != .background else { return }
                if case .inspected(let inventory) = found {
                    coverage = inventory
                    rememberedDigest = inventory.databaseDigest
                    financePreview = preview
                    notice = "The catalogue was checked in temporary private storage. Nothing was imported."
                } else {
                    notice = "Atlas couldn’t inspect the vault. Check the recovery phrase and whether the file is intact."
                }
            } else {
                let found = await Task.detached(priority: .userInitiated) { Launcher.verifyLegacyVault(vault, phrase: entered) }.value
                guard request == current, phase != .background else { return }
                receipt = found
                rememberedDigest = found?.digest
                notice = found == nil ? "Atlas couldn’t authenticate the whole vault." : "The entire vault authenticated. Nothing was recovered."
            }
            request = nil
        }
    }

    private func writeVaultOrRecovery(to folder: URL) {
        guard ready, validName, let reviewed = reviewedWriteDigest else { return }
        let current = UUID(), entered = phrase, key = oldKey, selected = source ?? vault, expected = kind
        guard let selected, source == nil || kind != nil else { return }
        let sealing = source != nil
        let destination = folder.appendingPathComponent(outputName).appendingPathExtension(sealing ? "atlasvault" : "sqlite")
        phrase = ""
        confirmation = ""
        oldKey = ""
        receipt = nil
        coverage = nil
        rememberedDigest = nil
        notice = nil
        request = current
        Task { @MainActor in
            let found = await Task.detached(priority: .userInitiated) {
                if let expected, sealing {
                    return Launcher.sealLegacyCatalogue(selected, folder: folder, destination: destination, oldKey: key, phrase: entered, kind: expected, reviewed: reviewed)
                }
                return Launcher.recoverLegacyCatalogue(selected, folder: folder, destination: destination, phrase: entered, reviewed: reviewed)
            }.value
            guard request == current, phase != .background else { return }
            request = nil
            switch found {
            case .saved(let verified):
                receipt = verified
                notice = sealing ? "Saved and verified the encrypted catalogue. No source was enabled." : "Recovered the exact original catalogue. No source was enabled."
            case .changed:
                notice = "The catalogue changed after the check. Nothing was saved. Verify it again first."
            case .unavailable:
                notice = "Atlas couldn’t confirm the file was saved. Check the folder before retrying. It must be private and the name must be new."
            }
        }
    }
}


private struct LegacyEventCopyChoice: View {
    let event: LegacyCalendarEvent
    let allowed: Bool
    let copy: @MainActor () -> Void
    @Environment(\.scenePhase) private var phase
    @State private var confirming = false

    var body: some View {
        Button("Copy this event to local Calendar…") { confirming = true }
            .disabled(!allowed || phase != .active)
            .confirmationDialog("Copy to local Calendar?", isPresented: $confirming) {
                Button("Copy on this Mac", action: copy)
            } message: {
                Text(verbatim: "\(event.title) · \(event.starts) to \(event.ends). The vault stays unchanged. No invitation or synced event is created.")
            }
            .onChange(of: allowed) { _, value in if !value { confirming = false } }
            .onChange(of: phase) { _, value in if value != .active { confirming = false } }
    }
}
