import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct GoalPlanSheet: View {
    private struct ReviewedFile: Sendable {
        let path: URL
        let text: String
        let digest: String
        let rawDigest: String
        let version: SelectedFileSnapshot.Version

        static func pick(_ file: URL) async -> ReviewedFile? {
            guard let url = await SpotlightFileLookup.checkedFile(file),
                  let data = try? SelectedFileSnapshot.readVersioned(url, maxBytes: ContextExcerpt.byteLimit),
                  let value = String(data: data.data, encoding: .utf8), let text = ContextExcerpt.acceptSelection([value]) else { return nil }
            return ReviewedFile(path: url, text: text, digest: AttachmentPreviewWorker.digest(Data(text.utf8)),
                                rawDigest: AttachmentPreviewWorker.digest(data.data), version: data.version)
        }

        func unchanged() async -> Bool {
            guard let url = await SpotlightFileLookup.checkedFile(path),
                  let data = try? SelectedFileSnapshot.readVersioned(url, maxBytes: ContextExcerpt.byteLimit) else { return false }
            return data.version == version && AttachmentPreviewWorker.digest(data.data) == rawDigest
        }
    }

    private struct ReviewedPhoto: Sendable {
        let path: URL
        let text: String
        let digest: String
        let version: SelectedFileSnapshot.Version
        let rawDigest: String

        static func pick(_ file: URL) throws -> ReviewedPhoto {
            guard file.isFileURL, file.standardizedFileURL.resolvingSymlinksInPath() == file.standardizedFileURL,
                  let values = try? file.resourceValues(forKeys: [.volumeIsLocalKey, .isUbiquitousItemKey]),
                  values.volumeIsLocal == true, values.isUbiquitousItem != true else { throw AtlasError.core(code: "invalid_request") }
            let snapshot = try SelectedFileSnapshot.readVersioned(file, maxBytes: 2_000_000)
            let scan = try IngredientPhoto.previewAttachmentImage(snapshot.data).scan
            guard scan.reviewLineNumbers.isEmpty, let text = ContextExcerpt.acceptSelection([scan.text]), text.unicodeScalars.count <= 2000 else {
                throw AtlasError.core(code: "invalid_request")
            }
            return ReviewedPhoto(path: file, text: text, digest: AttachmentPreviewWorker.digest(Data(text.utf8)), version: snapshot.version,
                                 rawDigest: AttachmentPreviewWorker.digest(snapshot.data))
        }

        func unchanged() -> Bool {
            guard path.standardizedFileURL.resolvingSymlinksInPath() == path.standardizedFileURL,
                  let data = try? SelectedFileSnapshot.readVersioned(path, maxBytes: 2_000_000) else { return false }
            return data.version == version && AttachmentPreviewWorker.digest(data.data) == rawDigest
        }
    }

    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var goal = ""
    @State private var constraints = ""
    @State private var title = ""
    @State private var selected: Set<String> = []
    @State private var reviewedFile: ReviewedFile?
    @State private var choosingFile = false
    @State private var importingPhoto = false
    @State private var reviewedPhoto: ReviewedPhoto?
    @State private var usePhoto = false
    @State private var preview: LocalGoalPreview?
    @State private var ticket: UUID?
    @State private var sourcePreviewLease: UUID?
    @State private var privateEvidenceExpired = false
    @State private var saving = false
    @State private var requestingSave = false
    @State private var proposedID = RecordIdentity.make(domain: .projects)
    @State private var status: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.md) {
                PageHeader(title: "Plan a goal", subtitle: "See suggested steps and run local lookups you choose. The preview does not save or send anything.")
                TextField("Goal", text: $goal, axis: .vertical).disabled(saving)
                TextField("Constraints, budget or deadline (optional)", text: $constraints, axis: .vertical).disabled(saving)
                if let reviewedFile {
                    Text("Reviewed trip document: " + reviewedFile.path.lastPathComponent).font(.caption)
                    ScrollView { Text(verbatim: reviewedFile.text).textSelection(.enabled) }.frame(maxHeight: 100)
                    Button("Remove trip document") {
                        self.reviewedFile = nil; reviewedPhoto = nil; usePhoto = false; discardPreview()
                    }.disabled(saving)
                    Text("Choose Calendar, Travel, or Finance below. Atlas won’t change any records.").font(.caption)
                    Button("Choose one trip photo…") {
                        importingPhoto = true; choosingFile = true
                    }.disabled(ticket != nil || saving)
                    if let reviewedPhoto {
                        Text("Text read locally from " + reviewedPhoto.path.lastPathComponent).font(.caption)
                        ScrollView { Text(verbatim: reviewedPhoto.text).textSelection(.enabled) }.frame(maxHeight: 100)
                        Toggle("I checked this photo text. Include it in this plan.", isOn: $usePhoto)
                            .disabled(ticket != nil || saving)
                    }
                } else {
                    Button("Choose one trip text file…") { importingPhoto = false; choosingFile = true }.disabled(saving || ticket != nil)
                }
                if !candidates.isEmpty {
                    DisclosureGroup("Local records to check (optional)") {
                        ForEach(candidates, id: \.self) { key in
                            Toggle(SourceNames.title(key), isOn: Binding(get: { selected.contains(key) }, set: { enabled in
                                if enabled { selected.insert(key) } else { selected.remove(key) }
                            })).disabled(saving || (selected.count == 5 && !selected.contains(key)))
                        }
                    }
                }
                if let question {
                    DisclosureGroup("Optional question for Ask") { Text(question).font(.caption).textSelection(.enabled) }
                }
                if let status { StateNotice(text: status, style: .info) }
                if ticket != nil { ProgressView("Preparing a local plan…") }
                if let preview { report(preview) }
                HStack {
                    Button("Prepare plan") { Task { await prepare() } }.disabled(ticket != nil || question == nil || saving || (reviewedFile != nil && selected.isEmpty))
                    Button("Use as question draft") { useDraft() }.disabled(!composerAvailable || question == nil || saving)
                    Button("Cancel") { dismiss() }.disabled(saving)
                }
            }
        }
        .padding(Space.xl).frame(width: 560, height: 560)
        .fileImporter(isPresented: $choosingFile, allowedContentTypes: importingPhoto ? [.jpeg, .png, .heic] : [.plainText]) { selection in
            if case .success(let file) = selection {
                if importingPhoto { Task { await pickReviewedPhoto(file) } }
                else { Task { await pickReviewedFile(file) } }
            }
        }
        .onChange(of: usePhoto) { _, _ in discardPreview() }
        .onChange(of: goal) { _, _ in discardPreview() }
        .onChange(of: constraints) { _, _ in discardPreview() }
        .onChange(of: selected) { _, _ in discardPreview() }
        .onChange(of: model.goalPreviewAccessStamp) { _, _ in
            selected = selected.intersection(Set(candidates))
            discardPreview()
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear { clear() }
        .task(id: sourcePreviewLease) {
            guard let receipt = sourcePreviewLease else { return }
            do { try await Task.sleep(for: .seconds(60)) } catch { return }
            if sourcePreviewLease == receipt, !Task.isCancelled {
                privateEvidenceExpired = preview?.sourceRefs?.isEmpty == false || preview?.conflicts?.isEmpty == false
                preview = preview?.withoutPrivateEvidence()
                sourcePreviewLease = nil
            }
        }
        .confirmationDialog("Save this plan as a local project?", isPresented: $requestingSave) {
            Button("Save in Projects") { Task { await save() } }
        } message: {
            Text("Atlas will save the draft steps and your entered constraints in Projects. It won’t make bookings, send messages, or change any other records.")
        }
    }

    private var candidates: [String] {
        model.scope.filter { key in
            if reviewedFile == nil { return !SourceNames.isSensitive(key) }
            return ["calendar", "travel"].contains(key) || (key == "finance" && model.pickedDomainGrant(.finance) != nil)
        }.sorted()
    }

    private func pickReviewedFile(_ file: URL) async {
        guard scenePhase == .active, ticket == nil, !saving else { return }
        let request = UUID()
        ticket = request
        let selection = await Task.detached { await ReviewedFile.pick(file) }.value
        guard request == ticket, scenePhase == .active, !Task.isCancelled else { return }
        discardPreview()
        reviewedFile = selection
        reviewedPhoto = nil; usePhoto = false
        selected = selected.intersection(Set(candidates))
        if selection == nil { status = "Choose a readable text file of up to 12 KB." }
    }
    private func pickReviewedPhoto(_ file: URL) async {
        guard scenePhase == .active, ticket == nil, !saving, reviewedFile != nil else { return }
        let request = UUID()
        ticket = request
        let selection = await Task.detached { try? ReviewedPhoto.pick(file) }.value
        guard request == ticket, scenePhase == .active, !Task.isCancelled else { return }
        discardPreview()
        reviewedPhoto = selection
        usePhoto = false
        if selection == nil { status = "Atlas couldn’t read this photo clearly enough. Nothing was added to the plan." }
    }

    private var question: String? { GoalPlanDraft.question(goal: goal, constraints: constraints) }
    private var titleReady: Bool { (1...100).contains(title.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count) }

    private func report(_ current: LocalGoalPreview) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            if current.status != "completed" { Text("Some checks didn’t finish. The draft steps are suggestions.").font(.caption) }
            if let checks = current.specialistChecks { Text(checks.line).font(.caption) }
            if current.comparisonState == "unavailable" { Text("Atlas couldn’t confirm the cross-source comparison.").font(.caption) }
            if current.comparisonState == "partial" { Text("The comparison is incomplete. Some records or disagreements may not be shown.").font(.caption) }
            if current.comparisonState == "not_enough_evidence" { Text("Not enough matching evidence from different sources to compare.").font(.caption) }
            if sourcePreviewLease != nil, let refs = current.sourceRefs, !refs.isEmpty {
                DisclosureGroup("Checked source excerpts") {
                    ForEach(refs, id: \.self) { ref in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(SourceNames.title(ref.sourceType)).font(.caption.bold())
                            if let excerpt = ref.excerpt {
                                Text(verbatim: excerpt).textSelection(.enabled)
                            } else {
                                Text("The full excerpt is too long to show here. Search for the record in Library.").font(.caption)
                            }
                            Text("Source reference: " + ref.sourceId).font(.caption.monospaced()).textSelection(.enabled)
                        }
                    }
                }
            } else if privateEvidenceExpired {
                Text("Source excerpts are hidden after a minute. Prepare the plan again to recheck them.").font(.caption)
            }
            ForEach(Array(current.sources.enumerated()), id: \.offset) { _, phase in
                LabeledContent(SourceNames.title(phase.sourceType), value: phase.note)
            }
            if sourcePreviewLease != nil, let conflicts = current.conflicts, !conflicts.isEmpty {
                Text("Local records disagree").font(.headline)
                Text("These records give different values for the same reference. Atlas has not established which is correct.").font(.caption)
                ForEach(Array(conflicts.enumerated()), id: \.offset) { _, conflict in
                    DisclosureGroup(conflictLabel(conflict)) {
                        ForEach(conflict.figures, id: \.sourceId) { figure in
                            VStack(alignment: .leading) {
                                Text(SourceNames.title(figure.sourceType)).font(.caption.bold())
                                Text(verbatim: figure.excerpt).font(.caption).textSelection(.enabled)
                                if let dated = figure.dated { Text(verbatim: dated).font(.caption2) }
                            }
                        }
                    }
                }
            }
            if !current.steps.isEmpty {
                Text("Suggested steps").font(.headline)
                ForEach(Array(current.steps.enumerated()), id: \.offset) { index, step in
                    Text("\(index + 1). \(step)")
                }
                Text("The lookup counts are not evidence that the suggested steps have already been done.").font(.caption)
                TextField("Local project title", text: $title).disabled(saving)
                Button("Review saving as a local project…") { requestingSave = true }
                    .disabled(!titleReady || saving || scenePhase != .active)
            }
        }
    }

    private func conflictLabel(_ conflict: LocalGoalPreview.Disagreement) -> String {
        let values = conflict.figures.map { $0.exactValue }.joined(separator: " or ")
        switch conflict.field ?? "" {
        case "due_date": return "Due date: " + values
        case "deadline": return "Deadline: " + values
        case "departure_date": return "Departure date: " + values
        case "arrival_date": return "Arrival date: " + values
        default: break
        }
        return values + " " + (conflict.currency ?? conflict.unit ?? "")
    }

    private func prepare() async {
        guard question != nil, scenePhase == .active, ticket == nil, !saving else { return }
        let token = UUID()
        ticket = token; sourcePreviewLease = nil; privateEvidenceExpired = false; preview = nil; status = nil; proposedID = RecordIdentity.make(domain: .projects)
        let target = goal.trimmingCharacters(in: .whitespacesAndNewlines)
        let sourceScope = selected.sorted(), file = reviewedFile, photo = usePhoto ? reviewedPhoto : nil
        let financeGrant = sourceScope.contains("finance") ? model.pickedDomainGrant(.finance) : nil
        defer { if ticket == token { ticket = nil } }
        do {
            if let file {
                let current = await Task.detached { await file.unchanged() }.value
                guard ticket == token, scenePhase == .active, !Task.isCancelled else { return }
                guard current else { throw AtlasError.core(code: "conflict") }
            }
            if let photo, !(await Task.detached { photo.unchanged() }.value) { throw AtlasError.core(code: "conflict") }
            guard ticket == token, scenePhase == .active, !Task.isCancelled else { return }
            let result = try await model.prepareLocalGoal(target, scope: sourceScope, document: file.map { (text: $0.text, digest: $0.digest) },
                                                          financeGrantID: financeGrant,
                                                          photo: photo.map { (text: $0.text, digest: $0.digest) })
            guard ticket == token, scenePhase == .active, !Task.isCancelled else { return }
            if let file {
                let current = await Task.detached { await file.unchanged() }.value
                guard ticket == token, scenePhase == .active, !Task.isCancelled else { return }
                guard current else { throw AtlasError.core(code: "conflict") }
            }
            if let photo, !(await Task.detached { photo.unchanged() }.value) { throw AtlasError.core(code: "conflict") }
            guard ticket == token, scenePhase == .active, !Task.isCancelled else { return }
            preview = result
            sourcePreviewLease = UUID()
            if title.isEmpty && target.count <= 100 { title = target }
        } catch {
            if ticket == token { status = "Atlas couldn’t finish the lookup. No project or external action was created." }
        }
    }

    private func save() async {
        guard titleReady, !saving, scenePhase == .active, let current = preview, !current.steps.isEmpty else { return }
        let identity = proposedID
        var record = RecordDraft(domain: .projects)
        record.title = title
        record.deliverable = goal.trimmingCharacters(in: .whitespacesAndNewlines)
        let plan = current.steps.enumerated().map { "\($0.offset + 1). \($0.element)" }.joined(separator: " ")
        let limits = constraints.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        record.decision = limits.isEmpty ? plan : "Constraints: \(limits). Suggested steps: \(plan)"
        saving = true
        let saved = await model.add(record, recordID: identity)
        saving = false
        guard identity == proposedID, scenePhase == .active else { return }
        if saved { dismiss() }
        else { status = "Atlas couldn’t confirm the save. Check Projects before trying again." }
    }

    private var composerAvailable: Bool {
        scenePhase == .active && !model.busy && model.question.isEmpty && !model.reviewingAdminLetter &&
        model.voiceConversation == nil && !model.voiceState.isListening &&
        model.voiceState != .asking && !model.voiceState.needsReview
    }

    private func useDraft() {
        guard composerAvailable, let question else { return }
        model.question = question
        clear()
        dismiss()
    }

    private func discardPreview() { ticket = nil; sourcePreviewLease = nil; privateEvidenceExpired = false; preview = nil; status = nil; requestingSave = false }
    private func clear() { goal = ""; constraints = ""; title = ""; selected = []; reviewedFile = nil; reviewedPhoto = nil; usePhoto = false; discardPreview() }
}
