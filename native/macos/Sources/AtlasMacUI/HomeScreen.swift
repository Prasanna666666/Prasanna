import AtlasMacClient
import SwiftUI

/// Home: with no conversation, a greeting from local time, one Ask field, and the briefing groups of spec 4.1.1.
/// With a conversation, the chat replaces the greeting (see ChatScreen).
@MainActor
struct HomeScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        Group {
            if model.turns.isEmpty {
                CanvasPage {
                    VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                        ScreenHeader(title: greeting)
                        if model.connected && model.allowedSources.isEmpty {
                            GetStarted(model: model)
                        }
                        AskField(model: model)
                        if !model.allowedSources.isEmpty {
                            if let notice = model.modelNotice {
                                QuietLine(text: notice)
                            }
                            HomeItems(model: model)
                        }
                        if HomeGroups(model: model).isEmpty && model.modelNotice == nil {
                            QuietLine(text: "Nothing needs your attention today. Ask Atlas a question to begin.")
                        }
                    }
                }
            } else {
                ChatScreen(model: model)
            }
        }
        .task { await model.refreshToday(); await model.refreshHistory() }
    }

    private var greeting: String {
        let hour = Calendar.current.component(.hour, from: Date())
        if hour < 12 { return "Good morning" }
        if hour < 18 { return "Good afternoon" }
        return "Good evening"
    }
}

/// NA-47: the first-run step. Shown only while the Core reports no allowed source; one consent step through the existing allowSources path.
@MainActor
struct GetStarted: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            QuietLine(text: "Allow Atlas to read your own documents, finance and health records. You only do this once.")
            Button("Allow") { Task { await model.allowDefaultSources() } }
                .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
        }
    }
}

/// The one Ask field. Enter sends, Shift+Enter starts a new line.
@MainActor
struct AskField: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .bottom, spacing: 16) {
                TextField("Ask Atlas", text: $model.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(AtlasStyle.lead)
                    .lineLimit(1...6)
                    .foregroundStyle(AtlasStyle.text)
                    .onKeyPress(keys: [.return]) { press in
                        if press.modifiers.contains(.shift) { return .ignored }
                        if model.canAsk { Task { await model.ask() } }
                        return .handled
                    }
                    .accessibilityLabel("Ask Atlas")
                if model.running {
                    Button("Stop") { Task { await model.cancelTask() } }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                } else {
                    Button { Task { await model.ask() } } label: {
                        Image(systemName: "arrow.up.circle.fill").font(.system(size: 30))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(model.canAsk ? AtlasStyle.accent : AtlasStyle.muted)
                    .disabled(!model.canAsk)
                    .accessibilityLabel("Send")
                }
            }
            .padding(.horizontal, 4).padding(.vertical, 16)
            .overlay(alignment: .bottom) { HairlineRule() }
            if !model.selectedSources.isEmpty {
                Text("Answers use: " + model.selectedSources.sorted().map(display).joined(separator: ", "))
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
        }
    }
}

/// The Home groups of spec 4.1.1, in order: one lead item, "For you today" (the digest), and "Pick up where you left off".
/// Each group is empty when the Core returns nothing for it; nothing is shown then.
@MainActor
struct HomeGroups {
    struct Line: Identifiable {
        let id: String; let text: String; let entry: ConversationList.Entry?
    }

    let lead: Line?
    let digest: [Line]
    let continueWhere: [Line]

    init(model: WorkspaceModel) {
        guard !model.allowedSources.isEmpty else {
            lead = nil; digest = []; continueWhere = []; return
        }
        let briefing = availableBriefingSections(model).flatMap { section in
            section.items.map { Line(id: "b-\($0.id)", text: $0.title, entry: nil) }
        }
        let active = (model.history?.items ?? [])
            .filter { !$0.state.terminal && !$0.archived }
            .map { Line(id: "h-\($0.taskId)", text: $0.question, entry: $0) }
        lead = briefing.first
        digest = Array(briefing.dropFirst().prefix(3))
        continueWhere = Array(active.prefix(3))
    }

    var isEmpty: Bool { lead == nil && digest.isEmpty && continueWhere.isEmpty }
}

/// The Home groups as one-line rows. Each row opens its conversation or stays plain when it has no entry.
@MainActor
struct HomeItems: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        let groups = HomeGroups(model: model)
        VStack(alignment: .leading, spacing: 28) {
            if let lead = groups.lead {
                VStack(alignment: .leading, spacing: 0) {
                    HairlineRule()
                    rowView(lead)
                    HairlineRule()
                }
            }
            if !groups.digest.isEmpty {
                section("For you today", groups.digest)
            }
            if !groups.continueWhere.isEmpty {
                section("Pick up where you left off", groups.continueWhere)
            }
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }

    private func section(_ title: String, _ lines: [HomeGroups.Line]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                .padding(.bottom, 6)
            ForEach(lines) { line in
                HairlineRule()
                rowView(line)
            }
            HairlineRule()
        }
    }

    @ViewBuilder
    private func rowView(_ line: HomeGroups.Line) -> some View {
        if let entry = line.entry {
            Button { Task { await model.openHistory(entry) } } label: { row(line.text) }
                .buttonStyle(.plain)
        } else {
            row(line.text)
        }
    }

    private func row(_ text: String) -> some View {
        Text(text).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).lineLimit(1)
            .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 14)
            .contentShape(Rectangle())
    }
}
