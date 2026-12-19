import AppKit
import AtlasKit
import CoreImage.CIFilterBuiltins
import SwiftUI

// MARK: Home

struct HomeView: View {
    @ObservedObject var model: AppModel
    @State private var showsHousehold = false
    @State private var returnToSpaces = false
    @AccessibilityFocusState private var readsSpaceHeading: Bool
    @State private var browsingSpaces = false
    @AppStorage("atlas-home-space-pins") private var spacePins = "interests,household"
    @AppStorage("atlas-home-last-space") private var lastSpace = ""
    @State private var pendingApprovals: Int?
    @State private var continuity: (stamp: [String], entries: [HistoryEntry])?
    @State private var continuityNotice: String?
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        let canShowPrivate = scenePhase == .active && model.canNavigateWorkspace
        let signal = canShowPrivate ? HomeSignal.choose(attention: model.attention, paperwork: model.paperworkDeadlines,
                                                        pendingApprovals: pendingApprovals) : nil
        let attention = canShowPrivate ? ActivityFeed.needingAttention(model.attention).filter {
            signal?.kind != .storage || !$0.dedupeKey.hasPrefix("storage_pressure:critical:")
        } : []
        let continuityStamp = scenePhase == .active ? model.homeContinuityStamp : []
        let recent = !continuityStamp.isEmpty && continuity?.stamp == continuityStamp ? continuity?.entries ?? [] : []
        let updates = ActivityFeed.merged(model.activity).filter { $0.kind == .update || $0.kind == .action }.prefix(5)
        Group {
            if showsHousehold {
                ScrollView {
                    HouseholdSpacePanel(model: model, onClose: closeHousehold)
                        .atlasForegroundPrivacy(always: true)
                        .padding(Space.xl)
                        .readingColumn()
                }
            } else {
                ScrollViewReader { scroll in
                    dashboard(theme, canShowPrivate: canShowPrivate, signal: signal, attention: attention,
                              continuityStamp: continuityStamp, recent: recent, updates: Array(updates))
                        .task {
                            guard returnToSpaces else { return }
                            await Task.yield()
                            guard !Task.isCancelled, !showsHousehold, scenePhase == .active else { return }
                            returnToSpaces = false
                            scroll.scrollTo("atlas-home-spaces", anchor: .top)
                            readsSpaceHeading = true
                        }
                }
            }
        }
        .task(id: continuityStamp) {
            continuity = nil
            continuityNotice = nil
            guard !continuityStamp.isEmpty else { return }
            let entries = await model.homeContinuity()
            guard !Task.isCancelled, scenePhase == .active, model.homeContinuityStamp == continuityStamp else { return }
            continuity = (continuityStamp, entries)
        }
        .task(id: scenePhase) {
            guard scenePhase == .active else { pendingApprovals = nil; return }
            var attentionDay: Date?
            var attentionZone: String?
            while !Task.isCancelled {
                let day = Calendar.current.startOfDay(for: Date())
                let zone = TimeZone.current.identifier
                if day != attentionDay || zone != attentionZone {
                    attentionDay = day
                    attentionZone = zone
                    await model.loadAttention()
                }
                let latest = try? await model.homePendingApprovalCount()
                guard !Task.isCancelled, scenePhase == .active, model.selection == .home else { return }
                pendingApprovals = latest
                do { try await Task.sleep(for: .seconds(15)) } catch { return }
            }
        }
        .onDisappear { model.clearReview() }
        .onDisappear { pendingApprovals = nil }
        .onChange(of: scenePhase) { _, phase in if phase == .background { model.clearReview() } }
    }

    private func closeHousehold() {
        guard scenePhase == .active else { return }
        returnToSpaces = true
        showsHousehold = false
    }

    private func dashboard(_ theme: Theme, canShowPrivate: Bool, signal: HomeSignal?, attention: [ActivityItem],
                           continuityStamp: [String], recent: [HistoryEntry], updates: [ActivityItem]) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.xl) {
                PageHeader(
                    title: Greeting.text(hour: Calendar.current.component(.hour, from: Date())),
                    subtitle: model.scopeLine,
                    subtitleAccessibilityID: "atlas-home-source-summary",
                    emphasizesSubtitle: true
                )
                Button { model.select(.ask) } label: { Label("Ask Atlas", systemImage: "bubble.left.and.text.bubble.right").frame(maxWidth: .infinity, minHeight: Metrics.minimumHit) }
                    .buttonStyle(.borderedProminent).tint(theme.accent).controlSize(.large)
                    .accessibilityIdentifier("atlas-home-ask")
                if let signal {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        Text("Today’s signal").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                        StateNotice(text: signal.message, actionTitle: signal.action) {
                            model.navigateWorkspace(signal.destination)
                        }
                    }
                }
                if canShowPrivate, signal?.kind != .pendingApproval, let pendingApprovals, pendingApprovals > 0 {
                    Button { model.select(.activity) } label: {
                        Label("Review pending decisions", systemImage: "checkmark.bubble")
                    }.accessibilityHint("Opens Activity for review. Nothing is approved or run.")
                }
                if canShowPrivate, signal?.kind != .overdue, signal?.kind != .dueToday,
                   let deadline = model.paperworkDeadlines?.headline {
                    Button { model.select(.lifeArea(OwnDomain.admin.title)) } label: {
                        Label(deadline, systemImage: "calendar.badge.exclamationmark")
                    }.accessibilityHint("Opens Letters and paperwork. Nothing is sent or scheduled.")
                }
                if signal == nil && attention.isEmpty && recent.isEmpty && updates.isEmpty && (pendingApprovals ?? 0) == 0 && model.paperworkDeadlines?.headline == nil {
                    StateNotice(text: model.scope.isEmpty
                        ? "Atlas reads nothing until you choose it. Turn on a source in Settings, then ask a question to begin."
                        : "Nothing needs your attention. Ask Atlas a question to get started.")
                }
                if !attention.isEmpty {
                    group("Needs your attention") {
                        ForEach(attention.prefix(3)) { item in
                            if let destination = item.destination, Sidebar.destinations(model.availability).contains(destination) {
                                Button { model.navigateWorkspace(destination) } label: { ActivityRow(item: item) }
                                    .buttonStyle(.plain)
                                    .accessibilityHint("Opens " + destination.title + " for review.")
                            } else {
                                ActivityRow(item: item)
                            }
                        }
                    }
                }
                if canShowPrivate, model.hasMoreHomeAttention || attention.count > 3 {
                    Text("More items may need review. Check Calendar and Contacts.").font(.caption)
                }
                if !updates.isEmpty {
                    group("Recent updates") {
                        ForEach(Array(updates)) { item in
                            Button { model.navigateWorkspace(.activity) } label: { ActivityRow(item: item) }
                                .buttonStyle(.plain)
                                .accessibilityHint("Opens Activity for details.")
                        }
                    }
                }
                if !recent.isEmpty {
                    group("Continue where you left off") {
                        ForEach(recent) { entry in
                            Button {
                                Task {
                                    if !(await model.reopenFromHome(entry)), model.homeContinuityStamp == continuityStamp {
                                        continuityNotice = "This question is no longer available from Home. Check Past questions."
                                    }
                                }
                            } label: {
                                Label(entry.question, systemImage: "text.bubble")
                                    .frame(maxWidth: .infinity, minHeight: Metrics.minimumHit, alignment: .leading)
                            }
                            .disabled(model.busy)
                            .accessibilityHint("Reopens this question and checks its sources. Nothing new is sent.")
                        }
                    }
                }
                if !continuityStamp.isEmpty, let continuityNotice { StateNotice(text: continuityNotice) }
                Button("Past questions", action: model.openPastQuestionsFromHome)
                spacesCard.id("atlas-home-spaces")
                SpaceWorkPanel(model: model)
                if model.canNavigateWorkspace { LocalAppHandoff(allowed: canShowPrivate) }
                reviewCard(theme)
            }
            .padding(Space.xl).readingColumn()
        }
    }

    private var spacesCard: some View {
        let pinned = SpacePins.available(spacePins, in: model.availability)
        return VStack(alignment: .leading, spacing: Space.sm) {
            Text("Your Spaces").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                .accessibilityFocused($readsSpaceHeading)
            if let recent = ContextSpace.resume(lastSpace, in: model.availability), !pinned.contains(recent) {
                Button("Continue in " + recent.title) { openSpace(recent) }
                    .disabled(scenePhase != .active)
                    .accessibilityHint(recent.detail)
            }
            ForEach(pinned, id: \.self) { space in
                Button { openSpace(space) } label: { Label(space.title, systemImage: space.symbol) }
                    .disabled(scenePhase != .active)
                    .accessibilityHint(space.detail)
                    .accessibilityIdentifier("atlas-pinned-space-" + space.rawValue)
            }
            DisclosureGroup("Browse or pin Spaces", isExpanded: $browsingSpaces) {
                ForEach(ContextSpace.allCases.filter { $0.isAvailable(in: model.availability) }, id: \.self) { space in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Button { openSpace(space) } label: { Label(space.title, systemImage: space.symbol) }
                            .disabled(scenePhase != .active)
                            .accessibilityIdentifier("atlas-browse-space-" + space.rawValue)
                        Text(space.detail).font(TextStyle.caption)
                        if let source = space.askSource, model.scope.contains(source) {
                            Button("Draft a question in Ask") {
                                guard scenePhase == .active else { return }
                                model.draftFromSpace(space)
                            }
                            .disabled(!model.canDraftFromSpace(space))
                            .accessibilityLabel("Draft a question about " + space.title)
                            .accessibilityHint(AskSources.isPrivateType(source)
                                ? "Opens a draft. Choose access to this private source in Ask before sending."
                                : "Opens a draft with this source only. Nothing is sent.")
                        }
                        let isPinned = pinned.contains(space)
                        Button(isPinned ? "Unpin from Home" : "Pin to Home") {
                            guard scenePhase == .active, space.isAvailable(in: model.availability) else { return }
                            spacePins = SpacePins.toggle(space, in: spacePins)
                        }
                        .accessibilityLabel(isPinned ? "Unpin \(space.title) from Home" : "Pin \(space.title) to Home")
                    }.padding(.vertical, Space.xs)
                }
            }
        }
    }

    private func openSpace(_ space: ContextSpace) {
        guard scenePhase == .active, space.isAvailable(in: model.availability) else { return }
        lastSpace = space.rawValue
        if let destination = space.destination { model.select(destination); return }
        if space == .household { showsHousehold = true }
    }

    @ViewBuilder private func reviewCard(_ theme: Theme) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                Text("Your review").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                Spacer()
                Button(model.review.isIdle ? "Run review" : "Run again") { Task { await model.runReview() } }
            }
            switch model.review {
            case .idle: Text("A quick look at your calendar, finance and health, worked out on this Mac.").font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
            case .loading: StateNotice(text: "Reviewing.", style: .loading)
            case .loaded(let view), .partial(let view, _):
                ForEach(view.sections) { section in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Text(section.title).font(TextStyle.body).foregroundStyle(theme.textPrimary)
                        Text(section.summary).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                        if let id = section.taskID {
                            Button(model.highlights == nil ? "Show the summary" : "Refresh the summary") { Task { await model.loadHighlights(id) } }
                            if let note = model.highlightsNote { Text(note).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
                            if let answer = model.highlights {
                                Text(answer.text).font(TextStyle.body).foregroundStyle(theme.textPrimary)
                                if !answer.trust.isEmpty { Text(answer.trust).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
                                ForEach(answer.citations, id: \.id) { Text($0.label).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
                            }
                        }
                        if section.needsAction, section.id != "calendar" { Button("Turn on \(section.title)") { Task { await model.enable(sourceType: section.id); await model.runReview() } } }
                    }.accessibilityElement(children: .contain)
                }
                if let note = view.note { Text(note).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
            case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
            case .failed(let text): StateNotice(text: text, style: .problem)
            case .empty, .denied: EmptyView()
            }
        }
    }

    @ViewBuilder private func group<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            content()
        }
    }
}

// MARK: Ask Atlas

struct AskView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showingCalculator = false
    @State private var showingGoalPlan = false
    @State private var showingWorkflowCheck = false
    @State private var showingPreparationWorkflow = false
    @State private var showingLocalModelSetup = false

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.xl) {
                        HStack(alignment: .top) {
                            PageHeader(title: "Ask Atlas", subtitle: "Choose sources for each question.")
                            Spacer()
                            Menu("Tools") {
                                Button("Plan a goal") { showingGoalPlan = true }
                                Button("Check a workflow") { showingWorkflowCheck = true }
                                if !model.availablePreparationRecipes.isEmpty {
                                    Button("Plan an event or trip with notes") { showingPreparationWorkflow = true }
                                }
                                Button("Calculator") { showingCalculator = true }
                                Button("Read a file or selected text") { model.showingContextExcerpt = true }
                                Button("Search connected mail…") { model.directMailAskDraft = DirectMailAskDraft(phrase: "") }
                            }
                        }
                        if let outcome = model.modelPackMessage {
                            StateNotice(text: outcome, actionTitle: "Dismiss", action: model.dismissModelPackMessage)
                        }
                        if [.noneInstalled, .otherModelOnly].contains(model.localModelSetupState) {
                            if model.offersModelPackImport, model.localModelSetupState == .noneInstalled {
                                DisclosureGroup("Set up a local model", isExpanded: $showingLocalModelSetup) {
                                    LocalModelSetup(model: model, showsOutcome: false)
                                }
                            }
                            if !model.scope.isEmpty {
                                StateNotice(text: "No everyday model is ready. Atlas can look for matching text, but won’t write a model answer in the default mode.",
                                            style: .info, actionTitle: "Browse Library") { model.select(.library) }
                                if model.canDraftOfflineLookup {
                                    Button("Review this search in Library", action: model.draftOfflineLookup)
                                        .accessibilityHint("Copies your question and the sources you chose. It doesn’t start a search.")
                                }
                            }
                        }
                        AskMemoryLookup(
                            request: model.recallRequest, epoch: model.memoryEpoch, saving: model.savingMemory,
                            read: model.lookupCurrentMemory(_:),
                            correct: { item, text in await model.changeMemory(.correct(item, text), query: "", reloadSettings: false) }
                        )
                        HistorySection(model: model)
                        if model.turns.isEmpty {
                            if model.scope.isEmpty && !model.grants.isEmpty {
                                StateNotice(text: "Atlas has your choices, but macOS hasn’t confirmed access. Review your source permissions.",
                                            style: .warning, actionTitle: "Review source access") { model.select(.settings) }
                            } else {
                                if model.scope.isEmpty {
                                    StateNotice(text: "Start with an offline sample, or choose one file or message. Atlas doesn’t scan your folders or inbox.")
                                    OfflineSamplePanel(model: model)
                                    AdaptiveControlRow {
                                        Button("Choose a file…") { model.showingContextExcerpt = true }
                                        Button("Find a message…") { model.directMailAskDraft = DirectMailAskDraft(phrase: "") }
                                    }
                                } else {
                                    StateNotice(text: "Choose the sources for your question. Atlas answers on this Mac and shows where each answer comes from.")
                                }
                            }
                        }
                        ForEach(model.turns) { turn in TurnView(model: model, turn: turn).id(turn.id) }
                    }
                    .padding(Space.xl).readingColumn()
                }
                .onChange(of: model.turns.count) { _, _ in
                    if let last = model.turns.last { withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(last.id, anchor: .bottom) } }
                }
                .onChange(of: model.reopenedTurnID) { _, id in
                    if let id { withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(id, anchor: .bottom) } }
                }
                .onAppear {
                    if let id = model.takeSpaceReturnFocus() { proxy.scrollTo(id, anchor: .bottom) }
                }
            }
            Divider()
            Composer(model: model).padding(Space.lg).readingColumn().background(theme.background)
        }
        .sheet(isPresented: $showingWorkflowCheck) { WorkflowPreflightSheet(model: model).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $showingPreparationWorkflow) { PreparationWorkflowSheet(model: model).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $showingGoalPlan) { GoalPlanSheet(model: model).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $showingCalculator) { CalculatorSheet(calculate: model.calculateDetailed).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $model.showingContextExcerpt) { ContextExcerptSheet(model: model).atlasForegroundPrivacy(always: true) }
        .sheet(item: $model.directMailAskDraft) { draft in
            DirectMailAskSheet(model: model, initialPhrase: draft.phrase, initialQuestion: draft.localQuestion).atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $model.showingChangesFromAsk, onDismiss: model.clearChangesPage) {
            ChangesSheet(model: model)
                .atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $model.showingCapabilities) {
            ScrollView {
                VStack(alignment: .leading, spacing: Space.md) {
                    HStack {
                        PageHeader(title: "What Atlas can do", subtitle: "Based on what this Mac has set up right now.")
                        Button("Done") { model.showingCapabilities = false }
                    }
                    AtlasCapabilitiesList(model: model)
                }.padding(Space.xl)
            }
            .frame(minWidth: 480, idealHeight: 520)
            .task { await model.loadCapabilities() }
        }
    }
}

/// The owner's past questions, read from the Core (they survive a restart): search, pin, archive, delete, and open one to see its answer again.
struct HistorySection: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @State private var deletionTarget: HistoryEntry?

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        DisclosureGroup("Past questions", isExpanded: $model.historyExpanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                HStack {
                    TextField("Search your past questions", text: $model.historyQuery)
                        .textFieldStyle(.roundedBorder)
                        .accessibilityLabel("Search your past questions")
                        .onSubmit { Task { await model.loadHistory() } }
                    Picker("Show", selection: $model.historyScope) { ForEach(HistoryScope.allCases, id: \.self) { Text($0.title).tag($0) } }
                        .fixedSize()
                        .onChange(of: model.historyScope) { _, _ in Task { await model.loadHistory() } }
                    Button("Search") { Task { await model.loadHistory() } }
                }
                Text("Past questions stay on this Mac until you delete them. Archiving only hides them. Deletion keeps a content-free mark to stop an old retry; existing backups may still contain the original question and answer.")
                    .font(TextStyle.caption).foregroundStyle(theme.textMuted)
                if let message = model.historyMessage { StateNotice(text: message, style: .problem) }
                content(theme)
            }
            .padding(.top, Space.sm)
        }
        .task(id: model.historyExpanded) { if model.historyExpanded { await model.loadHistory() } }
        .font(TextStyle.body)
        .confirmationDialog("Delete this conversation?", isPresented: Binding(
            get: { deletionTarget != nil }, set: { if !$0 { deletionTarget = nil } }
        )) {
            if let entry = deletionTarget {
                Button("Delete conversation", role: .destructive) { Task { await model.changeHistory(entry, .delete) } }
            }
        } message: {
            Text("This removes the selected question and answer from this Mac’s current history and can’t be undone.")
        }
    }

    @ViewBuilder private func content(_ theme: Theme) -> some View {
        switch model.history {
        case .idle, .loading:
            StateNotice(text: "Loading your past questions.", style: .loading)
        case .empty:
            StateNotice(text: model.historyQuery.isEmpty ? "No past questions here yet." : "No past question matches that search.")
        case .unavailable(let reason):
            StateNotice(text: reason.message, style: .warning)
        case .denied(let text):
            StateNotice(text: text, style: .warning)
        case .failed(let text):
            StateNotice(text: text, style: .problem)
        case .loaded(let page), .partial(let page, _):
            if let note = page.moreNote { StateNotice(text: note, style: .info) }
            ForEach(page.entries) { entry in row(entry, theme) }
        }
    }

    @ViewBuilder private func row(_ entry: HistoryEntry, _ theme: Theme) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: Space.sm) {
            if entry.pinned { Image(systemName: "pin.fill").accessibilityLabel("Pinned") }
            VStack(alignment: .leading, spacing: Space.xs) {
                Button(entry.question) { Task { await model.openHistory(entry) } }
                    .buttonStyle(.borderless)
                    .disabled(entry.answer == .pending && model.busy)
                    .accessibilityHint(entry.answer == .pending ? "Follows the existing question until it finishes." : "Shows this question and its answer again.")
                Text(entry.answerNotice ?? entry.stateLine).font(TextStyle.caption).foregroundStyle(theme.textMuted)
            }
            Spacer()
            ForEach(entry.changes, id: \.self) { change in
                Button(change == .delete ? "Delete…" : change.label, role: change == .delete ? .destructive : nil) {
                    if change == .delete { deletionTarget = entry }
                    else { Task { await model.changeHistory(entry, change) } }
                }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("\(change.label): \(entry.question)")
            }
        }
        .padding(.vertical, Space.xs)
        Divider()
    }
}

struct TurnView: View {
    @ObservedObject var model: AppModel
    let turn: Turn
    @AppStorage(SavedContextPreference.automaticKey) private var showSavedContext = false
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.scenePhase) private var phase
    @FocusState private var keyboardCitation: CitationFocusAnchor.Target?
    @AccessibilityFocusState private var readsCitation: CitationFocusAnchor.Target?
    @State private var evidenceOrigin: CitationFocusAnchor?

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.md) {
            Text(turn.question).font(TextStyle.body).foregroundStyle(theme.textPrimary)
                .padding(Space.md).background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.medium)).accessibilityLabel("You asked: \(turn.question)")
            if let phase = turn.phase, turn.answer == nil || !phase.isTerminal { PhaseLabel(phase: phase) }
            if let id = turn.taskID, model.devices.contains(where: { !$0.revoked }) {
                TaskHandoffControls(model: model, taskID: id)
            }
            if let id = turn.taskID {
                SpecialistWorkPanel(taskID: id, allowed: Set(model.scope), accessEpoch: model.memoryEpoch, read: model.readSpecialistReceipt)
            }
            if let id = turn.taskID, turn.phase?.isTerminal == true, turn.answer != nil {
                PublicResearchPanel(taskID: id, research: model.publicResearch, availability: model.publicResearchAvailability)
            }
            if let ending = turn.ending, ending.kind != .completed {
                // the phase label already names an end without an answer; with an answer (limitations, no evidence) the headline says what it is
                let headline = turn.answer != nil || ending.kind == .insufficientEvidence ? [ending.headline + "."] : []
                StateNotice(text: (headline + [ending.detail, ending.nextStep].compactMap { $0 } + ending.evidenceNotes).joined(separator: " "),
                            style: ending.kind == .completedWithLimitations || ending.kind == .insufficientEvidence ? .warning : .info)
            }
            if let message = turn.failure { StateNotice(text: message + " Your question is still in the box so you can try again.", style: .problem) }
            if let found = turn.found { FoundView(found: found) }
            if let note = turn.note { StateNotice(text: note, style: .info) }
            if let answer = turn.answer {
                Text(answer.text).font(TextStyle.body).textSelection(.enabled).foregroundStyle(theme.textPrimary).accessibilityLabel("Atlas answered: \(answer.text)")
                Text(answer.trust).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                if let language = answer.languageLine { Text(language).font(.caption).foregroundStyle(theme.textSecondary) }
                if let space = model.spaceForAnswer(turn) {
                    Button("Open in " + space.title) { model.openAnswerSpace(turn) }
                        .accessibilityHint("Opens this Space and keeps a route back to your question.")
                }
                if let id = turn.taskID, model.turns.last?.taskID == id, turn.phase?.isTerminal == true {
                    QuestionMemoryPreview(question: turn.question, epoch: model.memoryEpoch, allowed: !model.busy,
                                          read: { _ in try await model.loadTaskMemoryContext(id) }, answered: true,
                                          automatic: showSavedContext)
                        .id(id)
                }
                Button { model.readAloud(answer) } label: { Label(model.reading ? "Stop reading" : "Read aloud", systemImage: model.reading ? "speaker.slash" : "speaker.wave.2") }
                    .buttonStyle(.borderless).accessibilityHint("Reads the answer with your Mac's voice. Nothing is sent anywhere.")
                ForEach(answer.notices, id: \.self) { StateNotice(text: $0, style: .warning) }
                ForEach(answer.notSearched, id: \.self) { StateNotice(text: $0, style: .info) }
                ForEach(answer.conflicts.indices, id: \.self) { group in
                    VStack(alignment: .leading, spacing: Space.sm) {
                        Text("Different figures in your sources").font(TextStyle.secondary)
                        Text("Dates refer to the displayed source versions. Atlas has not established which figure is authoritative.")
                            .font(TextStyle.caption)
                        ForEach(answer.conflicts[group].indices, id: \.self) { index in
                            let figure = answer.conflicts[group][index]
                            let citation = answer.citations[figure.citation]
                            let anchor = CitationFocusAnchor(turn: turn.id, citation: citation, conflict: (group, index))
                            Button { openEvidence(anchor) } label: {
                                Text("\(figure.value) · \(citation.label) · \(figure.dated.map { String($0.prefix(10)) } ?? "Date unknown")")
                                    .frame(minHeight: Metrics.minimumHit, alignment: .leading)
                            }
                            .buttonStyle(.borderless)
                            .accessibilityFocused($readsCitation, equals: anchor.target)
                            .focused($keyboardCitation, equals: anchor.target)
                            .accessibilityHint("Opens the source for this figure.")
                        }
                        if answer.conflictRemainders[group] > 0 {
                            Text("\(answer.conflictRemainders[group]) more differing values are not shown.").font(TextStyle.caption)
                        }
                    }
                }
                if answer.citations.isEmpty { Text(Catalogue.shared.noCitations).font(TextStyle.secondary).foregroundStyle(theme.textMuted) }
                if !answer.citations.isEmpty {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 180), spacing: Space.sm, alignment: .leading)], alignment: .leading, spacing: Space.sm) {
                        ForEach(answer.citations) { citation in
                            let anchor = CitationFocusAnchor(turn: turn.id, citation: citation)
                            CitationChip(label: citation.label) { openEvidence(anchor) }
                                .accessibilityFocused($readsCitation, equals: anchor.target)
                            .focused($keyboardCitation, equals: anchor.target)
                        }
                    }
                }
                Group {
                    if let coverage = answer.coverageLine { Text(coverage) }
                    ForEach(answer.sourceCoverageLines, id: \.self) { Text($0) }
                    Text(answer.modelLine)
                }.font(TextStyle.caption).foregroundStyle(theme.textMuted)
            }
        }
        .onChange(of: model.evidenceRequest) { old, current in
            if current != nil, model.evidenceTaskID != turn.taskID { evidenceOrigin = nil }
            guard old != nil, current == nil, NSApplication.shared.isActive, phase == .active,
                  let origin = evidenceOrigin, let latest = model.turns.first(where: { $0.id == origin.turn }) else { return }
            evidenceOrigin = nil
            let target = origin.survivingTarget(in: latest.answer)
            readsCitation = target
            keyboardCitation = target
        }
        .onChange(of: phase) { _, current in
            if current != .active { evidenceOrigin = nil; readsCitation = nil; keyboardCitation = nil }
        }
    }

    private func openEvidence(_ anchor: CitationFocusAnchor) {
        guard phase == .active else { return }
        evidenceOrigin = anchor
        Task { await model.showEvidence(turn: turn, citation: anchor.citation) }
    }
}

/// UC-L08: what Atlas found when the model was not available. Labelled as found, never as an answer: no answer was written.
struct FoundView: View {
    let found: SearchOnlyView
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(SearchOnlyView.heading).font(TextStyle.headline).foregroundStyle(theme.textPrimary).accessibilityAddTraits(.isHeader)
            Text(SearchOnlyView.explanation).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
            if let notice = found.notice { StateNotice(text: notice, style: .info) }
            ForEach(found.passages, id: \.sourceID) { passage in
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(passage.title).font(TextStyle.body).foregroundStyle(theme.textPrimary)
                    Text(passage.excerpt).font(TextStyle.secondary).textSelection(.enabled).foregroundStyle(theme.textSecondary)
                    Text("\(passage.source). \(passage.place)").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Found in \(passage.source), \(passage.title), \(passage.place): \(passage.excerpt)")
            }
        }
    }
}

struct Composer: View {
    @ObservedObject var model: AppModel
    @FocusState private var focused: Bool
    @State private var cricketDraft: CricketDraft?
    @State private var fileQuestion: FileQuestion?
    @State private var sourceChoiceDraft: String?

    private struct FileQuestion: Identifiable {
        let id = UUID()
        let text: String
    }
    private struct CricketDraft: Identifiable {
        let id = UUID()
        let text: String
    }
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    @Environment(\.scenePhase) private var scenePhase
    private var dictating: Bool { model.voiceState.isListening || model.voiceState == .asking || model.voiceState.needsReview }

    private var onDemandDraft: String? {
        guard scenePhase == .active, !dictating, !model.busy, !model.reviewingAdminLetter,
              model.voiceConversation == nil, model.privateSnapshotsAvailable, !model.importingModelPack else { return nil }
        return ContextExcerpt.reviewQuestion(model.question)
    }

    private var needsSourceChoice: Bool {
        !model.canSendQuestion && model.composerSources.isEmpty && onDemandDraft != nil
    }

    private var isChoosingSource: Bool {
        guard needsSourceChoice, let sourceChoiceDraft else { return false }
        return sourceChoiceDraft.utf8.elementsEqual(model.question.utf8)
    }

    private func submitQuestion() -> Bool {
        guard scenePhase == .active, NSApp.isActive, !dictating, !model.busy else { return false }
        if model.canSendQuestion {
            sourceChoiceDraft = nil
            Task { await model.ask() }
            return true
        }
        guard needsSourceChoice else { return false }
        sourceChoiceDraft = model.question
        return true
    }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.sm) {
            if let notice = model.failure, model.turns.last?.failure != nil { Text(notice).font(TextStyle.caption).foregroundStyle(theme.destructive) }
            if model.reviewingAdminLetter {
                AdaptiveControlRow {
                    Text("This review searches only your enabled Documents and Mail.").font(TextStyle.caption)
                    Button("Clear review") { model.clearAdminReview() }.disabled(model.busy)
                }
            }
            if model.voiceConversation != nil {
                AdaptiveControlRow {
                    Text("Voice conversation is on. Review and send each question. The microphone reopens after the spoken answer.")
                        .font(TextStyle.caption)
                    Button("End voice conversation") { model.stopVoiceConversation() }
                }
            } else if model.voice.availability.isAvailable {
                Button("Start voice conversation") { model.startVoiceConversation() }.disabled(dictating || model.busy)
                    .accessibilityHint("Listens on this Mac only and waits for you to send each question.")
            }
            if case .reviewing(let transcript) = model.voiceState {
                VoiceTranscriptReview(text: transcript, accept: model.voice.acceptReview(_:), discard: model.voice.cancel)
                    .id(transcript)
            }
            TextEditor(text: $model.question)
                .font(TextStyle.body)
                .disabled(dictating)
                .focused($focused)
                .frame(minHeight: 44, maxHeight: 140)
                .scrollContentBackground(.hidden)
                .padding(Space.sm)
                .background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.medium))
                .accessibilityLabel("Your question")
                .accessibilityIdentifier("atlas-mac-question-field")
                .accessibilityHint("Press Return to continue, or Shift and Return for a new line")
                .onKeyPress(.return, phases: .down) { press in
                    guard scenePhase == .active, press.modifiers.isEmpty, submitQuestion() else { return .ignored }
                    return .handled
                }
            AdaptiveControlRow {
                if model.voice.availability.isAvailable {
                    Button { model.toggleVoice() } label: {
                        Image(systemName: model.voiceState.isListening ? "mic.fill" : "mic")
                            .frame(minWidth: Metrics.minimumHit, minHeight: Metrics.minimumHit)
                    }
                        .accessibilityLabel(model.voiceState.isListening ? "Stop dictating" : "Dictate your question")
                        .keyboardShortcut("d", modifiers: [.command, .shift])
                        .disabled(model.voiceState.needsReview || model.voiceState == .asking || model.busy)
                }
                if model.busy {
                    Button("Stop") { Task { await model.cancel() } }.keyboardShortcut(".", modifiers: .command)
                        .disabled(model.runningPhase == nil)
                } else {
                    Button { _ = submitQuestion() } label: {
                        Text(needsSourceChoice ? "Choose a source" : "Send")
                    }
                        .buttonStyle(.borderedProminent).tint(theme.accent)
                        .disabled(dictating || scenePhase != .active || (!model.canSendQuestion && !needsSourceChoice))
                    if model.voiceConversation == nil {
                        Button("Send and read aloud") { Task { await model.ask(readWhenReady: true) } }
                            .disabled(dictating || !model.canSendQuestion || model.composerSources.isEmpty)
                            .accessibilityHint("Speaks this answer on your Mac without turning on the microphone.")
                    }
                }
            }
            if let draft = onDemandDraft, model.canSendQuestion || isChoosingSource {
                if isChoosingSource {
                    StateNotice(text: "Choose one file or find one email for this question. Nothing has been searched or sent.")
                }
                AdaptiveControlRow {
                    Button("Use a file for this question…") {
                        sourceChoiceDraft = nil
                        fileQuestion = FileQuestion(text: draft)
                    }
                        .accessibilityHint("Opens a local preview. Choose a file and review its text before asking.")
                    Button("Use an email for this question…") {
                        sourceChoiceDraft = nil
                        model.directMailAskDraft = DirectMailAskDraft(phrase: "", localQuestion: draft)
                    }
                    .accessibilityHint("Opens a blank mailbox search. Your question never goes to the mail provider.")
                    if isChoosingSource {
                        Button("Cancel source choice") { sourceChoiceDraft = nil }
                    }
                }
            }
            if !model.reviewingAdminLetter, !model.busy, !dictating, scenePhase == .active,
               let draft = CricketQueryOffer.draft(model.question) {
                Button("Review in Test cricket") { cricketDraft = CricketDraft(text: draft) }
                    .accessibilityHint("Copies this draft to the local cricket panel without sending it or changing your question.")
            }
            if model.composerSources.count > 1, !model.reviewingAdminLetter {
                Button("Ask with specialists") { Task { await model.ask(useSpecialists: true) } }
                    .disabled(dictating || !model.canAskWithSpecialists)
                    .accessibilityHint("Checks each selected local source separately before composing an answer. Cannot take actions.")
            }
            if AskDraft.isTooLong(model.question) {
                StateNotice(text: AskDraft.tooLongMessage, style: .warning)
            }
            if !model.reviewingAdminLetter {
                QuestionMemoryPreview(question: model.question, epoch: model.memoryEpoch,
                                      allowed: model.canAskSavedFacts && !dictating, read: model.previewMemoryContext(_:))
                Button("Ask saved facts only", action: model.askSavedFacts)
                    .disabled(dictating || !model.canAskSavedFacts)
                    .accessibilityHint("Looks up your current saved facts without asking the model or adding to history.")
                PublicResearchPanel(taskID: "public-only", research: { _, query in try await model.standalonePublicSearch(query) },
                                    availability: model.publicResearchAvailability)

            }
            if let stopNotice = model.stopNotice { StateNotice(text: stopNotice) }
            if case .failed(let why) = model.voiceState { Text(why).font(TextStyle.caption).foregroundStyle(theme.destructive) }
            AdaptiveControlRow {
                Text(model.composerScopeLine).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                if !model.scope.isEmpty && !model.reviewingAdminLetter {
                    Menu("Sources for this question") {
                        ForEach(model.scope, id: \.self) { source in
                            Toggle(Catalogue.shared.sourceKinds[source] ?? source.capitalized, isOn: Binding(
                                get: { model.composerSources.contains(source) },
                                set: { model.setComposerSource(source, included: $0) }
                            ))
                            .disabled(AskSources.isPrivateType(source) && !model.canChoosePrivateAskScope)
                        }
                        if model.scope.contains(where: AskSources.isPrivateType) {
                            Text("Write the draft first. Finance and Health apply only to this exact question. Their records aren’t sent to public research.")
                        }
                    }.disabled(model.busy || dictating)
                }
            }
        }
        .sheet(item: $fileQuestion) { draft in
            ContextExcerptSheet(model: model, initialQuestion: draft.text).atlasForegroundPrivacy(always: true)
        }
        .sheet(item: $cricketDraft) { draft in
            CricketInterestsView(initialQuestion: draft.text, statistics: model.testCricketStats,
                                 lookup: model.historicalCricket, importArchive: model.importCricketArchive)
        }
        .onAppear { focused = true }
        .task(id: model.composeFocusRequest) {
            guard let id = model.composeFocusRequest else { return }
            await Task.yield()
            guard !Task.isCancelled, model.consumeComposeFocus(id) else { return }
            if !dictating { focused = true }
        }
        .onChange(of: model.question) { _, _ in sourceChoiceDraft = nil; model.privateAskDraftDidChange() }
        .onChange(of: model.scope) { _, _ in sourceChoiceDraft = nil; model.privateAskDraftDidChange() }
        .onChange(of: model.privateSnapshotEpoch) { _, _ in sourceChoiceDraft = nil; fileQuestion = nil }
        .onDisappear { sourceChoiceDraft = nil; model.stopVoiceConversation(); model.clearPrivateAskScope() }
        .onChange(of: scenePhase) {
            if scenePhase != .active { sourceChoiceDraft = nil }
            if scenePhase == .background { cricketDraft = nil; fileQuestion = nil }
            if scenePhase == .background { model.stopVoiceConversation(); model.clearPrivateAskScope() }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) { _ in
            if model.voiceState != .asking { model.stopVoiceConversation() }
        }
    }
}

// MARK: Library

struct LibraryView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @State private var memorySource: LibraryResult?
    @State private var showsUnreadable = false
    @State private var showsAttachmentPreview = false
    @State private var showsMailboxAttachmentSearch = false
    @State private var priorityMessage: String?
    @State private var priorityTicket = UUID()

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Library", subtitle: model.libraryOfflineDraft ? "Review your local search." : model.scopeLine)
                Button("Find or open a file or email…") { model.showingContextExcerpt = true }
                HStack {
                    TextField("Search your sources", text: $model.libraryQuery)
                        .textFieldStyle(.roundedBorder)
                        .accessibilityLabel("Search your sources")
                        .onSubmit { Task { await model.searchLibrary() } }
                    Button("Search") { Task { await model.searchLibrary() } }.disabled(!model.canSearchLibrary)
                    Button("Clear", action: model.clearLibrarySearch).disabled(model.libraryQuery.isEmpty && !model.libraryReceiptOnly && !model.libraryOfflineDraft)
                }
                if model.canSearchDocumentOCRDrafts && !model.libraryReceiptOnly {
                    OCRDraftSearchPanel(model: model).atlasForegroundPrivacy(always: true)
                }
                if model.libraryReceiptOnly {
                    Text("Receipt lookup searches enabled Documents and Mail only. No file opens automatically.").font(.caption)
                } else if !model.scope.isEmpty {
                    HStack {
                        Menu("Sources to search") {
                            ForEach(model.scope, id: \.self) { source in
                                Toggle(Catalogue.shared.sourceKinds[source] ?? source.capitalized, isOn: Binding(
                                    get: { model.selectedLibrarySources.contains(source) },
                                    set: { model.setLibrarySource(source, included: $0) }
                                ))
                            }
                        }
                        if model.selectedLibrarySources.isEmpty { Text("Select a source to search.").font(.caption) }
                        else { Text("Finance and Health are off unless selected.").font(.caption) }
                    }
                }
                if model.libraryOfflineDraft {
                    Text("Review the text and sources, then choose Search. Atlas won’t generate an answer or use the Internet.")
                        .font(.caption)
                }
                if !model.selectedLibrarySources.isEmpty {
                    SourceIndexProgressPanel(model: model, visibleSources: model.selectedLibrarySources)
                }
                if let priorityMessage { StateNotice(text: priorityMessage) }
                content(theme)
                if model.canSearchMailboxAttachments && !model.libraryReceiptOnly {
                    Button("Search attachments across Mail…") { showsMailboxAttachmentSearch = true }
                }
                if AttachmentPreviewWorker.available {
                    Button("Review an exported email attachment…") { showsAttachmentPreview = true }
                }
                if !Set(model.selectedLibrarySources).isDisjoint(with: ["documents", "mail"]) {
                    Button("Check unreadable items…") { showsUnreadable = true }
                        .help("See which local files could not be searched and why.")
                }
            }
            .padding(Space.xl).readingColumn()
        }
        .sheet(isPresented: $showsMailboxAttachmentSearch) {
            MailboxAttachmentSearchPanel(model: model).atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $model.showingContextExcerpt) { ContextExcerptSheet(model: model).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $showsAttachmentPreview) { AttachmentPreviewSheet().atlasForegroundPrivacy(always: true) }
        .sheet(item: $memorySource) { source in
            MemoryPrivacyPanel(source: source.id, preview: model.previewMemoryPrivacy(sourceID:), erase: model.deletePrivacyMatches(_:))
                .atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $showsUnreadable, onDismiss: model.clearUnreadableFiles) {
            UnreadableFilesSheet(model: model, sources: Set(model.selectedLibrarySources))
                .atlasForegroundPrivacy(always: true)
        }
        .onChange(of: model.selectedLibrarySources) {
            if Set(model.selectedLibrarySources).isDisjoint(with: ["documents", "mail"]) { showsUnreadable = false }
        }
        .onChange(of: model.grants.compactMap { $0["grant_id"] as? String }.sorted()) {
            memorySource = nil; priorityTicket = UUID(); priorityMessage = nil
        }
    }

    @ViewBuilder private func content(_ theme: Theme) -> some View {
        switch model.library {
        case .idle:
            StateNotice(text: "Find a file with Spotlight or open one directly. Atlas doesn’t scan Documents or Mail to build its own library.")
        case .loading:
            StateNotice(text: "Searching.", style: .loading)
        case .empty:
            StateNotice(text: model.libraryReceiptOnly
                ? "No receipt matches in the Documents and Mail Atlas has read."
                : "No matches in the sources you selected.")
        case .unavailable(let reason):
            StateNotice(text: reason.message, style: .warning)
        case .denied(let text):
            StateNotice(text: text, style: .warning)
        case .failed(let text):
            StateNotice(text: text, style: .problem)
        case .loaded(let page):
            results(page, note: nil, theme)
        case .partial(let page, let note):
            results(page, note: note, theme)
        }
    }

    @ViewBuilder private func results(_ page: LibraryPage, note: String?, _ theme: Theme) -> some View {
        if let note { StateNotice(text: note, style: .warning) }
        else if let coverage = page.coverageLine { Text(coverage).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
        HStack {
            Picker("Show", selection: $model.libraryFilter) {
                Text("All sources").tag(String?.none)
                ForEach(page.types, id: \.self) { type in Text(Catalogue.shared.sourceKinds[type] ?? type).tag(Optional(type)) }
            }.fixedSize()
            Picker("Sort by", selection: $model.librarySort) { ForEach(LibrarySort.allCases, id: \.self) { Text($0.rawValue).tag($0) } }.fixedSize()
        }
        ForEach(model.librarySort.apply(page.results).filter { model.libraryFilter == nil || $0.sourceType == model.libraryFilter }) { row in
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(row.title).font(TextStyle.headline).foregroundStyle(theme.textPrimary)
                Text("\(row.kind), \(row.place)").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                Text(row.excerpt).font(TextStyle.body).foregroundStyle(theme.textSecondary)
                Button("Review linked memories…") { memorySource = row }
                if row.sourceType == "mail" {
                    Menu("Briefing priority") {
                        Button("Show this message in my briefing") { markMail(row, include: true) }
                        Button("Remove briefing mark") { markMail(row, include: false) }
                    }
                }
            }
            .padding(.vertical, Space.sm)
            .accessibilityElement(children: .contain)
            Divider()
        }
    }

    private func markMail(_ item: LibraryResult, include: Bool) {
        let ticket = UUID()
        priorityTicket = ticket
        priorityMessage = nil
        Task {
            let confirmed = await model.markBriefingMail(item, include: include)
            guard priorityTicket == ticket, model.selection == .library else { return }
            if confirmed {
                priorityMessage = include ? "Marked for seven days. It can appear if email priorities are enabled in your briefing."
                                          : "Removed this briefing mark. The email itself was not changed."
            } else {
                priorityMessage = "Atlas couldn’t confirm the briefing mark. Check that Mail access is still enabled."
            }
        }
    }

}

// MARK: Calendar, Contacts and Notes

struct RecordsView: View {
    @ObservedObject var model: AppModel
    let domain: OwnDomain
    @State private var editingDetails: OwnRecord?
    @State private var adding = false
    @State private var bulkRows: [OwnRecord]?
    @State private var groceryChanges: Set<String> = []
    @State private var groceryNotice: String?
    @State private var groceryCopyNotice: String?
    @State private var paperworkChanges: Set<String> = []
    @State private var paperworkNotice: String?
    @State private var journeyFilter: JourneyStatus?
    @State private var projectFilter: ApplicationStage?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.locale) private var locale

    private var recordsSubtitle: String {
        switch domain {
        case .inventory: return "Track items you own, where they are, and their warranties or returns."
        case .admin: return "Keep official letters, deadlines, evidence notes and unsent drafts on this Mac."
        case .projects: return "Track deliverables, decisions, deadlines and prerequisites on this Mac."
        case .commitments: return "Keep dates, personal preferences and unsent messages you choose to save."
        case .groceries: return "Keep your shopping list here. Mark items bought without placing an order."
        default: return "Your own \(domain.title.lowercased()). Atlas can use these to answer and to point things out."
        }
    }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        let state = model.ownRecords[domain] ?? .idle
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                HStack {
                    PageHeader(title: domain.title, subtitle: recordsSubtitle)
                    Button { adding = true } label: { Label("Add", systemImage: "plus") }
                        .keyboardShortcut("n", modifiers: .command)
                        .accessibilityLabel("Add to \(domain.title)")
                        .accessibilityIdentifier("atlas-add-record")
                }
                if domain == .calendar {
                    CalendarPlannerPanel(accessStamp: model.goalPreviewAccessStamp, appleAvailable: model.scope.contains("calendar"),
                                         plan: model.planCalendar(starts:ends:minutes:apple:),
                                         nativeCalendars: model.readNativeLocalCalendars,
                                         addNative: model.addNativeCalendarBlock(calendar:grant:title:start:end:request:)) { draft in
                        await model.add(draft)
                    }
                }
                if domain == .inventory {
                    PublicResearchPanel(taskID: "shopping-public", research: { _, query in try await model.standalonePublicSearch(query) },
                                        availability: model.publicResearchAvailability, shopping: true)
                    OwnershipQuotePanel()
                    PurchasePreviewPanel(read: model.readPurchasePreview(_:)) { offer in
                        guard let deadline = offer.cutoff, Date() < deadline else { return }
                        await model.propose(action: "shopping.purchase", payload: offer.exactApprovalPayload)
                    }
                }
                if domain == .projects || domain == .travel, let note = model.spaceWorkNotice { StateNotice(text: note) }
                if domain == .projects {
                    ConnectedProjectsPanel(epoch: model.workProjectsEpoch, read: model.readConnectedWorkProjects)
                    GitHubIssuesPanel(epoch: model.workProjectsEpoch, read: model.readGitHubWorkIssues)
                }
                if domain == .travel {
                    PublicResearchPanel(taskID: "travel-public", research: { _, query in try await model.standalonePublicSearch(query) },
                                        availability: model.publicResearchAvailability, travel: true)
                    TripComparisonPanel(read: model.compareTrips(_:))
                    TravelBookingPreviewPanel(
                        read: model.readBookingPreview(_:), run: model.travelBookingPlan(_:applying:),
                        abandon: model.closeTravelWorkflowReview(_:), activity: { model.select(.activity) }, epoch: model.travelConnectionEpoch
                    ) { offer in
                        await model.propose(action: "travel.book", payload: offer.exactApprovalPayload)
                    }
                }
                if let label = model.undoLabel {
                    VStack(alignment: .leading, spacing: Space.xs) {
                        HStack {
                            Label(label, systemImage: "checkmark.circle").foregroundStyle(theme.textSecondary)
                            Spacer()
                            if model.undoActionID != nil {  // gone once the Core will refuse it again (an unknown remote outcome)
                                Button("Undo") { Task { await model.undoLast(domain: domain) } }
                            }
                            Button("Dismiss") { model.dismissUndo() }
                        }
                        if let message = model.undoFailure {
                            Text(message).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                        }
                    }.padding(Space.md).background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.medium))
                }
                if model.bulkUndoIDs[domain] != nil {
                    Button("Undo last bulk change") { Task { await model.undoBulk(domain) } }
                        .disabled(model.bulkUndoInProgress.contains(domain))
                }
                if let message = model.bulkUndoMessages[domain] { StateNotice(text: message) }
                if let page = model.recordPages[domain], page.total > 0 {
                    LabeledContent(page.summary) {
                        if let previous = page.previous { Button("Previous records") { Task { await model.loadRecords(domain, cursor: previous) } } }
                        if let next = page.next { Button("Next records") { Task { await model.loadRecords(domain, cursor: next) } } }
                    }.font(.caption)
                }
                switch state {
                case .loaded(let rows), .partial(let rows, _):
                    if case .partial(_, let warning) = state { StateNotice(text: warning, style: .warning) }
                    let recordPage = model.recordPages[domain]
                    let otherPages = recordPage?.previous != nil || recordPage?.next != nil || (recordPage.map { $0.total > $0.count } ?? false)
                    RecordReconciliationPanel(domain: domain, rows: rows, otherPages: otherPages)
                    if domain == .travel {
                        if journeyFilter == nil || journeyFilter == .planned {
                            TripReadinessPanel(records: rows, otherPages: otherPages)
                        }
                        Picker("Trips", selection: $journeyFilter) {
                            Text("All").tag(JourneyStatus?.none)
                            ForEach(JourneyStatus.allCases, id: \.self) { Text($0.title).tag(Optional($0)) }
                        }.pickerStyle(.segmented)
                        if listedRows(rows).isEmpty { StateNotice(text: "No trips match this status.") }
                    }
                    if domain == .projects {
                        ApplicationFollowUpPanel(records: listedRows(rows), otherPages: otherPages) { editingDetails = $0 }
                        Picker("Show", selection: $projectFilter) {
                            Text("All projects and applications").tag(ApplicationStage?.none)
                            ForEach(ApplicationStage.allCases, id: \.self) { stage in
                                Text(stage == .project ? "Projects only" : "Applications: " + stage.title).tag(Optional(stage))
                            }
                        }
                        if listedRows(rows).isEmpty { StateNotice(text: "Nothing matches this filter.") }
                    }
                    if rows.count > 1 && domain != .groceries { Button("Change multiple records…") { bulkRows = rows } }
                    if domain == .admin {
                        Text("Open letters with recorded deadlines appear first, earliest deadline first.").font(.caption)
                        if let paperworkNotice { StateNotice(text: paperworkNotice, style: .warning) }
                    }
                    if domain == .groceries, let groceryNotice { StateNotice(text: groceryNotice, style: .warning) }
                    if domain == .groceries {
                        let needed = GroceryChecklist.copyable(rows)
                        if !needed.isEmpty {
                            Button(otherPages ? "Copy needed items shown" : "Copy needed items") {
                                copyGroceryChecklist(needed)
                            }.accessibilityHint("Copies item names and quantities only, without private notes.")
                            if let groceryCopyNotice { StateNotice(text: groceryCopyNotice) }
                            DisclosureGroup("Preview the copyable list") {
                                Text(needed).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                            }
                            if otherPages { Text("Copies only this page. Use Previous or Next records to copy items on another page.").font(.caption) }
                        }
                    }
                    ForEach(listedRows(rows)) { row in
                        VStack(alignment: .leading, spacing: Space.sm) {
                            Text(row.title).font(TextStyle.headline).foregroundStyle(theme.textPrimary).accessibilityAddTraits(.isHeader)
                            let detail = row.detail(for: domain, locale: locale)
                            if !detail.isEmpty { Text(detail).font(TextStyle.secondary).foregroundStyle(theme.textSecondary).fixedSize(horizontal: false, vertical: true) }
                            if domain == .travel {
                                if JourneyStatus.of(row) == .planned {
                                    TripPreparationView(model: model, trip: row)
                                    TripPackingPanel(trip: row, save: model.saveTripPacking(_:for:), preview: model.previewLegacyPacking(_:place:start:key:sealed:)).id(row.version)
                                }
                                TripJournalPanel(trip: row, write: model.saveTripJournal(_:for:)).id(row.version)
                            }
                            ViewThatFits(in: .horizontal) {
                                HStack(alignment: .top) { recordActions(row) }.fixedSize(horizontal: true, vertical: false)
                                VStack(alignment: .leading, spacing: Space.sm) { recordActions(row) }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, Space.sm)
                        .accessibilityElement(children: .contain)
                        Divider()
                    }
                case .empty: StateNotice(text: domain.emptyText)
                case .loading, .idle: StateNotice(text: "Loading.", style: .loading)
                case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
                case .denied(let text): StateNotice(text: text, style: .warning)
                case .failed(let text): StateNotice(text: text, style: .problem)
                }
            }
            .padding(Space.xl).readingColumn()
        }
        .onChange(of: domain) { groceryCopyNotice = nil }
        .task(id: domain) { await model.loadRecords(domain) }
        .sheet(item: $editingDetails) { row in
            InventoryEditSheet(domain: domain, record: row, projects: model.projectRecords, save: model.editOwnDetail(_:draft:))
                .atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $adding) { AddRecordSheet(model: model, domain: domain, close: { adding = false }).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: Binding(get: { bulkRows != nil }, set: { if !$0 { bulkRows = nil } })) {
            if let bulkRows { BulkRecordsSheet(model: model, domain: domain, rows: bulkRows).atlasForegroundPrivacy(always: true) }
        }
    }

    @ViewBuilder
    private func recordActions(_ row: OwnRecord) -> some View {
        if domain == .groceries {
            let action = row.fields["status"] == "bought" ? "Need again" : "Mark bought"
            Button(action) { changeGrocery(row) }
                .disabled(groceryChanges.contains(row.id))
                .accessibilityLabel("\(action): \(row.title)")
        }
        if domain == .admin {
            let action = row.fields["status"] == "resolved" ? "Reopen" : "Mark resolved"
            Button(action) { changePaperwork(row) }
                .disabled(paperworkChanges.contains(row.id))
                .accessibilityLabel("\(action): \(row.title)")
                .accessibilityHint("Updates only this local record. No reply is sent.")
                .help("Updates only this local record. No reply is sent.")
        }
        if domain == .inventory || domain == .admin || domain == .projects || domain == .commitments || domain == .groceries {
            Button("Edit") { editingDetails = row }.accessibilityLabel("Edit \(row.title)")
        }
        if domain == .inventory && InventoryReceiptLookup.query(for: row) != nil {
            Button("Find receipt") { model.draftReceiptLookup(row) }
                .disabled(!model.canDraftReceiptLookup)
                .accessibilityLabel("Find receipt for \(row.title)")
                .accessibilityHint("Drafts a local Library search. Atlas does not send anything.")
                .help("Drafts a local Library search. Clear an existing search first; enable Documents or Mail.")
        }
        if domain == .admin || domain == .projects {
            Button("Review in Ask") { model.prepareRecordReview(row, domain: domain) }
                .disabled(!model.hasAdminReviewSources || model.busy || !model.question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .accessibilityLabel("Review \(row.title) in Ask")
                .accessibilityHint("Opens a draft question for you to review and send.")
                .help("Opens a draft question for you to review and send. Enable Documents or Mail first.")
        }
        if domain == .projects || domain == .travel {
            Button("Save link in Space") { Task { await model.pinOwnedSpaceRecord(row, domain: domain) } }
                .accessibilityLabel("Save link to \(row.title) in Space")
                .accessibilityHint("Keeps a link to this exact record, without making a copy.")
        }
        Button("Remove", role: .destructive) { Task { await model.archive(row, in: domain) } }
            .accessibilityLabel("Remove \(row.title)")
            .accessibilityHint("Removes this record. You can undo it right away.")
            .help("Removes it. You can undo this right away.")
    }

    private func listedRows(_ rows: [OwnRecord]) -> [OwnRecord] {
        if domain == .travel, let journeyFilter { return rows.filter { JourneyStatus.of($0) == journeyFilter } }
        if domain == .projects, let projectFilter { return rows.filter { ApplicationStage.of($0) == projectFilter } }
        if domain == .admin { return PaperworkQueue.ordered(rows) }
        guard domain == .groceries else { return rows }
        return rows.filter { $0.fields["status"] != "bought" } + rows.filter { $0.fields["status"] == "bought" }
    }

    private func changeGrocery(_ row: OwnRecord) {
        guard groceryChanges.insert(row.id).inserted else { return }
        groceryNotice = nil
        groceryCopyNotice = nil
        var draft = RecordDraft(grocery: row)
        draft.bought.toggle()
        Task {
            defer { groceryChanges.remove(row.id) }
            groceryNotice = await model.editOwnDetail(row, draft: draft)
        }
    }

    private func copyGroceryChecklist(_ checklist: String) {
        guard domain == .groceries, !checklist.isEmpty else { return }
        let board = NSPasteboard.general
        board.clearContents()
        groceryCopyNotice = board.setString(checklist, forType: .string) ? "Grocery list copied." : "Atlas couldn’t copy the grocery list."
    }

    private func changePaperwork(_ row: OwnRecord) {
        guard domain == .admin, paperworkChanges.insert(row.id).inserted else { return }
        paperworkNotice = nil
        Task {
            defer { paperworkChanges.remove(row.id) }
            paperworkNotice = await model.togglePaperworkStatus(row)
        }
    }
}

struct AddRecordSheet: View {
    @ObservedObject var model: AppModel
    let domain: OwnDomain
    let close: () -> Void
    @State private var draft: RecordDraft
    @State private var startsOn = Date()
    @State private var hasEnd = false
    @State private var endsOn = Date().addingTimeInterval(3600)
    @State private var startPreviewZone: String?
    @State private var endPreviewZone: String?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    init(model: AppModel, domain: OwnDomain, close: @escaping () -> Void) {
        self.model = model; self.domain = domain; self.close = close
        _draft = State(initialValue: RecordDraft(domain: domain))
    }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        var current = draft
        let deviceZone = TimeZone.current.identifier
        let savedDeviceZone = TimeZone.knownTimeZoneIdentifiers.contains(deviceZone) ? deviceZone : "UTC"
        let startZone = startPreviewZone ?? savedDeviceZone
        let endZone = endPreviewZone ?? savedDeviceZone
        let _ = {
            if domain.hasDates {
                current.starts = startsOn; current.ends = hasEnd ? endsOn : nil
                current.startsZone = startZone; current.endsZone = hasEnd ? endZone : nil
            }
        }()
        VStack(alignment: .leading, spacing: Space.lg) {
            Text("Add to \(domain.title)").font(TextStyle.title).accessibilityAddTraits(.isHeader)
            TextField(domain == .contacts ? "Name" : (domain == .travel ? "Where to" : "Title"), text: $draft.title)
                .textFieldStyle(.roundedBorder)
                .accessibilityIdentifier("atlas-record-title")
            switch domain {
            case .notes:
                TextEditor(text: $draft.text).frame(minHeight: 120).padding(Space.xs).background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.small)).accessibilityLabel("Note")
            case .calendar, .travel:
                DatePicker("Starts", selection: Binding(get: { startsOn }, set: { startsOn = $0; startPreviewZone = nil }))
                if let time = ScheduledTimeLabel.preview(startsOn, zone: startZone) { Text("Saving start: " + time).font(.caption) }
                DisclosureGroup("Choose start in another time zone") {
                    LocalTimePanel(endpoint: "start", read: model.resolveLocalTime(_:zone:), apply: { startsOn = $0; startPreviewZone = $1 })
                }
                Toggle("Has an end", isOn: $hasEnd)
                if hasEnd {
                    DatePicker("Ends", selection: Binding(get: { endsOn }, set: { endsOn = $0; endPreviewZone = nil }))
                    if let time = ScheduledTimeLabel.preview(endsOn, zone: endZone) { Text("Saving end: " + time).font(.caption) }
                    DisclosureGroup("Choose end in another time zone") {
                        LocalTimePanel(endpoint: "end", read: model.resolveLocalTime(_:zone:), apply: { endsOn = $0; endPreviewZone = $1 })
                    }
                }
                if domain == .calendar { TextField("Where (optional)", text: $draft.location).textFieldStyle(.roundedBorder) }
                if domain == .travel { TextField("Booking reference (optional)", text: $draft.booking).textFieldStyle(.roundedBorder) }
            case .commitments:
                CommitmentFields(draft: $draft, editing: false)
            case .groceries:
                TextField("Quantity (optional)", text: $draft.groceryQuantity)
                TextField("Note (optional)", text: $draft.text)
            case .projects:
                ProjectRecordFields(draft: $draft, candidates: model.projectRecords, allowsCompletion: false)
            case .admin:
                AdminRecordFields(draft: $draft, editing: false)
            case .inventory:
                TextField("Category (optional)", text: $draft.category)
                TextField("Where it is (optional)", text: $draft.location)
                TextField("Warranty ends (YYYY-MM-DD, optional)", text: $draft.warrantyUntil)
                TextField("Return by (YYYY-MM-DD, optional)", text: $draft.returnBy)
                DisclosureGroup("Receipt and serial references") {
                    TextField("Receipt reference or filename", text: $draft.receiptReference)
                    TextField("Serial reference", text: $draft.serialReference)
                }
                TextField("Notes (optional)", text: $draft.text)
            case .contacts:
                TextField("Phone (optional)", text: $draft.phone).textFieldStyle(.roundedBorder)
                TextField("Email (optional)", text: $draft.email).textFieldStyle(.roundedBorder)
            }
            if let problem = current.problem() { Text(problem).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
            HStack {
                Button("Cancel", action: close).keyboardShortcut(.cancelAction)
                Spacer()
                Button("Add") { Task { if await model.add(current) { close() } } }
                    .disabled(current.problem() != nil).keyboardShortcut(.defaultAction)
                    .accessibilityIdentifier("atlas-confirm-add-record")
            }
        }
        .padding(Space.xl).frame(minWidth: 420)
    }
}

// MARK: Finance

struct FinanceAreaView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Finance", subtitle: "Spending, added up on this Mac from your own transactions.")
                VStack(alignment: .leading, spacing: Space.lg) {
                    if let grant = model.financeGrantID {
                        ConnectedPortfolioPanel(read: { try await model.readConnectedPortfolio(expectedGrant: grant) })
                            .id(model.brokerageConnectionEpoch)
                        PortfolioPreviewPanel(read: model.previewPortfolio(from:), savedActions: .init(
                            read: { try await model.readSavedPortfolio(expectedGrant: grant) },
                            save: { try await model.writeSavedPortfolio(url: $0, revision: $1, review: $2, expectedGrant: grant) },
                            clear: { try await model.clearSavedPortfolio(revision: $0, expectedGrant: grant) }
                        ))
                    } else {
                        PortfolioPreviewPanel(read: model.previewPortfolio(from:))
                    }
                    StatementReconciliationPanel(read: model.previewStatementReconciliation(from:))
                }.id(model.financeGrantID ?? "on-demand-finance-file")
                if let grant = model.financeGrantID {
                    FinanceEntryPanel(save: model.saveFinanceEntry(_:), remove: model.removeFinanceEntry(_:)).id(grant)
                }
                switch model.finance {
                case .loaded(let view), .partial(let view, _):
                    if let grant = model.financeGrantID, let month = view.evidenceMonth, let currency = view.evidenceCurrency {
                        FinanceEvidencePanel(month: month, currency: currency) { month, currency, cursor in
                            try await model.readFinanceEvidence(month: month, currency: currency, cursor: cursor, grant: grant)
                        }.id(grant)
                    }
                    if view.hasSpending {
                        VStack(alignment: .leading, spacing: Space.xs) {
                        Text(view.monthTitle).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                        Text(view.total).font(.system(size: 34, weight: .semibold).monospacedDigit()).foregroundStyle(theme.textPrimary)
                            .accessibilityLabel("Spent in \(view.monthTitle): \(view.total)")
                        if let change = view.changeLine { Text(change).font(TextStyle.secondary).foregroundStyle(theme.textSecondary) }
                        ForEach(view.notices, id: \.self) { notice in Text(notice).font(TextStyle.secondary).foregroundStyle(theme.textSecondary) }
                        }
                    }
                    if !view.cashFlow.isEmpty {
                        lines("Recorded cash flow by currency", view.cashFlow, theme)
                        Text("Latest recorded month for each currency. A zero means no entries of that type, not a verified balance.").font(TextStyle.caption)
                        if view.moreCashFlow { Text("Showing cash flow for the first 20 currencies.").font(TextStyle.caption) }
                    }
                    if view.historicalDocumentsConflict {
                        StateNotice(text: "The archived finance documents contain conflicting records. No extracted amounts are shown.", style: .warning)
                    } else if !view.historicalDocuments.isEmpty {
                        DisclosureGroup("Archived Finance documents") {
                            Text("From the old Finance app. Atlas hasn’t checked these against the original documents. They aren’t counted as payments, bills, or spending.").font(.caption)
                            ForEach(Array(view.historicalDocuments.enumerated()), id: \.offset) { _, row in
                                LabeledContent(row.label, value: row.amount)
                            }
                            if view.moreHistoricalDocuments {
                                let shown = view.historicalDocuments.count
                                let count = view.historicalDocumentsCount.map { " of \($0)" } ?? ""
                                Text("Showing \(shown)\(count) documents. Dated records are shown newest first. Other records aren’t removed.").font(.caption)
                                if let grant = model.financeGrantID {
                                    FinanceArchivePanel(kind: .documents) { kind, cursor in
                                        try await model.readFinanceArchive(kind, cursor: cursor, grant: grant)
                                    }.id(grant)
                                }
                            }
                        }
                    }
                    if view.historicalHoldingsConflict {
                        StateNotice(text: "Historical holdings contain conflicting versions. No valuation is shown for that snapshot.", style: .warning)
                    } else if !view.historicalHoldings.isEmpty {
                        DisclosureGroup("Historical holdings (not live)") {
                            Text("From a legacy Finance import. Values are as recorded on each date, not current prices or part of cash flow. Currencies are not combined.").font(.caption)
                            ForEach(Array(view.historicalHoldings.enumerated()), id: \.offset) { _, row in
                                LabeledContent(row.label, value: row.amount)
                            }
                            if view.moreHistoricalHoldings {
                                let shown = view.historicalHoldings.count
                                let count = view.historicalHoldingsCount.map { " of \($0)" } ?? ""
                                Text("Showing \(shown)\(count) recorded holdings from newest first. Other records aren’t removed.").font(.caption)
                                if let grant = model.financeGrantID {
                                    FinanceArchivePanel(kind: .holdings) { kind, cursor in
                                        try await model.readFinanceArchive(kind, cursor: cursor, grant: grant)
                                    }.id(grant)
                                }
                            }
                        }
                    }
                    if !view.plannedBills.isEmpty {
                        if let grant = model.financeGrantID {
                            PlannedBillsPanel(rows: view.plannedBills, remove: { id in
                                try await model.removePlannedBill(id, expectedGrant: grant)
                            }, recordPayment: { id, review, confirm in
                                try await model.changeBillPayment(id, review: review, confirm: confirm, expectedGrant: grant)
                            }).id(grant)
                        } else {
                            PlannedBillsPanel(rows: view.plannedBills, remove: nil)
                        }
                        Text("Due dates you entered. These amounts are not counted as spending or paid automatically.").font(TextStyle.caption)
                        if view.morePlannedBills { Text("Showing the first 20 bills by due date.").font(TextStyle.caption) }
                    }
                    if !view.recurringCharges.isEmpty {
                        Text("Recurring charges in your records").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                        ForEach(Array(view.recurringCharges.enumerated()), id: \.offset) { _, charge in
                            DisclosureGroup {
                                if charge.references.count < charge.months {
                                    Text("Showing \(charge.references.count) of \(charge.months) local record references.").font(.caption)
                                }
                                Text(charge.references.joined(separator: ", ")).font(.caption).textSelection(.enabled)
                            } label: { LabeledContent(charge.label, value: charge.amount) }
                        }
                        Text("Past payments only. Atlas has not verified an active subscription or a future due date.").font(TextStyle.caption)
                        if view.moreRecurringCharges { Text("Showing the 20 most recent patterns.").font(TextStyle.caption) }
                    }
                    if !view.categories.isEmpty { lines("By category", view.categories, theme) }
                    if view.months.count > 1 { lines("Month by month", view.months, theme) }
                    if !view.otherCurrencies.isEmpty {
                        lines("Other currencies, kept separate", view.otherCurrencies, theme)
                        if view.moreCurrencies { Text("Showing the first 20 other currencies.").font(TextStyle.caption) }
                    }
                    if !view.budgets.isEmpty { lines("Budgets for " + view.monthTitle, view.budgets, theme) }
                    if !view.statements.isEmpty { FinanceStatementEvidencePanel(rows: view.statements) }
                    if !view.omittedCounts.isEmpty {
                        let labels = ["statements": "older statements", "budgets": "other budget rows", "unusual": "older unusual expenses", "months": "older months"]
                        let omitted = view.omittedCounts.keys.sorted().compactMap { key in
                            labels[key].map { "\(view.omittedCounts[key, default: 0]) " + $0 }
                        }
                        Text("Not shown in this summary: " + omitted.joined(separator: ", ") + ". Atlas hasn’t removed those records.")
                            .font(.caption)
                    }
                    Text(view.basis).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                case .empty: StateNotice(text: "No recorded spending yet. Add a transaction or import your Finance data.")
                case .denied(let text): StateNotice(text: text, style: .warning, actionTitle: "Turn on Finance") { Task { await model.enable(sourceType: "finance") } }
                case .loading, .idle: StateNotice(text: "Loading.", style: .loading)
                case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
                case .failed(let text): StateNotice(text: text, style: .problem)
                }
            }
            .padding(Space.xl).readingColumn()
        }
        .task { await model.loadFinance() }
    }

    @ViewBuilder private func lines(_ title: String, _ rows: [FinanceView.Line], _ theme: Theme) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack { Text(row.label); Spacer(); Text(row.amount).monospacedDigit() }
                    .font(TextStyle.body).foregroundStyle(theme.textPrimary).accessibilityElement(children: .combine)
                Divider()
            }
        }
    }
}

// MARK: Web

struct WebView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL
    @State private var showsBrowserHandoff = false
    @State private var pendingBrowserAddress: URL?
    @State private var newHost = ""
    @State private var address = ""

    private var hosts: [String] { if case .loaded(let list) = model.webHosts { return list } else { return [] } }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Web", subtitle: "Read public pages as text without signing in or running page scripts. Atlas only contacts sites you allow, and only reads a page when you ask.")
                if let message = model.webMessage { StateNotice(text: message, style: .warning) }
                Text("Allowed sites").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                switch model.webHosts {
                case .empty: Text("No sites are allowed yet.").foregroundStyle(theme.textSecondary)
                case .loaded: EmptyView()
                case .loading, .idle: ProgressView("Checking allowed sites…")
                default:
                    StateNotice(text: "Atlas couldn’t confirm your allowed sites.", style: .warning, actionTitle: "Check again") {
                        Task { await model.loadWeb() }
                    }
                }
                ForEach(hosts, id: \.self) { host in
                    AdaptiveControlRow {
                        Label(host, systemImage: "globe")
                        Button("Remove", role: .destructive) { Task { await model.removeWebHost(host) } }
                            .accessibilityLabel("Remove " + host)
                            .disabled(scenePhase != .active || model.webPermissionsBusy)
                    }
                }
                AdaptiveControlRow {
                    TextField("Add a site, such as example.org", text: $newHost).textFieldStyle(.roundedBorder)
                    Button("Allow") {
                        let entered = newHost
                        Task { if await model.addWebHost(entered), newHost == entered { newHost = "" } }
                    }.disabled(scenePhase != .active || model.webPermissionsBusy || WebOutcome.hostProblem(newHost) != nil)
                }
                if !newHost.isEmpty, let problem = WebOutcome.hostProblem(newHost) { Text(problem).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
                Divider()
                Text("Read a page").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                AdaptiveControlRow {
                    TextField("Page address, starting with https", text: $address).textFieldStyle(.roundedBorder)
                    Button("Read") { Task { await model.readWebPage(address) } }
                        .disabled(scenePhase != .active || model.webReading || model.webPermissionsBusy || WebOutcome.problem(address: address, hosts: hosts) != nil)
                }
                if !address.isEmpty, let problem = WebOutcome.problem(address: address, hosts: hosts) { Text(problem).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
                if model.webReading { ProgressView("Reading the page…") }
                if scenePhase == .active, let page = model.webPage {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        Text(page.note).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                        if !page.retrieved.isEmpty { Text("Read on " + page.retrieved).font(TextStyle.caption) }
                        ForEach(page.warnings, id: \.self) { StateNotice(text: $0, style: .warning) }
                        if let outline = page.formOutline {
                            DisclosureGroup("Form outline (read-only)") {
                                Text("Atlas read the static page only. Nothing was filled in, uploaded or submitted.")
                                    .font(TextStyle.caption)
                                ForEach(outline.forms.indices, id: \.self) { index in
                                    let form = outline.forms[index]
                                    let fields = form.fields.map(\.display).joined(separator: ", ")
                                    Text("Form \(index + 1): " + (fields.isEmpty ? "No supported controls found" : fields))
                                    if form.partial { Text("Some controls weren’t shown.").font(TextStyle.caption) }
                                }
                                if outline.partial { Text("Some forms couldn’t be inspected.").font(TextStyle.caption) }
                            }
                        }
                        if let target = WebOutcome.manualBrowserAddress(address, hosts: hosts, verifiedPage: page) {
                            Button("Open in your browser…") {
                                pendingBrowserAddress = target
                                showsBrowserHandoff = true
                            }.disabled(model.webPermissionsBusy)
                        }
                        Text(verbatim: page.text).font(TextStyle.body).textSelection(.enabled).foregroundStyle(theme.textPrimary)
                    }
                }
                WebPageComparePanel(hosts: hosts, permissionsBusy: model.webPermissionsBusy, read: model.readWebComparisonPage)
                WikipediaSearchPanel(hosts: hosts, permissionsBusy: model.webPermissionsBusy, read: model.searchWikipedia, cancel: model.stopWikipedia)
            }
            .padding(Space.xl).readingColumn()
        }
        .confirmationDialog("Open this page in your browser?", isPresented: $showsBrowserHandoff,
                            titleVisibility: .visible, presenting: pendingBrowserAddress) { target in
            Button("Open browser") { confirmBrowserHandoff(target) }
            Button("Cancel", role: .cancel) { pendingBrowserAddress = nil }
        } message: { target in
            Text(target.absoluteString + "\nYour browser will use its own session. Atlas won’t fill or submit anything.")
        }
        .task { await model.loadWeb() }
        .onChange(of: address) { _, _ in clearWebWork() }
        .onChange(of: hosts) { _, _ in clearBrowserHandoff() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clearWebWork() } }
        .onDisappear { clearWebWork() }
    }

    private func confirmBrowserHandoff(_ target: URL) {
        defer { clearBrowserHandoff() }
        guard scenePhase == .active, !model.webPermissionsBusy, let page = model.webPage,
              target == WebOutcome.manualBrowserAddress(address, hosts: hosts, verifiedPage: page),
              target == pendingBrowserAddress else { return }
        openURL(target)
    }

    private func clearBrowserHandoff() {
        showsBrowserHandoff = false
        pendingBrowserAddress = nil
    }

    private func clearWebWork() {
        clearBrowserHandoff()
        model.clearWebRead()
    }

}

// MARK: Connections

struct ConnectionsView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @State private var connecting: ConnectorView?
    @State private var protecting: ConnectorView?
    @State private var recoveringConnection = false
    @State private var disconnecting: ConnectorView?
    @State private var proposing: ConnectorActionDraft?
    @State private var showingEnergy = false
    @State private var showingDevices = false

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Connections", subtitle: "Services you choose to connect. Atlas asks you first for anything that sends, spends or unlocks.")
                DirectMailPanel(model: model)
                Button("Reconnect from a protected file…") { recoveringConnection = true }
                if let message = model.connectionMessage { StateNotice(text: message, style: .warning) }
                switch model.connections {
                case .loaded(let items), .partial(let items, _):
                    ForEach(items) { card($0, theme) }
                case .empty: StateNotice(text: "No services are available to connect yet.")
                case .loading, .idle: StateNotice(text: "Loading.", style: .loading)
                case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
                case .denied(let text), .failed(let text): StateNotice(text: text, style: .problem)
                }
            }
            .padding(Space.xl).readingColumn()
        }
        .task { await model.loadConnections() }
        .confirmationDialog("Disconnect from Atlas?", isPresented: Binding(
            get: { disconnecting != nil }, set: { if !$0 { disconnecting = nil } }
        ), presenting: disconnecting) { item in
            Button("Disconnect " + item.title, role: .destructive) { Task { await model.disconnect(item.id) } }
        } message: { item in
            Text("Atlas removes its saved connection to " + item.title + ". To revoke the token itself, use the service’s settings.")
        }
        .sheet(item: $protecting) { item in
            ProtectedConnectionSheet(model: model, connector: item).atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $recoveringConnection) {
            ProtectedConnectionSheet(model: model, connector: nil).atlasForegroundPrivacy(always: true)
        }
        .sheet(item: $connecting) { item in ConnectSheet(model: model, connector: item, close: { connecting = nil }).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $showingEnergy) { HomeEnergyView(epoch: model.homeEnergyEpoch, read: model.readHomeEnergy).atlasForegroundPrivacy(always: true) }
        .sheet(isPresented: $showingDevices) {
            HomeDevicesSheet(epoch: model.homeEnergyEpoch, read: model.readHomeDevices, set: model.setHomeHeating(_:target:), undo: model.undoHomeHeating(_:),
                             readSchedule: model.readHeatingSchedule, armSchedule: model.armHeatingSchedule(_:device:), stopSchedule: model.stopHeatingSchedule(_:))
                .atlasForegroundPrivacy(always: true)
        }
        .sheet(item: proposingBinding) { _ in
            if let draft = proposing { ProposeActionSheet(model: model, draft: draft, close: { proposing = nil }).atlasForegroundPrivacy(always: true) }
        }
    }

    private var proposingBinding: Binding<ProposalIdentity?> {
        Binding(get: { proposing.map { ProposalIdentity(id: $0.action) } }, set: { if $0 == nil { proposing = nil } })
    }

    @ViewBuilder private func card(_ item: ConnectorView, _ theme: Theme) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                Text(item.title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                Spacer()
                Text(item.stateLine).font(TextStyle.caption).foregroundStyle(item.isConnected ? theme.textSecondary : theme.textMuted)
            }
            Text(item.summary).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
            DisclosureGroup("What it can do") {
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text((item.isConnected ? "Declared read access: " : "Read access when connected: ") + item.reads + ".").font(TextStyle.secondary)
                    ForEach(item.changes, id: \.title) { change in Text("\(change.title). \(change.approvalNote)").font(TextStyle.secondary) }
                    Text(item.offline).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    Text(item.retention).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    Text(item.failure).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                }.padding(.top, Space.xs)
            }
            HStack {
                if item.isConnected {
                    if item.id == "home" {
                        Button("Check energy…") { showingEnergy = true }
                        Button("View thermostats…") { showingDevices = true }
                    }
                    ForEach(ConnectorActionDraft.offered(for: item), id: \.name) { change in
                        Button("\(change.title)…") { proposing = ConnectorActionDraft(connectorID: item.id, change: change) }
                            .accessibilityHint("Atlas shows you exactly what it will do and asks before anything happens.")
                    }
                    Button("Check") { Task { await model.checkConnection(item.id) } }
                    Button("Protect connection…") { protecting = item }
                    Button("Disconnect…", role: .destructive) { disconnecting = item }
                } else {
                    Button("Connect…") { connecting = item }.buttonStyle(.borderedProminent).tint(theme.accent)
                }
            }
            .disabled(model.connectorChanges.contains(item.id))
            Divider()
        }
        .accessibilityElement(children: .contain)
    }
}

struct ProposalIdentity: Identifiable { let id: String }

/// UC-L12: the details of one connector action that asks first. Proposing it opens the approval sheet with the exact payload; editing a detail
/// afterwards invalidates that approval, so nothing that was not previewed can run.
struct ProposeActionSheet: View {
    @ObservedObject var model: AppModel
    @State var draft: ConnectorActionDraft
    let close: () -> Void
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    init(model: AppModel, draft: ConnectorActionDraft, close: @escaping () -> Void) {
        self.model = model
        self._draft = State(initialValue: draft)
        self.close = close
    }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.lg) {
            Text(draft.change.title).font(TextStyle.title).accessibilityAddTraits(.isHeader)
            Text("Type what the service needs. Atlas shows you exactly this and asks before anything happens.").font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
            ForEach(draft.details.indices, id: \.self) { i in
                HStack {
                    TextField("Detail, for example door", text: $draft.details[i].name).textFieldStyle(.roundedBorder)
                    TextField("Value", text: $draft.details[i].value).textFieldStyle(.roundedBorder)
                }
            }
            Button("Add a detail") { draft.details.append(.init()) }.buttonStyle(.borderless)
            if let problem = draft.problem() { Text(problem).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
            if let message = model.connectionMessage { StateNotice(text: message, style: .warning) }
            HStack {
                Button("Cancel", action: close).keyboardShortcut(.cancelAction)
                Spacer()
                Button("Show what Atlas will do") { Task { if await model.proposeConnector(draft) { close() } } }.disabled(draft.problem() != nil).keyboardShortcut(.defaultAction)
            }
        }
        .padding(Space.xl).frame(minWidth: 460)
        .onChange(of: draft) { _, changed in model.connectorDetailsChanged(changed) }
    }
}

struct ConnectSheet: View {
    @ObservedObject var model: AppModel
    let connector: ConnectorView
    let close: () -> Void
    @State private var draft = ConnectDraft()
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.lg) {
            Text("Connect \(connector.title)").font(TextStyle.title).accessibilityAddTraits(.isHeader)
            TextField(connector.id == "github_work" ? "GitHub repository address" : "Address of the service", text: $draft.address)
                .textFieldStyle(.roundedBorder)
            SecureField("Access token", text: $draft.token).textFieldStyle(.roundedBorder)
            if connector.id == "github_work" {
                Text("Choose one repository. Use a fine-grained GitHub token for that repository with Issues read access. Atlas does not need write or code access.")
                    .font(TextStyle.caption)
            }
            Text("The token is kept in your Mac's Keychain and is never shown again.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
            if let problem = draft.problem(for: connector.id) { Text(problem).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
            HStack {
                Button("Cancel", action: close).keyboardShortcut(.cancelAction)
                Spacer()
                Button("Connect") { Task { if await model.connect(connector.id, draft: draft) { close() } } }.disabled(draft.problem(for: connector.id) != nil).keyboardShortcut(.defaultAction)
            }
        }
        .padding(Space.xl).frame(minWidth: 420)
    }
}

// MARK: Health

struct HealthAreaView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Health", subtitle: "Your readings, summarised on this Mac. Atlas does not give medical advice.")
                IngredientCheckPanel(read: model.checkIngredientLabel(_:exclusions:))
                if model.scope.contains("health") {
                    Picker("Reading period", selection: Binding(get: { model.healthPeriod }, set: model.selectHealthPeriod(_:))) {
                        ForEach(HealthPeriod.allCases, id: \.self) { Text($0.title).tag($0) }
                    }.pickerStyle(.segmented)
                    if model.healthPeriod != .all {
                        Text("Readings with a timestamp use UTC dates. Readings with only a date stay on that date.").font(.caption)
                    }
                    HealthReadingPanel(save: model.saveHealthReading(_:))
                    HealthCSVPanel(importReadings: model.importHealthCSV(from:))
                    AppleHealthImportPanel(importExport: model.importAppleHealthExport(from:first:last:)).id(model.healthGrantID)
                    WellnessPlanPanel(read: model.readWellnessPlan, save: model.saveWellnessPlan(_:))
                        .id(model.healthGrantID)
                    MedicationNotesPanel(read: model.readMedicationNotes(before:), save: model.saveMedicationNote(_:), remove: model.removeMedicationNote(_:))
                        .id(model.healthGrantID)
                }
                switch model.health {
                case .loaded(let view), .partial(let view, _):
                    ForEach(Array(view.measures.enumerated()), id: \.offset) { _, measure in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(measure.title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                            Text(measure.latestLine).font(TextStyle.body).foregroundStyle(theme.textPrimary)
                            if let trend = measure.trendLine { Text(trend).font(TextStyle.secondary).foregroundStyle(theme.textSecondary) }
                            Text(measure.rangeLine).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                            Text(measure.averageLine).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                            Text(measure.basisLine).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                            Divider()
                        }
                        .accessibilityElement(children: .combine)
                    }
                    Text(view.basis).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    if case .partial(_, let warning) = model.health { StateNotice(text: warning, style: .warning) }
                case .empty: StateNotice(text: model.healthPeriod == .all ? "No readings yet. Import your Health data to see a summary here." : "No recorded readings in this period.")
                case .denied(let text): StateNotice(text: text, style: .warning, actionTitle: "Turn on Health") { Task { await model.enable(sourceType: "health") } }
                case .loading, .idle: StateNotice(text: "Loading.", style: .loading)
                case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
                case .failed(let text): StateNotice(text: text, style: .problem)
                }
            }
            .padding(Space.xl).readingColumn()
        }
        .task { await model.loadHealth() }
    }
}

// MARK: Activity

struct ActivityView: View {
    @ObservedObject var model: AppModel
    @State private var showsBriefing = false
    @State private var showsChanges = false

    var body: some View {
        let items = ActivityFeed.merged(model.activity)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Activity", subtitle: "Questions you asked, and what needs your decision.")
                HStack {
                    Button("Open latest briefing") { showsBriefing = true }
                    Button("What changed?") { showsChanges = true }
                }
                if model.runningPhase != nil || !model.backgroundQuestions.isEmpty {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        Text("In progress").font(TextStyle.headline)
                        if let phase = model.runningPhase {
                            HStack {
                                VStack(alignment: .leading) {
                                    if let question = model.runningQuestion { Text(question) }
                                    Label(phase.label, systemImage: phase.symbol)
                                }
                                Spacer()
                                Button("Stop") { Task { await model.cancel() } }
                            }
                            if let stopNotice = model.stopNotice { StateNotice(text: stopNotice) }
                        }
                        ForEach(model.backgroundQuestions) { entry in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(entry.question)
                                    Text(entry.stateLine).font(TextStyle.caption)
                                }
                                Spacer()
                                Button("Follow existing question") {
                                    model.select(.ask)
                                    Task { await model.openHistory(entry) }
                                }.disabled(model.busy)
                            }
                        }
                    }
                }
                if let note = model.backgroundQuestionNotice { StateNotice(text: note) }
                if items.isEmpty && model.keptNotifications.isEmpty && model.backgroundQuestions.isEmpty && model.runningPhase == nil && model.backgroundQuestionNotice == nil {
                    StateNotice(text: "Nothing has happened yet. When you ask Atlas a question, or something needs your decision, it appears here.")
                }
                ForEach(model.keptNotifications) { kept in
                    HStack {
                        ActivityRow(item: kept.activityItem)
                        Spacer()
                        if kept.kind == "briefing_ready" {
                            Button("Open briefing") {
                                showsBriefing = true
                                Task { await model.readNotification(kept.id) }
                            }
                        } else if let destination = kept.reviewDestination, Sidebar.destinations(model.availability).contains(destination) {
                            Button("Open \(destination.title)") {
                                model.select(destination)
                                Task { await model.readNotification(kept.id) }
                            }
                        }
                        if kept.unread { Button("Mark as read") { Task { await model.readNotification(kept.id) } } }
                        Button("Dismiss") { Task { await model.dismissNotification(kept.id) } }
                    }
                    Divider()
                }
                PendingApprovalsPanel(model: model)
                ApprovalHistoryPanel(read: model.searchApprovalHistory(_:))
                UndoJournalPanel(read: { try await model.readUndoJournal($0) }, undo: model.undoJournalEntry(_:))
                ForEach(items) { ActivityRow(item: $0); Divider() }
            }
            .padding(Space.xl).readingColumn()
        }
        .task { await model.loadKeptNotifications() }
        .task { await model.monitorBackgroundQuestions() }
        .sheet(isPresented: $showsBriefing, onDismiss: model.clearLatestBriefing) {
            BriefingSheet(model: model)
                .atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $showsChanges, onDismiss: model.clearChangesPage) {
            ChangesSheet(model: model)
                .atlasForegroundPrivacy(always: true)
        }
    }
}

/// The same owner-selected, offline model path is available on first use and in Settings.
struct LocalModelSetup: View {
    @State private var switchingModel = false
    @ObservedObject var model: AppModel
    var showsOutcome = true

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            switch model.localModelSetupState {
            case .checking:
                Text("Checking which local models are installed.").font(.caption)
            case .unknown:
                StateNotice(text: "Atlas couldn’t check whether a local model is installed.")
                Button("Check model setup again") { Task { await model.loadCapabilities() } }
            case .installed:
                Text("A local model is installed for everyday questions.")
                if model.offersModelPackImport {
                    Button("Check and replace signed model…") { chooseFolder(replacing: true) }
                        .disabled(model.busy || model.importingModelPack || model.offersModelGenerationSwitch)
                    if model.offersModelGenerationSwitch {
                        Button("Review switch to the other verified model…") { switchingModel = true }
                            .disabled(model.busy || model.importingModelPack)
                    }
                }
            case .otherModelOnly:
                StateNotice(text: "None of the active models is approved for everyday questions.")
                if model.offersModelPackImport && !model.offersModelGenerationSwitch {
                    Button("Check and replace signed model…") { chooseFolder(replacing: true) }
                        .disabled(model.busy || model.importingModelPack)
                } else if model.offersModelGenerationSwitch {
                    Button("Review switch to the other verified model…") { switchingModel = true }
                        .disabled(model.busy || model.importingModelPack)
                }
            case .noneInstalled:
                if model.offersModelPackImport {
                    if let pack = Launcher.offlineModelPack {
                        Text("Atlas includes a signed model. Set it up without a download, or choose another signed pack if this copy can’t be verified.")
                        Button("Set up included model") { Task { await model.importModelPack(from: pack) } }
                            .disabled(model.busy || model.importingModelPack)
                    } else {
                        Text("Import a signed Atlas model pack to answer questions on this Mac.")
                    }
                    Button("Choose signed model pack…") { chooseFolder() }
                        .disabled(model.busy || model.importingModelPack)
                } else {
                    StateNotice(text: "This build can’t install a trusted local model pack. You can still search sources you enable, but model answers aren’t ready.")
                }
            }
            if showsOutcome, let message = model.modelPackMessage { Text(message).font(.caption) }
        }
        .confirmationDialog("Switch to the other verified local model?", isPresented: $switchingModel) {
            Button("Verify and switch models") { Task { await model.selectAlternateLocalModel() } }
        } message: {
            Text("Atlas checks the alternate model and switches only if it passes. Your current model and records are retained.")
        }
    }

    private func chooseFolder(replacing: Bool = false) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = replacing ? "Verify and replace" : "Import"
        panel.message = replacing
            ? "Choose a signed model pack. Atlas checks it offline and keeps the current generation available if the switch succeeds."
            : "Choose the folder containing the signed Atlas model pack. Atlas copies the verified files onto this Mac."
        guard panel.runModal() == .OK, let source = panel.url else { return }
        Task { await model.importModelPack(from: source, replacing: replacing) }
    }
}

// MARK: Get Started

struct GetStartedView: View {
    @ObservedObject var model: AppModel
    @State private var choice = GetStartedChoice()  // everything off: only a deliberate choice creates a grant
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.md) {
            ScrollView {
                VStack(alignment: .leading, spacing: Space.lg) {
                    Text("Welcome to Atlas").font(.largeTitle.weight(.bold)).accessibilityAddTraits(.isHeader)
                    Text("Atlas runs its local AI on this Mac. Ask a question right away without scanning your files or inbox.")
                        .font(TextStyle.intro).foregroundStyle(.primary).fixedSize(horizontal: false, vertical: true)
                    Text("Public web search is separate from local answers and only runs when you request it. This setup does not search the web.")
                        .font(TextStyle.intro).foregroundStyle(.primary).fixedSize(horizontal: false, vertical: true)
                    Text("Find or choose a file from Ask Atlas → Tools. Other sources start off and can be turned on in Settings. Some sources also require permission from macOS.")
                        .font(TextStyle.intro).foregroundStyle(.primary).fixedSize(horizontal: false, vertical: true)
                    ForEach(GetStartedChoice.orderedTypes.filter { model.onboardingSources.contains($0) }, id: \.self) { source in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            if model.onboardingEnabled.contains(source) {
                                Label(SourceNames.title(source), systemImage: "checkmark.circle")
                                Text("Already enabled in Atlas. Manage access in Settings.").font(.caption)
                            } else {
                                Toggle(SourceNames.title(source), isOn: Binding(
                                    get: { choice.contains(source) }, set: { choice.set(source, on: $0) }
                                )).disabled(model.savingSetup)
                                Text(SourceNames.explanation(source)).font(.caption)
                            }
                        }
                    }
                    LocalModelSetup(model: model).disabled(model.savingSetup)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            .accessibilityLabel("Atlas setup and source choices")
            if let failure = model.failure { StateNotice(text: failure, style: .problem) }
            Button(choice.sources.isEmpty && model.onboardingEnabled.isEmpty ? "Continue without enabling anything" : "Continue") { Task { await model.complete(choice) } }
                .buttonStyle(.borderedProminent).tint(theme.accent).controlSize(.large)
                .disabled(model.savingSetup || model.importingModelPack)
            if model.savingSetup { ProgressView("Saving your choices…") }
        }
        .onChange(of: model.onboardingSources) { _, available in
            choice.retainOffered(available)
        }
        .padding(Space.xxl)
        .frame(maxWidth: Metrics.readingWidth)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Welcome to Atlas. Choose what Atlas may read.")  // the audit found this container without a description
        .accessibilityIdentifier("get-started-\(scheme == .dark ? "dark" : "light")")  // the effective appearance, which the UI audit asserts
    }
}

// MARK: Settings

struct SourceWithdrawalReviewPanel: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Finish stopping source access", subtitle: "Atlas is hiding your content on this Mac until it can check the change.")
            Text("This screen does not mean the Core or paired devices have stopped reading. Retry only the sources you already asked Atlas to stop reading.")
            Button("Check and retry stop-reading") { Task { await model.retryPendingSourceWithdrawals() } }
                .disabled(model.resettingSourceAccess)
            if model.resettingSourceAccess { ProgressView("Checking source access…") }
            if let message = model.sourceResetMessage { StateNotice(text: message) }
        }.padding(Space.xl).readingColumn()
    }
}

struct AppleAccountReviewPanel: View {
    @ObservedObject var model: AppModel
    @State private var confirmsAppleReview = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Review Apple account access", subtitle: "Atlas detected a possible account or sync change, or you reported one.")
            Text("Mail, Calendar, Contacts, Notes and Photos are hidden here. To stop the Mac and paired clients from reading the affected sources, turn off their access below. Check your account in macOS Settings before enabling them again.")
            Button("Review affected source access…") { confirmsAppleReview = true }
                .disabled(model.resettingSourceAccess)
                .confirmationDialog("Stop reading affected sources?", isPresented: $confirmsAppleReview, titleVisibility: .visible) {
                    Button("Stop affected sources", role: .destructive) { Task { await model.finishAppleAccountReview() } }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text("Atlas turns off access and removes its derived data for these sources. Original files and messages aren’t deleted. Nothing reconnects automatically.")
                }
            if model.resettingSourceAccess { ProgressView("Stopping source access…") }
            if let message = model.sourceResetMessage { StateNotice(text: message) }
        }.padding(Space.xl).readingColumn()
    }
}

struct SettingsView: View {
    @AppStorage(ForegroundPrivacyCover.preferenceKey) private var hideInactiveContent = true
    @State private var rebuildChoice: StorageView.Rebuild?
    @ObservedObject var model: AppModel
    @State private var confirmsSourceReset = false
    @State private var removingDevice: PairedDeviceAccess?
    @State private var showsUnreadableFiles = false
    @State private var relayBind = UserDefaults.standard.string(forKey: "atlas.relayBind") ?? ""
    @State private var relayNote: String?
    @State private var requireRelayTLS = UserDefaults.standard.bool(forKey: RelayBind.requiresTLSKey)
    @State private var phoneAddress = UserDefaults.standard.string(forKey: "atlas.phoneAddress") ?? ""
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    @State private var showsBackupInspection = false
    @State private var showsLegacyInventory = false
    @State private var confirmsUpdateRollback = false
    @State private var updateToRevealAndQuit: String?

    /// Updates: shown only when the Core manages its own install. The owner chooses a folder that holds a signed release; the Core checks it, installs it beside the current version and keeps that version to go back to.
    @ViewBuilder private func updatesSection(_ theme: Theme) -> some View {
        if case .loaded(let view) = model.updates {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Updates").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                Text(view.installedLine).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                HStack {
                    Button("Install an update…") { chooseUpdateFolder() }
                    if let version = view.selectedVersion {
                        Button("Show selected version in Finder") { Task { await model.revealSelectedUpdate(version) } }
                        Button("Quit and show selected app…") { updateToRevealAndQuit = version }
                            .disabled(!model.canQuitForSelectedUpdate)
                    }
                    if view.canRollBack { Button("Go back to the previous version…") { confirmsUpdateRollback = true } }
                }
                .disabled(model.changingUpdate)
                .confirmationDialog("Go back to the previous version?", isPresented: $confirmsUpdateRollback) {
                    Button("Go back") { Task { await model.rollBackUpdate() } }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text("Atlas checks whether the previous version can read your data before switching.")
                }
                .confirmationDialog("Quit this copy of Atlas?", isPresented: Binding(
                    get: { updateToRevealAndQuit != nil }, set: { if !$0 { updateToRevealAndQuit = nil } }
                ), presenting: updateToRevealAndQuit) { version in
                    Button("Verify, show and quit") { Task { await model.revealSelectedUpdate(version, quitAfterReveal: true) } }
                    Button("Cancel", role: .cancel) {}
                } message: { _ in
                    Text("Atlas rechecks the selected version, opens Finder, then stops the current copy. Open the selected app once Atlas has quit.")
                }
                if model.changingUpdate { ProgressView("Checking the update…") }
                Text("Updates are checked for a signature before anything is installed. Your data is never changed.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
            }
        } else if case .failed = model.updates {
            Button("Refresh installed version") { Task { await model.loadUpdates() } }
                .disabled(model.changingUpdate)
        }
        if let message = model.updateMessage {
            Text(message).font(TextStyle.caption).foregroundStyle(theme.textSecondary)
        }
    }

    /// Backups: shown only when the Core can make them. The owner chooses the folder, the daily time and how many to keep; the Core checks the folder and keeps only backups that verify.
    @ViewBuilder private func backupsSection(_ theme: Theme) -> some View {
        if case .loaded(let view) = model.backups {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Backups").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                Text(view.destinationLine).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                Text(view.scheduleLine).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                Text(view.keepLine).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                Text(view.lastLine).font(TextStyle.caption).foregroundStyle(theme.textSecondary)
                if !view.coverage.isEmpty {
                    DisclosureGroup("What backs up and what does not") {
                        ForEach(view.coverage) { row in LabeledContent(row.area, value: row.behavior) }
                        Text("This is the backup policy, not proof of what is in the last archive. Restoring never turns sources back on.")
                            .font(TextStyle.caption)
                    }
                }
                HStack {
                    Button("Choose a backup folder…") { chooseBackupFolder() }
                    Picker("Every day after", selection: Binding(get: { view.dailyHour ?? -1 }, set: { hour in
                        let settings: [String: Any] = hour < 0 ? ["daily_hour": NSNull()] : ["daily_hour": hour]  // -1: "only when I ask", the schedule is off
                        Task { await model.setBackup(settings) }
                    })) {
                        Text("Only when I ask").tag(-1)
                        ForEach(0..<24, id: \.self) { Text(BackupOutcome.clock($0)).tag($0) }
                    }.frame(maxWidth: 220)
                    Stepper("Keep \(view.keep)", value: Binding(get: { view.keep }, set: { keep in
                        Task { await model.setBackup(["keep": keep]) }
                    }), in: 1...30)
                }.disabled(model.changingBackup)
                if view.canIncludeMemory || view.includeMemory {
                    BackupMemorySetting(view: view, saving: model.changingBackup) { enabled, reviewed in
                        var settings: [String: Any] = ["include_memory": enabled]
                        if let reviewed { settings["reviewed_destination"] = reviewed }
                        await model.setBackup(settings)
                    }
                }
                HStack {
                    Button("Back up now") { Task { await model.backUpNow() } }.disabled(!view.destinationReady || model.changingBackup)
                    Button("Check the newest backup") { Task { await model.backUpNow(verifyOnly: true) } }.disabled(!view.destinationReady || model.changingBackup)
                }
                if Launcher.canInspectBackup {
                    Button("Check a different backup for recovery…") { showsBackupInspection = true }
                        .sheet(isPresented: $showsBackupInspection) { BackupInspectionPanel().atlasForegroundPrivacy(always: true) }
                }
                if model.changingBackup { ProgressView("Updating backup status…") }
                if let message = model.backupMessage { Text(message).font(TextStyle.caption).foregroundStyle(theme.textSecondary) }
            }
        }
    }

    private func chooseBackupFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = "Use for backups"
        panel.message = "Choose a folder for Atlas's backups, for example on another disk."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        Task { await model.setBackup(["destination": url.path]) }
    }

    private func saveRelay() {
        let defaults = UserDefaults.standard
        if relayBind.trimmingCharacters(in: .whitespaces).isEmpty {
            defaults.removeObject(forKey: "atlas.relayBind")
            defaults.set(requireRelayTLS, forKey: RelayBind.requiresTLSKey)
            relayNote = "The phone channel will be off after Atlas restarts."
        } else if let bind = RelayBind.parse(relayBind) {
            defaults.set(bind, forKey: "atlas.relayBind")
            defaults.set(requireRelayTLS, forKey: RelayBind.requiresTLSKey)
            relayNote = requireRelayTLS
                ? "Saved. After restarting, Atlas will open only HTTPS and only if both files are valid."
                : "Saved. Restart Atlas, then use an independently encrypted private network."
        } else { relayNote = RelayBind.explanation; return }
        model.hidePairingInvite()
    }

    private func revealRelayTLSFolder() {
        let folder = Launcher.relayTLSDirectory
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let values = try folder.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            guard values.isDirectory == true, values.isSymbolicLink != true else { throw AtlasError.local("address") }
            NSWorkspace.shared.activateFileViewerSelecting([folder])
        } catch { relayNote = "Atlas couldn’t open its HTTPS setup folder." }
    }

    private func chooseUpdateFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Install"
        panel.message = "Choose the folder that holds the signed update."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        Task { await model.installUpdate(from: url) }
    }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        ScrollView {
            VStack(alignment: .leading, spacing: Space.xl) {
                PageHeader(title: "Settings", subtitle: "What Atlas may read, and how it runs on this Mac.")
                LoginItemSection()
                section("Local model") { LocalModelSetup(model: model) }
                section("Sources and access") {
                    if model.grants.isEmpty { Text("Nothing is enabled. Atlas reads nothing.").foregroundStyle(theme.textSecondary) }
                    ForEach(Array(model.grants.enumerated()), id: \.offset) { _, grant in
                        HStack {
                            VStack(alignment: .leading, spacing: Space.xs) {
                                let type = grant["source_type"] as? String ?? ""
                                let permission = model.permission(for: type)
                                Label(SourceNames.title(type), systemImage: permission == .granted ? "checkmark.circle" : "exclamationmark.circle")
                                if let id = grant["grant_id"] as? String, model.withheldGrantIDs.contains(id) {
                                    Text("Hidden on this Mac while stop-reading is unconfirmed.").font(.caption)
                                } else {
                                    Text(permission.statusText).font(.caption)
                                }
                                if let granted = SourceAccessHistory.date(grant["issued_at"]) {
                                    Text("Allowed since " + granted.formatted(date: .abbreviated, time: .omitted)).font(TextStyle.caption)
                                }
                                if let expires = SourceAccessHistory.date(grant["expires_at"]) {
                                    Text("Expires " + expires.formatted(date: .abbreviated, time: .shortened)).font(TextStyle.caption)
                                }
                            }
                            Spacer()
                            Button("Stop reading this", role: .destructive) { Task { await model.withdraw(grant["grant_id"] as? String ?? "") } }.disabled(model.resettingSourceAccess)
                        }
                    }
                    if !model.grants.isEmpty {
                        Button("Stop reading all sources…", role: .destructive) { confirmsSourceReset = true }
                            .disabled(model.resettingSourceAccess)
                            .confirmationDialog("Stop reading all sources?", isPresented: $confirmsSourceReset, titleVisibility: .visible) {
                                Button("Stop reading all sources", role: .destructive) { Task { await model.resetSourceAccess() } }
                                Button("Cancel", role: .cancel) {}
                            } message: {
                                Text("Atlas turns off source access and removes its derived data. Original files and messages aren’t deleted. You can turn sources back on individually.")
                            }
                    }
                    Button("I changed my Apple account or sync settings") { model.requestAppleAccountReview() }
                    if model.resettingSourceAccess { ProgressView("Stopping source access…") }
                    if let message = model.sourceResetMessage { StateNotice(text: message) }
                    ForEach(model.offeredSources, id: \.self) { type in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            HStack {
                                Label(SourceNames.title(type), systemImage: "plus.circle")
                                Spacer()
                                Button("Turn on") { Task { await model.enable(sourceType: type) } }.disabled(model.resettingSourceAccess || model.isHeldForAccountReview(type))
                            }
                            Text(SourceNames.explanation(type)).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                        }
                    }
                    PublicResearchSettingsPanel(read: model.readPublicResearchSettings, save: model.savePublicResearchSettings)
                updatesSection(theme)
                    backupsSection(theme)
                    if Launcher.canInspectBackup {
                        Button("Check an old Atlas export…") { showsLegacyInventory = true }
                            .sheet(isPresented: $showsLegacyInventory) {
                                LegacyInventoryPanel(importProject: { item in
                                    await model.add(item.draft, recordID: item.recordID)
                                }, importProjectBatch: model.copyLegacyProjectBatch, importCommitment: { item in
                                    await model.add(item.draft, recordID: item.recordID)
                                }, importLibraryProject: model.copyLegacyLibraryProject, importEvent: model.copyLegacyCalendarEvent).atlasForegroundPrivacy(always: true)
                            }
                    }
                    if model.canManageSelectedMailAttachments {
                        SelectedMailAttachmentSettings(model: model).atlasForegroundPrivacy(always: true)
                    }
                    if Launcher.canUseAutomaticDocumentOCR {
                        AutomaticDocumentOCRSetting()
                    }
                    Text(model.indexLine).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    SourceIndexProgressPanel(model: model, visibleSources: model.scope)
                    if let grantID = model.documentScanGrantID {
                        DocumentScanBudgetPanel(model: model, grantID: grantID).id(grantID)
                    }
                    Button("Files Atlas could not read…") { showsUnreadableFiles = true }
                    Text("Stopping takes effect at once and removes what Atlas learned from that source.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    SourceAccessHistoryPanel(grants: model.grants.compactMap { $0["grant_id"] as? String }.sorted(), read: model.readSourceAccessHistory)

                }
                if let pressure = model.appliedResourcePressure { StateNotice(text: pressure, style: .warning) }
                if let storage = model.storage {
                    section("Storage on this Mac") {
                        Label(storage.headline, systemImage: storage.needsAttention ? "exclamationmark.triangle" : "internaldrive")
                            .foregroundStyle(theme.textSecondary)
                        ForEach(Array(storage.rows.enumerated()), id: \.offset) { _, row in
                            HStack {
                                Text(row.label)
                                Spacer()
                                Text(row.size).foregroundStyle(theme.textSecondary)
                            }
                            .accessibilityElement(children: .combine)
                        }
                        ForEach(storage.doing, id: \.self) { line in Text(line).font(TextStyle.secondary).foregroundStyle(theme.textSecondary) }
                        Text(storage.never).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                        ForEach(storage.rebuilds) { item in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(SourceNames.title(item.id) + " search data · " + item.size)
                                    Text(item.line).font(TextStyle.caption)
                                }
                                Spacer()
                                Button("Rebuild…") { rebuildChoice = item }.disabled(!item.canQueue || model.rebuildRequested)
                            }
                        }
                        if !storage.rebuilds.isEmpty { Button("Refresh status") { Task { await model.loadStorage() } } }
                        if let message = model.rebuildMessage { StateNotice(text: message, style: .warning) }

                    }
                }
                section("Atlas diagnostics") { DiagnosticsSection(read: model.readDiagnostics) }
                section("Privacy") {
                    Text("Atlas answers locally. An explicitly requested public search uses its own separate, optional setting.")
                        .foregroundStyle(theme.textSecondary)
                    Toggle("Hide the main window’s content when Atlas isn’t active", isOn: $hideInactiveContent)
                    Text("Approval and evidence details are always protected when Atlas isn’t active.").font(.caption)
                }
                if model.editsAvailable { ReversiblePolicyPanel(apply: model.reversibleWritePolicy(_:)) }
                section("What Atlas remembers") {
                    MemorySection(model: model)
                }
                section("Briefing schedule") {
                    BriefingScheduleSection(model: model)
                }
                section("Source watchers") {
                    SourceWatchersSection(model: model)
                }
                section("Local models and runtime") {
                    Toggle("Research mode (slower, for harder questions)", isOn: Binding(get: { model.research }, set: { value in Task { await model.setResearch(value) } }))
                    Text("Research mode switches off again when Atlas restarts.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                }
                section("Pair a phone") {
                    TextField("Address your phone will use", text: $phoneAddress).textFieldStyle(.roundedBorder)
                    Text("A private network name (for example from your VPN) or a relay you run. Atlas never opens a public port.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    TextField("Let my phone connect on (private address and port)", text: $relayBind).textFieldStyle(.roundedBorder)
                    Toggle("Require HTTPS for the private phone channel", isOn: $requireRelayTLS)
                    if requireRelayTLS {
                        Text("Use a certificate trusted by your phone and matching its HTTPS address. Add certificate.pem and key.pem to the setup folder. The key must be readable only by your Mac account. Atlas never falls back to HTTP when these files are missing or invalid.")
                            .font(TextStyle.caption).foregroundStyle(theme.textMuted)
                        Button("Show HTTPS setup folder") { revealRelayTLSFolder() }
                    }
                    HStack {
                        Button("Save") { saveRelay() }
                        Text(relayNote ?? (RelayBind.parse(relayBind) == nil && !relayBind.isEmpty ? RelayBind.explanation : "Takes effect the next time Atlas starts. Leave it empty to keep the phone channel off.")).font(TextStyle.caption).foregroundStyle(theme.textMuted)
                    }
                    Button("Show pairing code") { Task { await model.showPairingInvite(address: phoneAddress) } }
                    if let invite = model.pairingInvite {
                        Button("Hide pairing code") { model.hidePairingInvite() }
                        if let image = QRCode.image(for: invite) { Image(nsImage: image).interpolation(.none).resizable().frame(width: 180, height: 180).accessibilityLabel("Pairing code for your phone") }
                        Text(invite).font(.system(.caption, design: .monospaced)).textSelection(.enabled).foregroundStyle(theme.textSecondary)
                    }
                    if let note = model.pairingMessage { Text(note).font(TextStyle.caption).foregroundStyle(theme.textMuted) }
                }
                .onDisappear { model.hidePairingInvite() }
                .task(id: model.pairingExpiry) {
                    guard let expiry = model.pairingExpiry else { return }
                    while Date() < expiry {
                        do { try await Task.sleep(for: .seconds(min(300, max(0, expiry.timeIntervalSinceNow)))) }
                        catch { return }
                    }
                    guard !Task.isCancelled else { return }
                    model.retirePairingCode(at: expiry)
                }
                section("Linked services and access") {
                    Button("Refresh linked services") { Task { await model.loadConnections() } }
                    switch model.connections {
                    case .loaded(let items), .partial(let items, _):
                        let linked = items.filter(\.isConnected)
                        if linked.isEmpty { Text("No services are linked to Atlas.") }
                        ForEach(linked) { item in
                            VStack(alignment: .leading) {
                                Text(item.title).font(TextStyle.headline)
                                Text(item.stateLine).font(TextStyle.caption)
                                Text("Declared read access: " + item.reads + ".").font(TextStyle.caption)
                                ForEach(item.changes, id: \.title) { change in
                                    Text(change.title + ". " + change.approvalNote).font(TextStyle.caption)
                                }
                            }
                        }
                    case .empty: Text("No services are linked to Atlas.")
                    default: Text(model.connections.notice ?? "Linked services have not been checked.")
                    }
                    if model.connectionsServed {
                        Button("Manage connections") { model.select(.lifeArea("Connections")) }
                    }
                    Text("This reviews connections to Atlas, not other apps signed into your provider accounts.")
                        .font(TextStyle.caption).foregroundStyle(theme.textMuted)
                }
                section("Connected devices and security") {
                    Button("Refresh device access") { Task { await model.loadDevices() } }.disabled(model.removingDevice)
                    if let message = model.deviceAccessMessage { StateNotice(text: message) }
                    switch model.deviceAccess {
                    case .empty: Text("No other devices are paired.").foregroundStyle(theme.textSecondary)
                    case .loaded(let devices):
                        ForEach(devices) { device in
                            HStack {
                                VStack(alignment: .leading) {
                                    Label(device.label, systemImage: device.revoked ? "xmark.circle" : "iphone")
                                    Text("Paired " + device.pairedAt.formatted(date: .abbreviated, time: .shortened)).font(TextStyle.caption)
                                    if let date = device.revokedAt {
                                        Text("Access revoked " + date.formatted(date: .abbreviated, time: .shortened)).font(TextStyle.caption)
                                    } else if device.revoked {
                                        Text("Access revoked · time unavailable").font(TextStyle.caption)
                                    }
                                }
                                Spacer()
                                if !device.revoked {
                                    Button("Revoke access…", role: .destructive) { removingDevice = device }.disabled(model.removingDevice)
                                }
                            }
                        }
                    case .loading: ProgressView("Checking device access…")
                    default:
                        Text(model.deviceAccess.notice ?? "Device access has not been checked.").foregroundStyle(theme.textSecondary)
                    }
                }
                section("Trusted-person access") {
                    EmergencyPacketPanel().atlasForegroundPrivacy(always: true)
                }
                section("Notifications") {
                    Toggle("Tell me when something needs my attention", isOn: Binding(get: { model.notificationsOn || model.notificationPermissionPending }, set: { value in Task { await model.setNotifications(value) } }))
                    if model.notificationPermissionPending { Text("Waiting for macOS permission. Turn this off to cancel.").font(.caption) }
                    ForEach(model.notificationCategories) { category in
                        Toggle(category.label, isOn: Binding(get: { category.on && !model.withheldNotificationCategories.contains(category.id) }, set: { value in Task { await model.setNotificationCategory(category.id, on: value) } }))
                            .disabled(model.pendingNotificationCategories.contains(category.id))
                    }
                    Text("Notifications never include your content: they only say that something needs you.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                }
                section("What Atlas can do") { AtlasCapabilitiesList(model: model) }
                section("Appearance and accessibility") {
                    Text("Atlas follows your Mac's light or dark appearance, text size, Increase Contrast and Reduce Motion settings.").foregroundStyle(theme.textSecondary)
                }
                section("Diagnostics") {
                    Text(model.launch.message ?? "Atlas is running.").foregroundStyle(theme.textSecondary)
                    Text("Diagnostics never include your questions, documents or mail.").font(TextStyle.caption).foregroundStyle(theme.textMuted)
                }
                if let failure = model.failure { StateNotice(text: failure, style: .problem) }
            }
            .padding(Space.xl).readingColumn()
        }
        .task { await model.loadSettings() }
        .confirmationDialog("Rebuild local search data?", isPresented: Binding(
            get: { rebuildChoice != nil }, set: { if !$0 { rebuildChoice = nil } }
        )) {
            if let item = rebuildChoice {
                Button("Rebuild " + SourceNames.title(item.id)) { Task { await model.rebuildLocalIndex(item.id) } }
            }
        } message: {
            Text("Atlas will rebuild its search data only. It won’t change original files or messages. Search may be incomplete while work runs.")
        }
        .confirmationDialog("Revoke device access?", isPresented: Binding(
            get: { removingDevice != nil }, set: { if !$0 { removingDevice = nil } }
        ), presenting: removingDevice) { device in
            Button("Revoke access for " + device.label, role: .destructive) { Task { await model.revoke(device: device) } }
        } message: { device in
            Text("This device was paired " + device.pairedAt.formatted(date: .abbreviated, time: .shortened)
                + ". Revoking access stops it from connecting to Atlas. It does not wipe the device.")
        }
        .sheet(isPresented: $showsUnreadableFiles, onDismiss: model.clearUnreadableFiles) {
            UnreadableFilesSheet(model: model)
                .atlasForegroundPrivacy(always: true)
        }
    }

    @ViewBuilder private func section<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text(title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            content()
            Divider()
        }
    }
}


/// A QR code of the pairing invite, drawn locally.
enum QRCode {
    static func image(for text: String) -> NSImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let output = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)) else { return nil }
        let rep = NSCIImageRep(ciImage: output)
        let image = NSImage(size: rep.size)
        image.addRepresentation(rep)
        return image
    }
}

private struct AutomaticDocumentOCRSetting: View {
    @AppStorage("atlas.automaticDocumentOCR") private var enabled = false

    var body: some View {
        Toggle("Prepare scanned text while indexing", isOn: $enabled)
        Text("Changes take effect when you reopen Atlas. You can find drafts in Library. Only transcriptions you mark checked enter Ask or normal Library search.")
            .font(TextStyle.caption)
    }
}
