import AtlasMacClient
import SwiftUI

/// The chat: one conversation column. The owner's questions and Atlas's replies alternate.
/// The reply appears in place and shows a plain status line while the task works.
/// The composer stays fixed at the bottom. The screen is not reloaded between turns.
@MainActor
struct ChatScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 28) {
                        ForEach(model.turns) { turn in
                            OwnerMessage(text: turn.question)
                            AtlasReply(model: model, turn: turn)
                        }
                        Color.clear.frame(height: 1).id("chat-bottom")
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                    .padding(.horizontal, 56)
                    .padding(.vertical, 28)
                    .frame(maxWidth: .infinity, alignment: .center)
                }
                .onChange(of: scrollKey) { _, _ in
                    withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo("chat-bottom", anchor: .bottom) }
                }
            }
            if let notice = model.modelNotice {
                QuietLine(text: notice)
                    .padding(.horizontal, 56)
            }
            Composer(model: model)
                .frame(maxWidth: AtlasStyle.columnWidth)
                .padding(.horizontal, 56)
                .padding(.bottom, 24)
                .padding(.top, 12)
                .frame(maxWidth: .infinity)
        }
        .background(AtlasStyle.canvas)
    }

    private var header: some View {
        HStack {
            Spacer()
            if !model.running {
                Button("New question") { model.newChat() }
                    .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
            }
        }
        .frame(maxWidth: AtlasStyle.columnWidth)
        .padding(.horizontal, 56)
        .padding(.top, 20)
    }

    /// Changes whenever a turn is added, changes state or receives its answer, so the column follows the newest content.
    private var scrollKey: String {
        let last = model.turns.last
        return "\(model.turns.count)|\(last?.taskID ?? "")|\(last?.state.rawValue ?? "")|\(last?.answer?.answer.count ?? 0)|\(last?.draft?.count ?? 0)"
    }
}

/// The owner's question: right-aligned text with no box (NA-51); the alignment sets it apart from Atlas's replies.
struct OwnerMessage: View {
    let text: String

    var body: some View {
        HStack {
            Spacer(minLength: 80)
            Text(text)
                .font(AtlasStyle.lead)
                .foregroundStyle(AtlasStyle.text)
                .textSelection(.enabled)
                .multilineTextAlignment(.trailing)
        }
        .frame(maxWidth: .infinity, alignment: .trailing)
        .accessibilityLabel("You: \(text)")
    }
}

/// Atlas's reply: left-aligned text with no box. Shows the live status while the task runs,
/// then the answer in place, its verification, sources and limitations.
@MainActor
struct AtlasReply: View {
    @ObservedObject var model: WorkspaceModel
    let turn: WorkspaceModel.Turn

    private var isLive: Bool { turn.taskID == model.activeTaskID }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let answer = turn.answer {
                Text(verification(answer.verification.status))
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                Text(answer.answer)
                    .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                // The Core checks the answer after it is written; a failed check gets one short line under it.
                if !answer.verification.citationFailures.isEmpty || answer.verification.status == "unverified" {
                    Text("Correction: a check did not pass on this answer.")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                ForEach(Array(answer.citations.enumerated()), id: \.offset) { index, citation in
                    Button {
                        Task { await model.openSource(taskID: turn.taskID, index: index, citation: citation) }
                    } label: {
                        Text("Source: \(display(citation.evidence.sourceType))")
                    }
                    .buttonStyle(.plain).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                }
                ForEach(answer.limitations, id: \.self) { limit in
                    Text(limit).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                // NA-32: the final state stays under the answer ("Completed", "Completed with limitations", ...).
                if turn.state.terminal {
                    Text(turn.state.lifecycleLabel)
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        .accessibilityLabel("Final state: \(turn.state.lifecycleLabel)")
                }
            } else if let draft = turn.draft, !draft.isEmpty {
                // Streamed text is the answer as it is written: the same text, growing in place.
                Text(draft)
                    .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if !turn.draftClosed {
                    Text("Writing").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        .accessibilityLabel("Status: Writing")
                }
            } else {
                statusLine
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private var statusLine: some View {
        HStack(spacing: 10) {
            if isLive && model.running {
                ProgressView().controlSize(.small)
            }
            Text(turn.state.lifecycleLabel)
                .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.muted)
                .accessibilityLabel("Status: \(turn.state.lifecycleLabel)")
        }
    }

    private func verification(_ status: String) -> String {
        switch status {
        case "verified": return "Verified"
        case "partially_verified": return "Partly verified"
        default: return "Unverified"
        }
    }
}

/// The input at the bottom: Return sends, Shift+Return adds a line, Stop while a task runs.
@MainActor
struct Composer: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AskField(model: model)
    }
}
