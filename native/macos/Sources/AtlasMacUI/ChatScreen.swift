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
                            AskBubble(turn.question)
                            AtlasReply(model: model, turn: turn)
                        }
                        if let question = model.pendingQuestion { pending(question) }
                        if model.running && model.monitoringStopped {
                            Button("Resume") { model.resumeStatus() }.buttonStyle(.bordered)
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

    /// The question before the Core has accepted it: a spinner while it is sent, and the choice to send it again if it was not confirmed.
    @ViewBuilder private func pending(_ question: String) -> some View {
        AskBubble(question)
        if model.submitting {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                QuietLine(text: "Sending…")
            }
        } else {
            VStack(alignment: .leading, spacing: 10) {
                QuietLine(text: "The Core did not confirm this question.")
                HStack(spacing: 12) {
                    Button("Try again") { Task { await model.retrySubmission() } }
                        .buttonStyle(.borderedProminent).tint(AtlasStyle.accent)
                    Button("Discard") { model.abandonRetry() }.buttonStyle(.bordered)
                }
            }
        }
    }

    private var header: some View {
        HStack {
            Spacer()
            if !model.running && model.pendingQuestion == nil {
                Button { model.newChat() } label: { Image(systemName: "square.and.pencil").font(.system(size: 17)) }
                    .buttonStyle(.plain).foregroundStyle(AtlasStyle.muted).accessibilityLabel("New chat")
            }
        }
        .frame(maxWidth: AtlasStyle.columnWidth)
        .padding(.horizontal, 56)
        .padding(.top, 20)
    }

    /// Changes whenever a turn is added, changes state or receives its answer, so the column follows the newest content.
    private var scrollKey: String {
        let last = model.turns.last
        return "\(model.pendingQuestion ?? "")|\(model.submitting)|\(model.turns.count)|\(last?.taskID ?? "")|\(last?.state.rawValue ?? "")|\(last?.answer?.answer.count ?? 0)|\(last?.streamed.text.count ?? 0)"
    }
}

/// Atlas's reply: one closed line with what it is doing or did, the answer as it is written, then its sources. How it was checked and any
/// limit stay inside the closed line; a stopped or failed question says so in one short sentence.
@MainActor
struct AtlasReply: View {
    @ObservedObject var model: WorkspaceModel
    let turn: WorkspaceModel.Turn

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ReplyView(text: words, work: turn.work, working: turn.taskID == model.activeTaskID && !model.monitoringStopped && turn.answer == nil && !turn.state.terminal,
                      sources: turn.answer.map { ReplySource.of($0) } ?? [], answeredBy: turn.answer?.answeredBy) { index in
                guard let answer = turn.answer, answer.citations.indices.contains(index) else { return }
                Task { await model.openSource(taskID: turn.taskID, index: index, citation: answer.citations[index]) }
            }
            if let answer = turn.answer, !turn.temporary, !model.learningFeedbackSubmitted.contains(turn.taskID) {
                HStack(spacing: 10) {
                    Text("Was this useful?").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    Button("Helpful") { Task { await model.recordLearningFeedback(taskID: turn.taskID, answer: answer, signal: "helpful") } }
                    Button("Not helpful") { Task { await model.recordLearningFeedback(taskID: turn.taskID, answer: answer, signal: "unhelpful") } }
                    Button("Needs correction") { Task { await model.recordLearningFeedback(taskID: turn.taskID, answer: answer, signal: "corrected") } }
                }
                .buttonStyle(.borderless)
                .font(AtlasStyle.body)
            }
            if let learned = model.learningRecommendation, learned.advisoryOnly, model.turns.last?.taskID == turn.taskID {
                VStack(alignment: .leading, spacing: 4) {
                    Text("What Atlas is learning").font(AtlasStyle.lead)
                    Text("Evidence currently favours \(learned.recommendedStrategy) over \(learned.comparedWith) (\(learned.observations) observations).")
                        .font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                    Text("Recommendation only. Atlas will not change its settings without your approval.")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    if learned.requiresOwnerApproval,
                       model.modelChoice?.eligible?.contains(where: { $0.modelId == learned.recommendedStrategy }) == true {
                        Button("Use this model") { Task { await model.applyLearningRecommendation() } }
                            .buttonStyle(.borderless)
                    }
                }
                .padding(.top, 4)
            }
        }
    }

    private var words: String {
        if let answer = turn.answer { return answer.answer }
        if let draft = turn.streamed.shown { return draft }
        switch turn.state {
        case .failed: return "I couldn’t finish that. Try again."
        case .cancelled: return "Stopped."
        case .expired: return "That took too long. Try again."
        case .waitingForOwner: return "This needs your decision in Activity."
        default: return ""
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
