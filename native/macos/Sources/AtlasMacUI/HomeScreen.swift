import AtlasMacClient
import SwiftUI

/// Home: with no conversation, a greeting from local time, one Ask field, and at most three one-line items the Core returned.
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
                        AskField(model: model)
                        if !model.allowedSources.isEmpty {
                            if model.modelChoice == nil && model.connected {
                                QuietLine(text: "Model not reachable. See Settings.")
                            }
                            HomeItems(model: model)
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

/// The one Ask field. Enter sends, Shift+Enter starts a new line.
@MainActor
struct AskField: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .bottom, spacing: 16) {
                TextField("Ask Atlas", text: $model.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.system(size: 22))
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
            .padding(.horizontal, 24).padding(.vertical, 20)
            .background(AtlasStyle.tone, in: RoundedRectangle(cornerRadius: 18))
            if !model.selectedSources.isEmpty {
                Text("Answers use: " + model.selectedSources.sorted().map(display).joined(separator: ", "))
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
        }
    }
}

/// Up to three one-line items. Briefing items come first, then active conversations. Shows nothing when the Core returns none.
@MainActor
struct HomeItems: View {
    @ObservedObject var model: WorkspaceModel

    private struct Line: Identifiable {
        let id: String; let text: String; let entry: ConversationList.Entry?
    }

    var body: some View {
        let lines = Array(items.prefix(3))
        VStack(alignment: .leading, spacing: 0) {
            ForEach(lines) { line in
                HairlineRule()
                if let entry = line.entry {
                    Button { Task { await model.openHistory(entry) } } label: { row(line.text) }
                        .buttonStyle(.plain)
                } else {
                    row(line.text)
                }
            }
            if !lines.isEmpty { HairlineRule() }
        }
        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
    }

    private func row(_ text: String) -> some View {
        Text(text).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).lineLimit(1)
            .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 14)
            .contentShape(Rectangle())
    }

    private var items: [Line] {
        let briefing = availableBriefingSections(model).flatMap { section in
            section.items.map { Line(id: "b-\($0.id)", text: $0.title, entry: nil) }
        }
        let active = (model.history?.items ?? [])
            .filter { !$0.state.terminal && !$0.archived }
            .map { Line(id: "h-\($0.taskId)", text: $0.question, entry: $0) }
        return briefing + active
    }
}

