import SwiftUI
import UIKit
import AtlasMacClient

@MainActor
struct MobileTodayView: View {
    @ObservedObject var state: MobileState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                LinkStatusView(state: state)
                VStack(alignment: .leading, spacing: 12) {
                    Text("On this device").font(.headline)
                    HStack {
                        metric("Requests in session", state.turns.count, "bubble.left")
                        metric("Waiting", state.turns.filter(\.pending).count, "hourglass")
                    }
                    if let list = state.handoffs, state.isAuthorized {
                        Label("\(list.handoffs.count) shared tasks" + (list.more ? " · more may be available" : ""), systemImage: "macmini")
                            .font(.subheadline)
                    } else {
                        Label("Shared tasks unavailable", systemImage: "lock")
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                    Text("These are counts from the active native session and the current signed handoff list, not your personal-life data.")
                        .font(.caption).foregroundStyle(.secondary)
                }.panel()
                VStack(alignment: .leading, spacing: 9) {
                    Label("Private life briefing", systemImage: "lock.shield")
                        .font(.headline)
                    Text("Unavailable on this paired device").font(.title3.weight(.semibold))
                    Text("The Core's full daily briefing is owner-local only. This build cannot show your health, finance, calendar, plans or decisions remotely. Open Atlas on the Mac.")
                        .foregroundStyle(.secondary)
                }.panel()
            }
            .frame(maxWidth: 740).padding()
        }
        .navigationTitle("Today")
        .refreshable { await state.refreshConnection() }
    }

    private func metric(_ title: String, _ value: Int, _ symbol: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Image(systemName: symbol).foregroundStyle(Color.accentColor)
            Text(String(value)).font(.largeTitle.bold()).monospacedDigit()
            Text(title).font(.caption).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Color(uiColor: .systemBackground), in: RoundedRectangle(cornerRadius: 12))
    }
}

@MainActor
struct MobileHistoryView: View {
    @ObservedObject var state: MobileState
    @State private var selectedID: String?
    @State private var showingHandoff = false

    var body: some View {
        List {
            Section { LinkStatusView(state: state).listRowInsets(EdgeInsets()) }
            Section("Explicitly shared from your Mac") {
                if let current = state.handoffs, state.isAuthorized {
                    TimelineView(.periodic(from: .now, by: 1)) { moment in
                        let visible = current.handoffs.filter { entry in
                            timestamp(entry.expiresAt).map { $0 > moment.date } ?? false
                        }
                        VStack(alignment: .leading, spacing: 12) {
                            if visible.isEmpty {
                                Text("No current shared tasks.").foregroundStyle(.secondary)
                            }
                            ForEach(visible) { entry in
                                Button {
                                    selectedID = entry.taskId
                                    showingHandoff = true
                                    Task { await state.openHandoff(entry.taskId) }
                                } label: {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(entry.question).font(.body.weight(.medium)).lineLimit(2)
                                        Text("Reported \(entry.state.title) · read-only")
                                            .font(.caption).foregroundStyle(.secondary)
                                    }
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                .buttonStyle(.plain)
                            }
                            if current.more { Text("This list has a display limit; additional shares may exist.").font(.caption).foregroundStyle(.secondary) }
                        }
                    }
                } else {
                    Text("Shared-task list unavailable.").foregroundStyle(.secondary)
                }
                Button("Refresh shared tasks") { Task { await state.refreshConnection() } }
                    .disabled(!state.hasConnectionInput)
            }
            Section("This native session") {
                if state.turns.isEmpty {
                    Text("No questions asked in this session.").foregroundStyle(.secondary)
                }
                ForEach(state.turns.reversed()) { turn in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(turn.question).lineLimit(2)
                        Text(turn.task.map { "Last observed: " + $0.state.title } ?? "Unconfirmed")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            Section("Full conversation history") {
                Text("Unavailable on a paired device. The owner-only history route is not used to expose all of your Mac conversations.")
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle("History")
        .refreshable { await state.refreshConnection() }
        .sheet(isPresented: $showingHandoff, onDismiss: { state.closeHandoff(); selectedID = nil }) {
            NavigationStack {
                ScrollView {
                    TimelineView(.periodic(from: .now, by: 1)) { moment in
                        VStack(alignment: .leading, spacing: 14) {
                            Text("Shared task · read-only").font(.headline)
                            if state.isReadingHandoff {
                                ProgressView("Checking current share…")
                            } else if let result = state.handoffAnswer, state.isAuthorized,
                                      result.freshness == .current,
                                      let expiry = state.handoffExpiry, moment.date < expiry {
                                Text("Task \(result.taskID)").font(.caption).foregroundStyle(.secondary)
                                    .textSelection(.enabled)
                                Text(result.phase?.title ?? "Unknown")
                                if let answer = result.answer {
                                    MobileAnswerView(answer: answer, openCitation: nil)
                                } else {
                                    Text("No confirmed answer yet.").foregroundStyle(.secondary)
                                }
                                let control = state.handoffs?.handoffs.first(where: { $0.taskId == result.taskID })?.control == true
                                if control { SharedControlPanel(state: state, taskID: result.taskID) }
                                Text(control ? "Expires \(expiry.formatted(date: .abbreviated, time: .shortened)). The owner shared control of this one task."
                                     : "Expires \(expiry.formatted(date: .abbreviated, time: .shortened)). This share cannot stop the Mac task, issue a follow-up, or approve an action.")
                                    .font(.caption).foregroundStyle(.secondary)
                            } else {
                                Text(state.handoffNotice ?? "The share is no longer current or available.")
                                    .foregroundStyle(.secondary)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding()
                    }
                }
                .navigationTitle("Shared task")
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

@MainActor
struct MobileActivityView: View {
    @ObservedObject var state: MobileState
    var body: some View {
        List {
            Section { LinkStatusView(state: state).listRowInsets(EdgeInsets()) }
            Section("Tasks issued on this device") {
                if state.turns.isEmpty { Text("No tasks issued in this session.").foregroundStyle(.secondary) }
                ForEach(state.turns.reversed()) { turn in
                    VStack(alignment: .leading, spacing: 7) {
                        Text(turn.question).lineLimit(2).fontWeight(.medium)
                        Text(turn.task.map { "Last observed: " + $0.state.title } ?? "Core receipt not confirmed")
                            .font(.caption).foregroundStyle(.secondary)
                        if let issue = turn.issue { Text(issue).font(.caption).foregroundStyle(.secondary) }
                        if let task = turn.task, state.isAuthorized, task.cancelRequested {
                            Text("Stop requested; waiting for the Core.").font(.caption)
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
                        .font(.subheadline)
                        .disabled(!state.isAuthorized || state.isSubmitting)
                    }.padding(.vertical, 4)
                }
            }
            Section("Approvals and background notifications") {
                Text("Approval decisions remain on the Mac. This paired-device candidate has no qualified remote approval or push-notification route. Refresh while this app is open.")
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Activity")
        .refreshable {
            await state.refreshConnection()
            if let id = state.unresolvedTurn?.id, state.isAuthorized { await state.refreshTask(id) }
        }
    }
}

private extension View {
    @MainActor func panel() -> some View {
        self.frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 18))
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
            if state.sharedFollowUp == taskID { Text("Your next question in Chat continues this conversation.").font(.caption) }
            if let current = state.controlled, current.taskId == taskID {
                if current.paused { Text("Paused.") }
                ForEach(Array(current.steps.enumerated()), id: \.offset) { _, step in
                    HStack {
                        Text("\(step.tool): \(step.state)").font(.caption)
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
