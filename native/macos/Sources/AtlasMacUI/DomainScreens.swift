import AtlasMacClient
import SwiftUI

@MainActor
struct TodayScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var urgentOnly = false
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading) {
                    Text("Today").font(.largeTitle.weight(.semibold))
                    Text("Your latest guarded briefing").foregroundStyle(.secondary)
                }
                Spacer()
                Toggle("Urgent only", isOn: $urgentOnly).toggleStyle(.switch)
                Button { Task { await model.refreshToday() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
            }.padding(20)
            ScrollView {
                if let briefing = model.briefing, let snapshot = briefing.latest {
                    VStack(alignment: .leading, spacing: 16) {
                        Text("Prepared \(snapshot.generatedAt) · \(briefing.timezone)")
                            .font(.caption).foregroundStyle(.secondary)
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 260), spacing: 14)], alignment: .leading, spacing: 14) {
                            ForEach(snapshot.sections) { section in
                                NativeCard {
                                    Text(display(section.area)).font(.title3.weight(.semibold))
                                    if section.state == "not_permitted" || section.state == "unavailable" {
                                        Label(section.state == "not_permitted" ? "Not permitted" : "Unavailable", systemImage: "info.circle")
                                            .foregroundStyle(.secondary)
                                        if let reason = section.reason { Text(display(reason)).font(.caption) }
                                    } else {
                                        let rows = section.items.filter { !urgentOnly || $0.priority == "urgent" }
                                        if rows.isEmpty { Text("No matching items in this briefing.").foregroundStyle(.secondary) }
                                        ForEach(rows) { item in
                                            VStack(alignment: .leading, spacing: 5) {
                                                HStack {
                                                    Text(item.title).font(.headline)
                                                    Spacer()
                                                    if item.priority == "urgent" { Image(systemName: "exclamationmark.circle").accessibilityLabel("Urgent") }
                                                }
                                                if let at = item.at { Text(at).font(.caption).foregroundStyle(.secondary) }
                                                if let amount = item.amount { Text("\(amount) \(item.currency ?? "")").font(.title3.monospacedDigit()) }
                                                if let typical = item.typical { Text("Typical: \(typical) \(item.currency ?? "")").font(.caption) }
                                                if !item.new { Text("Previously shown").font(.caption).foregroundStyle(.secondary) }
                                            }.padding(.vertical, 8)
                                            Divider()
                                        }
                                    }
                                    if !section.notChecked.isEmpty {
                                        Text("Not checked: \(section.notChecked.map(display).joined(separator: ", "))").font(.caption).foregroundStyle(.secondary)
                                    }
                                    if let omitted = section.omitted, omitted > 0 { Text("\(omitted) not shown").font(.caption) }
                                }
                            }
                        }
                    }.padding(20)
                } else {
                    ContentUnavailableView("No current briefing", systemImage: "sparkle",
                        description: Text("No current authorised briefing was returned. Atlas does not fabricate a dashboard."))
                }
            }
        }.task { await model.refreshToday() }
    }
}

@MainActor
struct HistoryScreen: View {
    @ObservedObject var model: WorkspaceModel
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Past chats").font(.largeTitle.weight(.semibold))
            HStack {
                TextField("Search conversations", text: $model.query).textFieldStyle(.roundedBorder)
                    .onSubmit { Task { await model.refreshHistory() } }
                Picker("View", selection: $model.historyView) {
                    ForEach(HistoryView.allCases) { Text(display($0.rawValue)).tag($0) }
                }.frame(maxWidth: 180)
                Button("Search") { Task { await model.refreshHistory() } }
            }
            if let history = model.history {
                if history.items.isEmpty { Text("No matching conversations.").foregroundStyle(.secondary) }
                if history.more { Text("More matching conversations are not shown; narrow your search.").font(.caption) }
                List(history.items) { item in
                    Button { Task { await model.openHistory(item) } } label: {
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(item.question.isEmpty ? "Conversation" : item.question).lineLimit(2)
                                Text("\(item.state.title) · \(item.createdAt)").font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if item.pinned { Image(systemName: "pin").accessibilityLabel("Pinned") }
                            if item.answer == "withheld" { Label("Withheld", systemImage: "lock").font(.caption) }
                        }.contentShape(Rectangle())
                    }.buttonStyle(.plain).disabled(model.running || model.submitting || model.waitingForRetry)
                }
            } else {
                ContentUnavailableView("History not available", systemImage: "clock",
                                       description: Text("No current history was returned from the private Core."))
            }
            if model.running { Text("An active task is open. Finish or stop it before opening another conversation.").font(.caption).foregroundStyle(.secondary) }
        }.padding(20).task { await model.refreshHistory() }
    }
}

@MainActor
struct ReviewScreen: View {
    @ObservedObject var model: WorkspaceModel
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading) {
                    Text("Activity").font(.largeTitle.weight(.semibold))
                    Text("Requests waiting for your decision").foregroundStyle(.secondary)
                }
                Spacer()
                Button { Task { await model.refreshApprovals() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
            }
            DesktopSessionPanel(model: model)
            if let approvals = model.approvals {
                if approvals.items.isEmpty { ContentUnavailableView("Nothing awaiting review", systemImage: "checkmark.circle") }
                else {
                    if approvals.truncated { Text("More requests exist beyond this list.").font(.caption) }
                    List(approvals.items) { item in
                        HStack {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(display(item.action)).font(.headline)
                                Text("Expires \(item.expiresAt)").font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button("Review exact request") { Task { await model.openApproval(item) } }.disabled(model.reviewBusy)
                        }
                    }
                }
            } else {
                ContentUnavailableView("Review unavailable", systemImage: "lock",
                    description: Text("No current pending approval list was returned."))
            }
        }.padding(20).task { await model.refreshApprovals() }
            .sheet(item: $model.approvalReview) { review in
                VStack(alignment: .leading, spacing: 14) {
                    HStack {
                        Text(display(review.action)).font(.title2.weight(.semibold)); Spacer()
                        Button("Close") { model.approvalReview = nil }.keyboardShortcut(.cancelAction).disabled(model.reviewBusy)
                    }
                    Text("Expires \(review.expiresAt)").font(.caption).foregroundStyle(.secondary)
                    Text("Review the exact request. This screen records a decision only; it does not execute the action.")
                    ScrollView {
                        Text(review.responseText).font(.system(.body, design: .monospaced))
                            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    }.padding(12).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                    HStack {
                        Button("Decline") { Task { await model.decideApproval(.decline) } }
                        Spacer()
                        Button("Approve exact request") { Task { await model.decideApproval(.approve) } }.buttonStyle(.borderedProminent)
                    }.disabled(model.reviewBusy)
                }.padding(24).frame(minWidth: 560, minHeight: 420)
            }
    }
}

/// DSK-02: the visible, revocable desktop session: state, chosen windows, steps and results, pause, resume and stop.
@MainActor
struct DesktopSessionPanel: View {
    @ObservedObject var model: WorkspaceModel
    var body: some View {
        NativeCard {
            HStack {
                Text("Operate an app").font(.headline)
                Spacer()
                Button("Refresh session") { Task { await model.refreshDesktop() } }
            }
            if let session = model.desktop {
                Text("Session: \(display(session.state))")
                ForEach(session.chosen, id: \.self) { Text("\($0.app): \($0.window)").font(.caption) }
                ForEach(Array(session.steps.enumerated()), id: \.offset) { _, step in
                    Text("\(step.action) in \(step.app): \(display(step.outcome))").font(.caption)
                }
                HStack {
                    if session.state == "on" { Button("Pause, I take over") { Task { await model.changeDesktop("pause") } } }
                    if session.state == "paused" { Button("Resume") { Task { await model.changeDesktop("resume") } } }
                    if session.state == "on" || session.state == "paused" { Button("Stop") { Task { await model.changeDesktop("stop") } } }
                }
            } else {
                Text("No current session state was returned.").font(.caption).foregroundStyle(.secondary)
            }
            if let list = model.desktopWindows {
                if let error = list.error { Text("Open windows cannot be listed: \(display(error))").font(.caption) }
                ForEach(list.windows, id: \.self) { window in
                    Button("Allow \(window.app): \(window.title) for 5 minutes") { Task { await model.enableDesktop(window) } }
                }
            }
        }.task { await model.refreshDesktop() }
    }
}
