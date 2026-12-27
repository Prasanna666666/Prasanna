import SwiftUI
import UIKit
import AtlasMacClient

/// The Core's refusal or failure as one plain line, as the phone shows every paired-role call.
private func coreNotice(_ error: Error) -> String {
    (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request."
}

/// NA-40: Today reads the same briefing route as the Mac Today screen, through the shared paired client.
/// The Core decides what it returns; a refusal is shown as the Core's own line.
@MainActor
struct MobileTodayView: View {
    @ObservedObject var state: MobileState
    @State private var panel: DomainPanel?
    @State private var notice: String?
    @State private var weather: WeatherReport?
    @State private var open: DomainDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                header
                weatherBlock
                content
            }
        }
        .refreshable { await load() }
        .task { await load() }
    }

    /// The greeting for the local time, and today's date. No other header content.
    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            ScreenHeader(title: Self.greeting)
            Text(Date().formatted(.dateTime.weekday(.wide).day().month(.wide)))
                .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.muted)
        }
    }

    /// The clothing card and the weather tile. Both come only from the Core's configured weather (GET /v1/weather)
    /// and only while the Settings toggle is on. Otherwise nothing is shown. The commute and host tiles have no Core source yet and are absent.
    @ViewBuilder private var weatherBlock: some View {
        if let weather, let line = weather.line, let tenths = weather.temperatureTenthsC {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("What to wear").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    Text(Self.clothing(tenths)).font(AtlasStyle.display(24)).foregroundStyle(AtlasStyle.text)
                }
                .padding(18)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12).fill(AtlasStyle.tone))
                .accessibilityElement(children: .combine)
                VStack(alignment: .leading, spacing: 4) {
                    Text("Weather").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    Text(line).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12).fill(AtlasStyle.tone))
                .accessibilityElement(children: .combine)
            }
        }
    }

    @ViewBuilder private var content: some View {
        if let open {
            DomainDetailView(detail: open) { self.open = nil }
        } else {
            if let notice {
                QuietLine(text: notice)
            } else if sections.isEmpty {
                Button("Ask Atlas what needs you today") {
                    state.openNextStep(.home, draft: "What needs my attention today?")
                }
                .buttonStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
            }
            ForEach(sections) { block in
                MobileGroup(block.title) {
                    ForEach(Array(block.lines.enumerated()), id: \.offset) { index, line in
                        if index < block.details.count, let detail = block.details[index] {
                            Button { open = detail } label: { PlainRow(text: line) }
                                .buttonStyle(.plain)
                        } else {
                            PlainRow(text: line)
                        }
                    }
                }
            }
            if notice == nil && !sections.isEmpty {
                Button("Ask Atlas what needs you today") {
                    state.openNextStep(.home, draft: "What needs my attention today?")
                }
                .buttonStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
            }
        }
    }

    private var sections: [DomainBlock] { (panel?.blocks ?? []).filter { !$0.lines.isEmpty } }

    private static var greeting: String {
        let hour = Calendar.current.component(.hour, from: Date())
        if hour < 12 { return "Good morning" }
        if hour < 18 { return "Good afternoon" }
        return "Good evening"
    }

    /// A clothing suggestion from the Core's temperature in tenths of a degree Celsius.
    static func clothing(_ tenths: Int) -> String {
        switch tenths {
        case ..<50: return "A warm coat and a scarf"
        case ..<120: return "A jacket or warm layers"
        case ..<200: return "A light jacket or a sweater"
        case ..<260: return "A T-shirt with a light layer"
        default: return "Light, breathable clothes"
        }
    }

    private func load() async {
        // Settings (Refresh): insights reload only when due. Manual keeps what is shown.
        guard AtlasPreferences.insightsDue(loaded: panel != nil) else { return }
        if AtlasPreferences.weatherLine, let client = state.nativeClient {
            weather = try? await client.weather()
        } else {
            weather = nil
        }
        let result = await DomainCall.run(state) { try await DomainLoaders.page(.today, $0) }
        panel = result.0
        notice = result.1
        if notice == nil { AtlasPreferences.stampInsightsRefresh() }
    }
}

/// Activity, as the Mac Activity screen: decisions waiting for the owner (exact text, Approve exactly this),
/// then the tasks issued on this phone, then the tasks the owner shared with this phone.
@MainActor
struct MobileActivityView: View {
    @ObservedObject var state: MobileState
    @State private var approvals: PendingApprovalList?
    @State private var approvalNotice: String?
    @State private var review: ApprovalReview?
    @State private var decisionNotice: String?
    @State private var busy = false

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Activity")
                LinkStatusView(state: state)
                approvalsContent
                tasksContent
                MobileSharedTasks(state: state)
            }
        }
        .refreshable { await reloadAll() }
        .task { await loadApprovals() }
        .sheet(item: $review) { current in
            ApprovalSheet(
                review: current,
                busy: busy,
                onDecide: { decision in Task { await decide(decision) } },
                onClose: { review = nil }
            )
        }
    }

    @ViewBuilder private var approvalsContent: some View {
        if let items = approvals?.items, !items.isEmpty {
            MobileGroup("Waiting for you") {
                ForEach(items) { entry in
                    VStack(alignment: .leading, spacing: 0) {
                        HairlineRule()
                        HStack(spacing: 16) {
                            Text(DomainLoaders.words(entry.action)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                            Spacer()
                            Button("Review") { Task { await openReview(entry) } }
                                .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                                .disabled(busy)
                        }
                        .padding(.vertical, 14)
                    }
                }
            }
        }
        if let approvalNotice { QuietLine(text: approvalNotice) }
        if let decisionNotice { QuietLine(text: decisionNotice) }
    }

    @ViewBuilder private var tasksContent: some View {
        if state.turns.isEmpty && (approvals?.items.isEmpty ?? true) && approvalNotice == nil {
            QuietLine(text: "Nothing is waiting.")
        }
        if !state.turns.isEmpty {
            MobileGroup("Tasks") {
                ForEach(Array(state.turns.reversed())) { turn in
                    taskRow(turn)
                }
            }
        }
    }

    private func taskRow(_ turn: MobileTurn) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            VStack(alignment: .leading, spacing: 7) {
                Text(turn.question).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).lineLimit(2)
                Text(turn.task.map { "Last observed: " + $0.state.lifecycleLabel } ?? "Core receipt not confirmed")
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                if let issue = turn.issue { Text(issue).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted) }
                if let task = turn.task, state.isAuthorized, task.cancelRequested {
                    Text("Stop requested; waiting for the Core.").font(AtlasStyle.caption)
                }
                HStack(spacing: 16) {
                    if turn.taskID != nil {
                        Button("Refresh") { Task { await state.refreshTask(turn.id) } }
                        if turn.pending {
                            Button("Stop", role: .destructive) { Task { await state.stop(turn.id) } }
                        }
                    } else if !turn.abandoned {
                        Button("Retry same request") { Task { await state.retryUnconfirmed(turn.id) } }
                        Button("Leave unconfirmed") { state.leaveUnconfirmed(turn.id) }
                    }
                }
                .buttonStyle(.borderless)
                .font(AtlasStyle.body)
                .disabled(!state.isAuthorized || state.isSubmitting)
            }
            .padding(.vertical, 14)
        }
    }

    private func loadApprovals() async {
        guard let client = state.nativeClient else { return }
        do {
            let list = try await client.pendingApprovals()
            approvals = list
            approvalNotice = nil
            await LocalNotifier.announceApprovals(list.items)
        } catch {
            approvals = nil
            approvalNotice = coreNotice(error)
        }
    }

    private func reloadAll() async {
        await state.refreshConnection()
        await loadApprovals()
        if let id = state.unresolvedTurn?.id, state.isAuthorized { await state.refreshTask(id) }
    }

    /// The exact request the Core shows for review. Nothing is decided here.
    private func openReview(_ entry: PendingApprovalList.Entry) async {
        guard let client = state.nativeClient else { return }
        busy = true
        defer { busy = false }
        decisionNotice = nil
        do {
            review = try await client.review(entry)
        } catch {
            approvalNotice = coreNotice(error)
        }
    }

    /// Records the decision for the exact reviewed request, as the Mac Activity does.
    private func decide(_ decision: ReviewDecision) async {
        guard let client = state.nativeClient, let current = review else { return }
        busy = true
        defer { busy = false }
        do {
            let result = try await client.decide(current, decision)
            review = nil
            decisionNotice = result.granted
                ? "Approval recorded for the exact request. No action was executed here."
                : (result.declined == true ? "Request declined." : "This request was not granted.")
            await loadApprovals()
        } catch {
            review = nil
            approvalNotice = coreNotice(error)
        }
    }
}

/// The exact request the owner is asked to decide (Mac ApprovalSheet). Nothing runs from this sheet beyond the recorded decision.
@MainActor
struct ApprovalSheet: View {
    let review: ApprovalReview
    let busy: Bool
    let onDecide: (ReviewDecision) -> Void
    let onClose: () -> Void

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: 20) {
                ScreenHeader(title: DomainLoaders.words(review.action))
                Text("Expires \(review.expiresAt)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                Text(review.responseText).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                VStack(alignment: .leading, spacing: 16) {
                    Button("Approve exactly this") { onDecide(.approve) }
                        .buttonStyle(.plain).font(AtlasStyle.body.weight(.semibold)).foregroundStyle(AtlasStyle.accent)
                    Button("Decline") { onDecide(.decline) }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                    Button("Not now") { onClose() }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                }
                .disabled(busy)
            }
        }
    }
}

/// Tasks the owner shared with this phone: read-only lists, opened one at a time (UC-033).
@MainActor
struct MobileSharedTasks: View {
    @ObservedObject var state: MobileState
    @State private var selectedID: String?
    @State private var showingHandoff = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            MobileGroup("Shared from your Mac") {
                if let current = state.handoffs, state.isAuthorized {
                    TimelineView(.periodic(from: .now, by: 1)) { moment in
                        let visible = current.handoffs.filter { entry in
                            timestamp(entry.expiresAt).map { $0 > moment.date } ?? false
                        }
                        VStack(alignment: .leading, spacing: 0) {
                            if visible.isEmpty {
                                PlainRow(text: "No current shared tasks.")
                            }
                            ForEach(visible) { entry in
                                VStack(alignment: .leading, spacing: 0) {
                                    HairlineRule()
                                    Button {
                                        selectedID = entry.taskId
                                        showingHandoff = true
                                        Task { await state.openHandoff(entry.taskId) }
                                    } label: {
                                        VStack(alignment: .leading, spacing: 3) {
                                            Text(entry.question).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).lineLimit(2)
                                            Text("Reported \(entry.state.lifecycleLabel) · read-only")
                                                .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                                        }
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .padding(.vertical, 14)
                                        .contentShape(Rectangle())
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            if current.more {
                                Text("This list has a display limit; additional shares may exist.")
                                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                        }
                    }
                } else {
                    PlainRow(text: "Shared-task list unavailable.")
                }
            }
            Button("Refresh shared tasks") { Task { await state.refreshConnection() } }
                .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                .padding(.top, 12)
                .disabled(!state.hasConnectionInput)
        }
        .sheet(isPresented: $showingHandoff, onDismiss: { state.closeHandoff(); selectedID = nil }) {
            NavigationStack {
                CanvasPage {
                    TimelineView(.periodic(from: .now, by: 1)) { moment in
                        VStack(alignment: .leading, spacing: 14) {
                            ScreenHeader(title: "Shared task")
                            Text("Read-only").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            if state.isReadingHandoff {
                                ProgressView("Checking current share…")
                            } else if let result = state.handoffAnswer, state.isAuthorized,
                                      result.freshness == .current,
                                      let expiry = state.handoffExpiry, moment.date < expiry {
                                Text("Task \(result.taskID)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                                    .textSelection(.enabled)
                                Text(result.phase?.lifecycleLabel ?? "Unknown").font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                if let answer = result.answer {
                                    MobileAnswerView(answer: answer, openCitation: nil)
                                } else {
                                    Text("No confirmed answer yet.").font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                                }
                                let control = state.handoffs?.handoffs.first(where: { $0.taskId == result.taskID })?.control == true
                                if control { SharedControlPanel(state: state, taskID: result.taskID) }
                                Text(control ? "Expires \(expiry.formatted(date: .abbreviated, time: .shortened)). The owner shared control of this one task."
                                     : "Expires \(expiry.formatted(date: .abbreviated, time: .shortened)). This share cannot stop the Mac task, issue a follow-up, or approve an action.")
                                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            } else {
                                QuietLine(text: state.handoffNotice ?? "The share is no longer current or available.")
                            }
                        }
                    }
                }
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Done") { showingHandoff = false } }
                    ToolbarItem(placement: .primaryAction) {
                        Button("Refresh", systemImage: "arrow.clockwise") {
                            if let id = selectedID { Task { await state.openHandoff(id) } }
                        }.labelStyle(.iconOnly)
                    }
                }
            }
        }
    }
}

/// UC-033: steps, stop, pause, resume and the exact approval workflow for one task shared with control.
@MainActor
struct SharedControlPanel: View {
    @ObservedObject var state: MobileState
    let taskID: String
    @State private var reviewing: String?

    private func run(_ operation: String, approvalID: String? = nil, digest: String? = nil) {
        Task { await state.controlShared(taskID, operation, approvalID: approvalID, digest: digest) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Button("Steps") { run("status") }
                Button("Pause") { run("pause") }
                Button("Resume") { run("resume") }
                Button("Stop") { run("stop") }
            }
            Button("Continue this conversation") { state.continueShared(taskID) }
            if state.sharedFollowUp == taskID { Text("Your next question in Home continues this conversation.").font(AtlasStyle.caption) }
            if let current = state.controlled, current.taskId == taskID {
                if current.paused { Text("Paused.") }
                ForEach(Array(current.steps.enumerated()), id: \.offset) { _, step in
                    HStack {
                        Text("\(step.tool): \(step.state)").font(AtlasStyle.caption)
                        if step.state == "held", let approval = step.approvalId {
                            Button("Review exact request") { reviewing = approval; run("review", approvalID: approval) }
                        }
                    }
                }
                if let text = current.reviewText, let digest = current.digest, let approval = reviewing {
                    Text(text).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                    HStack {
                        Button("Decline") { run("decline", approvalID: approval, digest: digest) }
                        Button("Approve exact request") { run("approve", approvalID: approval, digest: digest) }
                    }
                }
            }
        }.buttonStyle(.bordered)
    }
}
