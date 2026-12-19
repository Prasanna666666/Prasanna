import AtlasKit
import SwiftUI
import VisionKit

struct PhoneRoot: View {
    @ObservedObject var model: PhoneModel

    var body: some View {
        if model.unpairing {
            ProgressView("Removing the saved records and changes from this phone…")
        } else if model.isPaired {
            TabView {
                AskView(model: model).tabItem { Label("Ask", systemImage: "bubble.left.and.text.bubble.right") }
                AreasView(model: model).tabItem { Label("Areas", systemImage: "square.grid.2x2") }
                PhoneSettingsView(model: model).tabItem { Label("Settings", systemImage: "gearshape") }
            }
        } else {
            PairView(model: model)
        }
    }
}

struct LinkBanner: View {
    @ObservedObject var model: PhoneModel

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if model.link == .offline { Label("Your Mac cannot be reached. What you see may be old.", systemImage: "wifi.slash") }
            if model.pending > 0 { Label("\(model.pending) \(model.pending == 1 ? "change" : "changes") waiting to be sent.", systemImage: "clock") }
            if let text = model.message { Text(text).font(.footnote).foregroundStyle(.secondary) }
        }
        .font(.footnote)
    }
}

struct PairView: View {
    @ObservedObject var model: PhoneModel
    @State private var invite = ""
    @State private var scanning = false
    @State private var scannerUnavailable = false
    @FocusState private var editingCode: Bool
    @AccessibilityFocusState private var readsPairingMessage: Bool

    var body: some View {
        NavigationStack {
            Form {
                Section("Pair with your Mac") {
                    Text("On your Mac, open Atlas, go to Settings and choose Pair a phone. Then scan the code, or paste the text it shows.")
                        .font(.callout)
                    Text("Use HTTPS or your own encrypted private network. Atlas verifies replies from the paired Mac, but plain HTTP does not encrypt them.")
                        .font(.caption)
                    TextField("Pairing code", text: $invite, axis: .vertical)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .focused($editingCode)
                        .accessibilityHint("Paste the text from Atlas on your Mac; scanning is optional.")
                    if DataScannerViewController.isSupported && DataScannerViewController.isAvailable {
                        Button("Scan the code") { scannerUnavailable = false; scanning = true }
                    }
                    Button(action: submitPairing) {
                        Text("Pair").font(.title3.weight(.semibold)).foregroundStyle(.white).frame(maxWidth: .infinity, minHeight: 44)
                    }
                        .buttonStyle(.borderedProminent)
                        .tint(Color(red: 0.0, green: 0.25, blue: 0.55))  // a dark blue: white text on it is far above the 4.5:1 minimum
                        .keyboardShortcut(.return, modifiers: [.command])
                        // never disabled: the audit passed this form of the button when enabled, and a disabled one fails contrast
                }
                if let text = model.message {
                    Section {
                        Text(text).foregroundStyle(.secondary)
                            .accessibilityFocused($readsPairingMessage)
                            .task(id: text) {
                                await Task.yield()
                                if !Task.isCancelled { readsPairingMessage = true }
                            }
                    }
                }
            }
            .environment(\.headerProminence, .increased)  // section headings are larger and darker: the audit found the default grey heading's contrast only just short
            .navigationTitle("Atlas")
            .sheet(isPresented: $scanning) {
                NavigationStack {
                    Group {
                        if scannerUnavailable {
                            ContentUnavailableView("Scanner unavailable", systemImage: "qrcode", description: Text("Close and paste the pairing code instead."))
                        } else {
                            CodeScanner(found: { text in invite = text; scanning = false }, unavailable: { scannerUnavailable = true })
                                .accessibilityLabel("Pairing QR camera. You can close it and paste the code instead.")
                        }
                    }
                    .navigationTitle("Scan pairing code")
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button("Close", action: { scanning = false }).keyboardShortcut(.cancelAction)
                        }
                    }
                }
            }
        }
    }

    private func submitPairing() {
        guard !invite.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            model.message = "Paste or scan the pairing code your Mac shows first."
            editingCode = true
            return
        }
        let code = invite
        Task { await model.pair(inviteText: code, label: "My phone") }
    }
}

struct CodeScanner: UIViewControllerRepresentable {
    let found: (String) -> Void
    let unavailable: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(found: found) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])], qualityLevel: .balanced, isHighlightingEnabled: true)
        scanner.delegate = context.coordinator
        do { try scanner.startScanning() } catch {
            // State changes are deferred until the controller is mounted.
            Task { @MainActor in unavailable() }
        }
        return scanner
    }

    func updateUIViewController(_ controller: DataScannerViewController, context: Context) {}

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let found: (String) -> Void
        init(found: @escaping (String) -> Void) { self.found = found }
        func dataScanner(_ dataScanner: DataScannerViewController, didAdd addedItems: [RecognizedItem], allItems: [RecognizedItem]) {
            for item in addedItems { if case .barcode(let code) = item, let text = code.payloadStringValue { found(text); return } }
        }
    }
}

struct AskView: View {
    @ObservedObject var model: PhoneModel
    @State private var question = ""
    @State private var showsHandoffs = false
    @Environment(\.dynamicTypeSize) private var textSize
    @Environment(\.scenePhase) private var phase
    @AccessibilityFocusState private var readsCitation: CitationFocusAnchor.Target?
    @State private var evidenceOrigin: CitationFocusAnchor?

    private var controls: AnyLayout {
        if textSize.isAccessibilitySize {
            return AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
        }
        return AnyLayout(HStackLayout(alignment: .center, spacing: 8))
    }

    private var canSend: Bool {
        phase == .active && AskDraft.accepted(question) != nil && !model.busy
    }

    private func submitDraft() {
        guard canSend, let draft = AskDraft.accepted(question) else { return }
        question = ""
        model.ask(draft, scope: ["documents", "mail"])
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 12) {
                LinkBanner(model: model).frame(maxWidth: .infinity, alignment: .leading)
                List(model.turns) { turn in
                    VStack(alignment: .leading, spacing: 6) {
                        Text(turn.question).font(.headline).accessibilityAddTraits(.isHeader)
                        if turn.running {
                            ProgressView().accessibilityLabel("Atlas is working on this question")
                            if turn.stopAcknowledged { Text("Stop requested. Checking how the task ended.").font(.footnote) }
                            controls {
                                Button { Task { await model.stopTask(for: turn.id) } } label: {
                                    Text(turn.stopRequested ? "Stopping…" : "Stop task").frame(minWidth: 44, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                                }
                                .accessibilityHint("Requests that Atlas stop the task on your Mac.")
                                .disabled(turn.stopRequested)
                                Button { model.stopWaiting(for: turn.id) } label: {
                                    Text("Stop waiting on this phone").frame(minWidth: 44, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                                }
                                .accessibilityHint("Leaves the task running on your Mac.")
                            }
                            .buttonStyle(.borderless)
                        }
                        if let failure = turn.failure { Text(failure).foregroundStyle(.red) }
                        if let ending = turn.ending {
                            Text(ending.headline).font(.subheadline)
                            if let detail = ending.detail { Text(detail).font(.footnote).foregroundStyle(.secondary) }
                            if let nextStep = ending.nextStep { Text(nextStep).font(.footnote).foregroundStyle(.secondary) }
                            ForEach(Array(ending.evidenceNotes.enumerated()), id: \.offset) { _, note in
                                Text(note).font(.footnote).foregroundStyle(.secondary)
                            }
                        }
                        if turn.remoteTaskID != nil && turn.taskID == nil && turn.ending == nil && !turn.running {
                            Button("Check original task") { model.reopenTask(for: turn.id) }.disabled(model.busy)
                        }
                        if turn.taskID != nil && turn.answer == nil && turn.ending?.kind != .insufficientEvidence && !turn.running {
                            Button("Check answer") { Task { await model.checkAnswer(turn.id) } }
                        }
                        if turn.ending?.kind == .failed(.modelUnavailable) && !turn.running {
                            Button("Find passages without the model") { Task { await model.checkFound(turn.id) } }
                                .disabled(model.checkingFound)
                        }
                        if let found = turn.found {
                            Text(SearchOnlyView.heading).font(.subheadline)
                            Text("A new search on your Mac in sources it can still access. No model or cloud service was used.")
                                .font(.footnote)
                            if let notice = found.notice { Text(notice).font(.footnote) }
                            ForEach(found.passages, id: \.sourceID) { passage in
                                Text(passage.title).font(.headline)
                                Text(passage.source + " · " + passage.place).font(.footnote)
                                Text(passage.excerpt)
                            }
                        }
                        if let answer = turn.answer {
                            Text(answer.text)
                            if !answer.trust.isEmpty { Text(answer.trust).font(.footnote).foregroundStyle(.secondary) }
                            if let coverage = answer.coverageLine { Text(coverage).font(.footnote).foregroundStyle(.secondary) }
                            ForEach(answer.sourceCoverageLines + answer.notSearched + answer.notices, id: \.self) {
                                Text($0).font(.footnote).foregroundStyle(.secondary)
                            }
                            ForEach(answer.conflicts.indices, id: \.self) { group in
                                VStack(alignment: .leading, spacing: 6) {
                                    Text("Different figures in your sources").font(.subheadline)
                                    Text("Dates refer to the displayed sources. Atlas has not established which figure is authoritative.").font(.footnote).foregroundStyle(.secondary)
                                    ForEach(answer.conflicts[group].indices, id: \.self) { index in
                                        let figure = answer.conflicts[group][index]
                                        let citation = answer.citations[figure.citation]
                                        let anchor = CitationFocusAnchor(turn: turn.id, citation: citation, conflict: (group, index))
                                        Button { openEvidence(anchor) } label: {
                                            Text("\(figure.value) · \(citation.label) · \(figure.dated.map { String($0.prefix(10)) } ?? "Date unknown")")
                                                .frame(minHeight: 44, alignment: .leading).contentShape(Rectangle())
                                        }
                                        .buttonStyle(.borderless).font(.footnote)
                                        .accessibilityFocused($readsCitation, equals: anchor.target)
                                        .accessibilityHint("Opens the source for this figure.")
                                    }
                                    if answer.conflictRemainders[group] > 0 {
                                        Text("\(answer.conflictRemainders[group]) more differing values are not shown.").font(.footnote)
                                    }
                                }
                            }
                            ForEach(answer.citations, id: \.id) { citation in
                                let anchor = CitationFocusAnchor(turn: turn.id, citation: citation)
                                Button { openEvidence(anchor) } label: {
                                    Text(citation.label).frame(minWidth: 44, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                                }
                                .buttonStyle(.borderless).font(.footnote)
                                .accessibilityHint("Opens the passage Atlas cited for this answer.")
                                .accessibilityFocused($readsCitation, equals: anchor.target)
                            }
                        }
                    }
                }
                controls {
                    TextField("Ask Atlas", text: $question, axis: .vertical)
                        .textFieldStyle(.roundedBorder)
                        .lineLimit(1...4)
                        .accessibilityIdentifier("ask-draft")
                        .accessibilityHint("You can type or use keyboard dictation. The draft stays unsent until you choose Send.")
                    Button(action: submitDraft) { Text("Send").frame(minWidth: 44, minHeight: 44).contentShape(Rectangle()) }
                        .keyboardShortcut(.return, modifiers: [.command])
                        .accessibilityIdentifier("send-question")
                        .accessibilityHint("Sends this question to Atlas on your paired Mac.")
                        .disabled(!canSend)
                }
                if AskDraft.isTooLong(question) {
                    Text(AskDraft.tooLongMessage).font(.footnote).foregroundStyle(.secondary)
                }
            }
            .padding()
            .navigationTitle("Ask")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("Handoffs") { showsHandoffs = true }
                        .accessibilityHint("Shows questions you chose to share from your Mac.")
                }
            }
            .sheet(isPresented: $showsHandoffs) { PhoneHandoffView(model: model) }
            .onChange(of: phase) { _, value in
                if value != .active { evidenceOrigin = nil; readsCitation = nil }
            }
            .sheet(isPresented: $model.showingEvidence, onDismiss: closeEvidenceAndReturnFocus) {
                PhoneCitationSheet(model: model)
            }
        }
    }

    private func openEvidence(_ anchor: CitationFocusAnchor) {
        guard phase == .active else { return }
        evidenceOrigin = anchor
        Task { await model.showEvidence(for: anchor.turn, index: anchor.citation.id) }
    }

    private func closeEvidenceAndReturnFocus() {
        let origin = evidenceOrigin
        evidenceOrigin = nil
        model.closeEvidence()
        guard let origin, phase == .active,
              let turn = model.turns.first(where: { $0.id == origin.turn }) else { return }
        readsCitation = origin.survivingTarget(in: turn.answer)
    }
}

private struct PhoneCitationSheet: View {
    @ObservedObject var model: PhoneModel
    @Environment(\.scenePhase) private var phase
    @AccessibilityFocusState private var evidenceHeadingFocused: Bool

    var body: some View {
        NavigationStack {
            Group {
                if phase != .active { Color(uiColor: .systemBackground) }
                else {
                    switch model.evidence {
                    case .loaded(let item):
                        ScrollView {
                            VStack(alignment: .leading, spacing: 12) {
                                Text("\(item.source) · \(item.place)").font(.headline)
                                    .accessibilityAddTraits(.isHeader)
                                    .accessibilityFocused($evidenceHeadingFocused)
                                    .onAppear { evidenceHeadingFocused = true }
                                Text(item.version).font(.footnote)
                                Text(item.fingerprint).font(.footnote)
                                Text(item.text).textSelection(.enabled)
                                Text("Why Atlas cited this").font(.headline).accessibilityAddTraits(.isHeader)
                                Text(item.summary)
                                ForEach(item.checks, id: \.self) { Text($0).font(.footnote) }
                            }.frame(maxWidth: .infinity, alignment: .leading).padding()
                        }
                    case .loading: ProgressView("Checking the passage…")
                    default: Text(model.evidence.notice ?? "The passage is no longer available.").padding()
                    }
                }
            }
            .navigationTitle("Evidence")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Done") { model.closeEvidence() }.keyboardShortcut(.cancelAction)
                }
            }
        }
    }
}

struct AreasView: View {
    @ObservedObject var model: PhoneModel

    var body: some View {
        NavigationStack {
            List {
                Section { LinkBanner(model: model) }
                ForEach(OwnDomain.allCases.filter { $0 != .admin && $0 != .projects && $0 != .commitments }, id: \.self) { domain in
                    NavigationLink(domain.title) { AreaView(model: model, domain: domain) }
                }
            }
            .navigationTitle("Areas")
        }
    }
}

struct AreaView: View {
    @ObservedObject var model: PhoneModel
    let domain: OwnDomain
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.locale) private var locale
    @State private var adding = false
    @State private var selectedArchive: OwnRecord?
    @State private var confirmingArchive = false
    @State private var archiving = false

    private func reviewArchive(_ record: OwnRecord) {
        guard scenePhase == .active, !archiving, !confirmingArchive else { return }
        selectedArchive = record
        confirmingArchive = true
    }

    private func archiveReviewedRecord(_ record: OwnRecord) {
        selectedArchive = nil
        guard scenePhase == .active, model.isPaired, !archiving else { return }
        switch model.readings[domain]?.state ?? .idle {
        case .loaded(let rows), .partial(let rows, _):
            guard rows.contains(record) else {
                model.message = "That record changed. Open Archive from the updated record to review it again."
                return
            }
        default:
            model.message = "Atlas can’t confirm that record is still on this page. Archive was not requested."
            return
        }
        archiving = true
        Task {
            defer { archiving = false }
            await model.archive(record, in: domain)
        }
    }

    var body: some View {
        List {
            Section { LinkBanner(model: model) }
            let reading = model.readings[domain]
            switch reading?.state ?? .idle {
            case .loaded(let rows), .partial(let rows, _):
                if let page = reading?.page {
                    Section {
                        Text(page.summary).font(.footnote)
                        if let previous = page.previous { Button("Previous page") { Task { await model.load(domain, cursor: previous) } } }
                        if let next = page.next { Button("Next page") { Task { await model.load(domain, cursor: next) } } }
                    }
                } else if reading?.fromCache == true {
                    if let total = reading?.cachedTotal, total > rows.count {
                        Text("Showing \(rows.count) of \(total) records from the last connection. Reconnect for more.").font(.footnote)
                    } else {
                        Text("Showing saved records. Reconnect for the current list.").font(.footnote)
                    }
                }
                ForEach(rows) { row in
                    VStack(alignment: .leading) {
                        Text(row.title).font(.headline)
                        let detail = row.detail(for: domain, locale: locale)
                        if !detail.isEmpty { Text(detail).font(.footnote).foregroundStyle(.secondary) }
                        Button { reviewArchive(row) } label: {
                            Text("Archive…").frame(minHeight: 44, alignment: .leading)
                        }
                        .buttonStyle(.borderless)
                        .accessibilityLabel("Archive \(row.title)")
                        .accessibilityHint("Opens a confirmation before changing this record.")
                        .disabled(archiving)
                    }
                    .swipeActions(allowsFullSwipe: false) {
                        Button("Archive…") { reviewArchive(row) }.tint(.orange).disabled(archiving)
                    }
                    .accessibilityAction(named: Text("Archive record")) { reviewArchive(row) }
                }
            case .empty: Text(domain.emptyText).foregroundStyle(.secondary)
            case .loading, .idle: ProgressView()
            case .unavailable(let reason): Text(reason.message).foregroundStyle(.secondary)
            case .denied(let text), .failed(let text): Text(text).foregroundStyle(.secondary)
            }
        }
        .navigationTitle(domain.title)
        .toolbar { Button("Add") { adding = true } }
        .sheet(isPresented: $adding) { AddView(model: model, domain: domain) { adding = false } }
        .confirmationDialog("Archive this record?", isPresented: $confirmingArchive, titleVisibility: .visible, presenting: selectedArchive) { record in
            Button("Archive", role: .destructive) { archiveReviewedRecord(record) }
            Button("Cancel", role: .cancel) { selectedArchive = nil }
        } message: { record in
            if scenePhase == .active {
                Text(record.title)
            }
        }
        .onChange(of: confirmingArchive) { _, isShowing in
            if !isShowing { selectedArchive = nil }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { selectedArchive = nil; confirmingArchive = false }
        }
        .task(id: model.recordsVisible) { if model.recordsVisible { await model.load(domain) } }
        .refreshable { await model.load(domain) }
    }
}

struct AddView: View {
    @ObservedObject var model: PhoneModel
    let domain: OwnDomain
    let close: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @State private var draft: RecordDraft
    @State private var starts = Date()
    @State private var ends = Date().addingTimeInterval(3600)
    @State private var includesEnd = false
    @State private var scheduledZone: TimeZone
    @State private var saving = false
    @State private var notice: String?

    init(model: PhoneModel, domain: OwnDomain, timeZone: TimeZone = .current, close: @escaping () -> Void) {
        self.model = model; self.domain = domain; self.close = close
        _draft = State(initialValue: RecordDraft(domain: domain))
        _scheduledZone = State(initialValue: timeZone)
    }

    var body: some View {
        var current = draft
        let zone = ScheduledTimeLabel.supportedZone(scheduledZone)
        let _ = {
            if domain.hasDates {
                current.starts = starts
                current.startsZone = zone
                current.ends = includesEnd ? ends : nil
                current.endsZone = includesEnd ? zone : nil
            }
        }()
        let invalidZone = domain.hasDates && zone == nil
        NavigationStack {
            Form {
                TextField(domain == .contacts ? "Name" : "Title", text: $draft.title)
                switch domain {
                case .notes: TextField("Note", text: $draft.text, axis: .vertical)
                case .calendar, .travel:
                    DatePicker("Starts", selection: $starts)
                    Toggle("Include an end time", isOn: $includesEnd)
                    if includesEnd { DatePicker("Ends", selection: $ends) }
                    if let zone, let label = ScheduledTimeLabel.preview(starts, zone: zone) {
                        LabeledContent("Saved start", value: label)
                            .accessibilityLabel("Saved start: " + label)
                            .accessibilityIdentifier("atlas-record-saved-start")
                        if includesEnd, let end = ScheduledTimeLabel.preview(ends, zone: zone) {
                            LabeledContent("Saved end", value: end)
                        }
                    } else {
                        Text("Atlas couldn’t identify this time zone. Choose a named zone in iPhone Date & Time settings, then reopen this form.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                case .contacts:
                    TextField("Phone (optional)", text: $draft.phone)
                    TextField("Email (optional)", text: $draft.email)
                case .inventory:
                    TextField("Category (optional)", text: $draft.category)
                    TextField("Where it is (optional)", text: $draft.location)
                    TextField("Note (optional)", text: $draft.text)
                case .admin:
                    TextField("Issuer (optional)", text: $draft.issuer)
                    TextField("Reference (optional)", text: $draft.reference)
                    TextField("Due date (YYYY-MM-DD, optional)", text: $draft.dueOn)
                case .projects:
                    TextField("Deliverable (optional)", text: $draft.deliverable)
                    TextField("Due date (YYYY-MM-DD, optional)", text: $draft.dueOn)
                case .commitments:
                    TextField("Person’s name", text: $draft.person)
                    TextField("Due date (YYYY-MM-DD, optional)", text: $draft.dueOn)
                case .groceries:
                    TextField("Quantity (optional)", text: $draft.groceryQuantity)
                    TextField("Note (optional)", text: $draft.text)
                }
                if let problem = current.problem() { Text(problem).font(.footnote).foregroundStyle(.secondary) }
                if let notice { Text(notice).font(.footnote).foregroundStyle(.secondary) }
            }
            .navigationTitle("Add to \(domain.title)")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: close).disabled(saving) }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Add") {
                        guard scenePhase == .active, !saving, !invalidZone else { return }
                        let d = current
                        saving = true
                        notice = nil
                        Task {
                            defer { saving = false }
                            guard scenePhase == .active else { return }
                            let stored = await model.add(d)
                            if stored { close() }
                            else { notice = "Atlas couldn’t confirm a save. Your draft is still here." }
                        }
                    }.disabled(saving || current.problem() != nil || invalidZone || scenePhase != .active)
                }
            }
        }
        .environment(\.timeZone, scheduledZone)
        .interactiveDismissDisabled(saving)
        .opacity(scenePhase == .active ? 1 : 0)
        .accessibilityHidden(scenePhase != .active)
        .allowsHitTesting(scenePhase == .active)
        .disabled(scenePhase != .active)
        .overlay {
            if scenePhase != .active {
                Color(uiColor: .systemBackground).ignoresSafeArea().accessibilityHidden(true)
            }
        }
    }
}

struct PhoneSettingsView: View {
    @ObservedObject var model: PhoneModel
    @State private var confirming = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Connection") {
                    Text(model.link == .online ? "Connected to your Mac." : "Your Mac cannot be reached right now.")
                    if model.link == .offline {
                        Text("If your Mac restarted, someone must sign in on the Mac before Atlas can reconnect. Otherwise, check that the Mac is on and reachable.")
                            .font(.footnote).foregroundStyle(.secondary)
                        Button(model.checkingConnection ? "Checking connection…" : "Check connection") {
                            Task { await model.refreshForegroundAuthorization() }
                        }.disabled(model.checkingConnection)
                    }
                    if model.pending > 0 { Button("Send \(model.pending) waiting \(model.pending == 1 ? "change" : "changes") now") { Task { await model.sync() } } }
                    if let text = model.message { Text(text).font(.footnote).foregroundStyle(.secondary) }
                }
                if !model.changesToReview.isEmpty {
                    Section("Offline changes to review") {
                        NavigationLink("Review \(model.changesToReview.count) saved changes") { PhoneChangeReviewView(model: model) }
                    }
                }
                PhoneArrivalReminderSection()
                Section {
                    Button("Unpair this phone", role: .destructive) { confirming = true }
                    Text("This erases the pairing, offline records, waiting changes and the arrival reminder. Your Mac is not changed.").font(.footnote).foregroundStyle(.secondary)
                }
            }
            .environment(\.headerProminence, .increased)
            .navigationTitle("Settings")
            .confirmationDialog("Unpair this phone?", isPresented: $confirming) {
                Button("Unpair", role: .destructive) { Task { await model.unpair() } }
            }
        }
    }
}


private struct PhoneChangeReviewView: View {
    @ObservedObject var model: PhoneModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var selected: QueuedChangeReview?
    @State private var confirming = false

    var body: some View {
        List {
            if scenePhase != .active {
                Text("Offline changes are hidden while Atlas is inactive.")
            } else if model.changesToReview.isEmpty {
                Text("There are no saved changes to review.")
            } else {
                Section {
                    Text("Check the current record on your Mac before making a new change. These local copies are not sent again automatically.")
                }
                ForEach(model.changesToReview) { item in
                    Section {
                        Text(item.outcomeUnknown == true ? "Atlas couldn’t confirm what happened on your Mac." : item.conflict ? "The record was changed or removed on your Mac." : "The Mac didn’t accept this change.")
                        if !item.detail.isEmpty { Text(item.detail).textSelection(.enabled).font(.footnote) }
                        Button("Discard local copy", role: .destructive) { selected = item; confirming = true }
                    } header: { Text(item.area) }
                }
            }
        }
        .navigationTitle("Saved changes")
        .confirmationDialog("Discard this local copy?", isPresented: $confirming) {
            Button("Discard local copy", role: .destructive) {
                guard scenePhase == .active, let selected else { return }
                Task { await model.discardReviewedChange(selected.id) }
            }
        } message: { Text("This does not change or erase anything on your Mac.") }
        .onChange(of: scenePhase) { _, phase in if phase != .active { selected = nil; confirming = false } }
    }
}
