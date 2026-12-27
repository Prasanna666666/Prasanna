import SwiftUI
import Foundation
import UIKit
import AVFoundation
import Speech
import AtlasMacClient

/// Chat, the phone's Chat tab: the model row, the first-run step (NA-47), the earlier questions, starter prompts on an
/// empty chat, the mode chips and the one Ask field. The conversation is read on MobileChatView. Briefing and weather are on Today.
@MainActor
struct MobileHomeView: View {
    @ObservedObject var state: MobileState
    @State private var modelLabel: String?
    @State private var modelNotice: String?

    /// Starter prompts from the owner's app. Tapping one fills the Ask field; the owner sends it.
    static let starterPrompts = [
        "When is my package coming?",
        "Write a polite mail to my landlord about a leaking tap",
        "Help me plan my kitchen renovation",
        "Save all energy bills of 2026 from my mail in iCloud, in Documents/Energy",
    ]

    /// Mode chips: each only sets a prompt prefix in the Ask field. Nothing else changes.
    static let modeChips = [
        ModeChip(label: "Think deeper", prefix: "Think deeper: "),
        ModeChip(label: "My things", prefix: "About my things: "),
        ModeChip(label: "Web", prefix: "Search the web: "),
        ModeChip(label: "Coding", prefix: "Coding question: "),
    ]

    var body: some View {
        VStack(spacing: 0) {
            LinkStatusView(state: state).padding(.horizontal, 20).padding(.top, 8)
            if let modelLabel {
                HStack(spacing: 12) {
                    Text("Model").font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                    Spacer(minLength: 8)
                    Text(modelLabel).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                }
                .padding(.horizontal, 20).padding(.top, 10)
                .accessibilityElement(children: .combine)
            }
            if let modelNotice {
                QuietLine(text: modelNotice).padding(.horizontal, 20).padding(.top, 6)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 28) {
                    chatContent
                }
                .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                .padding(20)
                .frame(maxWidth: .infinity)
            }
            .refreshable { await loadModel() }
            modeChipRow
            MobileComposer(state: state)
        }
        .background(AtlasStyle.canvas.ignoresSafeArea())
        .task { await loadModel() }
    }

    @ViewBuilder private var chatContent: some View {
        if state.isFirstRun { firstRunStep }
        if state.currentTurns.isEmpty && state.priorTurns.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(Self.starterPrompts, id: \.self) { prompt in
                    Button {
                        state.draft = prompt
                    } label: {
                        Text(prompt).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                            .multilineTextAlignment(.leading)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(14)
                            .background(RoundedRectangle(cornerRadius: 10).fill(AtlasStyle.tone))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
        if !state.priorTurns.isEmpty {
            MobileGroup("Pick up where you left off") {
                ForEach(Array(state.priorTurns.enumerated()), id: \.offset) { _, turn in
                    VStack(alignment: .leading, spacing: 0) {
                        HairlineRule()
                        VStack(alignment: .leading, spacing: 2) {
                            Text(turn.question).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).lineLimit(1)
                            Text(turn.task.map { $0.state.lifecycleLabel } ?? "Not confirmed")
                                .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 14)
                    }
                }
            }
        }
        if !state.currentTurns.isEmpty { chatLink }
    }

    /// NA-47: the first-run step, shown once until a source has been allowed from this phone.
    private var firstRunStep: some View {
        VStack(alignment: .leading, spacing: 14) {
            QuietLine(text: "Allow Atlas to read your own documents, finance and health records. You only do this once.")
            Button("Allow") { Task { await state.allowDefaultSources() } }
                .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                .disabled(!state.isAuthorized)
            if let notice = state.firstRunNotice { QuietLine(text: notice) }
        }
    }

    /// The mode chips above the Ask field. A tap puts its prefix in front of the question; no mode is kept.
    private var modeChipRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(Self.modeChips) { chip in
                    Button {
                        state.draft = chip.prefix + state.draft
                    } label: {
                        Text(chip.label).font(AtlasStyle.caption.weight(.medium)).foregroundStyle(AtlasStyle.text)
                            .padding(.horizontal, 12).padding(.vertical, 7)
                            .background(RoundedRectangle(cornerRadius: 8).fill(AtlasStyle.tone))
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 20)
        }
        .padding(.top, 8)
    }

    /// The Chat screen link, shown only once there is a conversation to open.
    private var chatLink: some View {
        NavigationLink {
            MobileChatView(state: state)
        } label: {
            VStack(alignment: .leading, spacing: 0) {
                HairlineRule()
                HStack(spacing: 12) {
                    Text("Open this conversation")
                        .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                .padding(.vertical, 14)
                .contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
    }

    /// The model row: Auto, or the installed model the Core reports. Hidden when the Core cannot be asked.
    private func loadModel() async {
        guard let client = state.nativeClient else { return }
        do {
            let choice = try await client.modelChoice()
            modelLabel = choice.choice.lowercased() == "auto" ? "Auto" : choice.choice
            modelNotice = choice.eligible?.isEmpty == true ? "No local model is installed yet." : nil
        } catch {
            modelLabel = nil
            modelNotice = "Model state is not available on this phone."
        }
    }
}

/// One mode chip: a label on the chip and the prompt prefix it adds.
struct ModeChip: Identifiable {
    let label: String
    let prefix: String
    var id: String { label }
}

/// The one Ask field with its controls, shared by Home and Chat (the Mac Ask field and composer).
@MainActor
struct MobileComposer: View {
    @ObservedObject var state: MobileState
    @State private var showSources = false
    @StateObject private var voice = MobileVoiceInput()

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            MobileAttachmentPreview(state: state)
            HStack(spacing: 8) {
                Button {
                    showSources = true
                } label: {
                    Label("Sources \(state.selectedSources.count)", systemImage: "line.3.horizontal.decrease.circle")
                        .font(AtlasStyle.caption.weight(.medium))
                }
                Spacer()
                Toggle("Temporary", isOn: $state.temporary).font(AtlasStyle.caption)
                    .fixedSize(horizontal: true, vertical: false)
            }
            HStack(alignment: .bottom, spacing: 8) {
                MobileAttachmentControls(state: state)
                TextField("Ask Atlas…", text: $state.draft, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.plain)
                    .font(AtlasStyle.lead)
                    .foregroundStyle(AtlasStyle.text)
                    // NA-13: Return sends and Shift+Return starts a new line, as on the Mac Ask field.
                    .onKeyPress(keys: [.return]) { press in
                        if press.modifiers.contains(.shift) { return .ignored }
                        if state.canSend { Task { await state.send() } }
                        return .handled
                    }
                    .accessibilityLabel("Question")
                Button {
                    voice.toggle(state: state)
                } label: {
                    Image(systemName: voice.listening ? "mic.fill" : "mic")
                        .font(.title2)
                        .frame(minWidth: 44, minHeight: 44)
                }
                .accessibilityLabel(voice.listening ? "Stop voice input" : "Voice input")
                .disabled(state.isSubmitting)
                Button {
                    Task { await state.send() }
                } label: {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.system(size: 34))
                }
                .frame(minWidth: 44, minHeight: 44)
                .accessibilityLabel("Send question")
                .disabled(!state.canSend)
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 10)
        .background(AtlasStyle.canvas)
        .overlay(alignment: .top) { HairlineRule() }
        .sheet(isPresented: $showSources) { sourceSheet }
    }

    private var sourceSheet: some View {
        NavigationStack {
            CanvasPage {
                VStack(alignment: .leading, spacing: 28) {
                    ScreenHeader(title: "Sources for this question")
                    MobileGroup("Sources") {
                        if state.allowedSources.isEmpty {
                            PlainRow(text: "No qualified source permission was supplied for this device.")
                        }
                        ForEach(state.allowedSources, id: \.self) { source in
                            VStack(alignment: .leading, spacing: 0) {
                                HairlineRule()
                                Toggle(isOn: Binding(
                                    get: { state.selectedSources.contains(source) },
                                    set: { state.changeSource(source, include: $0) }
                                )) {
                                    Text(DomainLoaders.words(source)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                }
                                .padding(.vertical, 10)
                            }
                        }
                    }
                    Text("Choose only the sources for this question. The Core checks their current grants and device ceiling again when you send.")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
            }
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showSources = false } } }
        }
    }
}

/// Chat on the phone, as the Mac chat column (native/macos ChatScreen.swift): the owner's questions and Atlas's replies
/// in one column, with the Ask field fixed at the bottom. Home keeps the greeting and the Ask field.
@MainActor
struct MobileChatView: View {
    @ObservedObject var state: MobileState
    @State private var showCitation = false

    var body: some View {
        VStack(spacing: 0) {
            ScreenHeader(title: "Chat")
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 20).padding(.top, 8)
            LinkStatusView(state: state).padding(.horizontal, 20).padding(.top, 8)
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 28) {
                        if state.currentTurns.isEmpty {
                            QuietLine(text: "Ask Atlas a question to begin.")
                        }
                        ForEach(Array(state.currentTurns)) { turn in
                            MobileTurnView(turn: turn, state: state) { index in
                                showCitation = true
                                Task { await state.openCitation(turn.id, index: index) }
                            }
                            .id(turn.id)
                        }
                        Color.clear.frame(height: 1).id("chat-bottom")
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                    .padding(20)
                    .frame(maxWidth: .infinity)
                }
                .onChange(of: state.turns.count) { _, _ in
                    withAnimation { proxy.scrollTo("chat-bottom", anchor: .bottom) }
                }
                .onChange(of: state.turns.last?.draftSeq ?? 0) { _, _ in
                    withAnimation { proxy.scrollTo("chat-bottom", anchor: .bottom) }
                }
            }
            MobileComposer(state: state)
        }
        .background(AtlasStyle.canvas.ignoresSafeArea())
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("New chat", systemImage: "square.and.pencil") { state.newChat() }
                    .labelStyle(.iconOnly)
                    .disabled(state.unresolvedTurn != nil || state.isSubmitting)
            }
        }
        .sheet(isPresented: $showCitation, onDismiss: { state.clearCitation() }) { citationSheet }
    }

    private var citationSheet: some View {
        NavigationStack {
            CanvasPage {
                VStack(alignment: .leading, spacing: 28) {
                    ScreenHeader(title: "Source evidence")
                    if let text = state.citationText {
                        Text(text).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text).textSelection(.enabled)
                    } else {
                        QuietLine(text: state.citationNotice ?? "No current source is open.")
                    }
                }
            }
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showCitation = false } } }
        }
    }
}

/// NA-61 voice input: on-device-or-server speech recognition into the Ask field, started and stopped by one icon button.
/// Audio is captured only while the user has tapped the button; nothing is stored or sent except the text in the draft.
@MainActor
final class MobileVoiceInput: ObservableObject {
    @Published private(set) var listening = false
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?

    func toggle(state: MobileState) {
        if listening { stop(); return }
        SFSpeechRecognizer.requestAuthorization { status in
            Task { @MainActor in
                guard status == .authorized else {
                    state.attachmentNotice = "Speech recognition is not allowed. Enable it in Settings to use voice input."
                    return
                }
                AVAudioApplication.requestRecordPermission { granted in
                    Task { @MainActor in
                        guard granted else {
                            state.attachmentNotice = "Microphone access is not allowed. Enable it in Settings to use voice input."
                            return
                        }
                        self.start(state: state)
                    }
                }
            }
        }
    }

    private func start(state: MobileState) {
        guard let recognizer = SFSpeechRecognizer(), recognizer.isAvailable else {
            state.attachmentNotice = "Voice input is not available right now."
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)
            let request = SFSpeechAudioBufferRecognitionRequest()
            request.shouldReportPartialResults = true
            let input = engine.inputNode
            input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0)) { buffer, _ in
                request.append(buffer)
            }
            engine.prepare()
            try engine.start()
            self.request = request
            listening = true
            task = recognizer.recognitionTask(with: request) { result, error in
                Task { @MainActor in
                    if let result { state.draft = result.bestTranscription.formattedString }
                    if error != nil || result?.isFinal == true { self.stop() }
                }
            }
        } catch {
            stop()
            state.attachmentNotice = "Voice input could not start."
        }
    }

    func stop() {
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        task?.cancel()
        request = nil
        task = nil
        listening = false
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }
}

@MainActor
struct MobileTurnView: View {
    let turn: MobileTurn
    @ObservedObject var state: MobileState
    let openCitation: (Int) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            // NA-51, NA-76: the question is plain text on the canvas, not a bubble.
            Text(turn.question).font(AtlasStyle.body.weight(.semibold)).foregroundStyle(AtlasStyle.text).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            if state.isAuthorized, let answer = turn.answer {
                MobileAnswerView(answer: answer, openCitation: openCitation)
                // NA-32: the final state stays under the answer, as on the Mac.
                if let task = turn.task, task.state.terminal {
                    Text(task.state.lifecycleLabel)
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        .accessibilityLabel("Final state: \(task.state.lifecycleLabel)")
                }
            } else if state.isAuthorized, let draft = turn.draft, !draft.isEmpty {
                // Streamed text is the answer as it is written: the same text, growing in place.
                Text(draft).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if !turn.draftClosed {
                    Text("Writing").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        .accessibilityLabel("Status: Writing")
                }
            } else if let task = turn.task {
                Label("Last observed: " + task.state.lifecycleLabel, systemImage: task.state == .completed ? "checkmark.circle" : "clock")
                    .font(AtlasStyle.body.weight(.medium))
                if !state.isAuthorized { Text("Current state unavailable.").font(AtlasStyle.caption) }
                if state.isAuthorized, task.cancelRequested { Text("Stop requested; waiting for the Core.").font(AtlasStyle.caption) }
                if state.isAuthorized, let step = task.nextStep { Text(step).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted) }
            } else if turn.abandoned {
                EmptyView()
            } else {
                Label("Request not yet confirmed", systemImage: "clock")
                    .font(AtlasStyle.body)
            }
            if let issue = turn.issue {
                Text(issue).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            HStack(spacing: 16) {
                if turn.taskID != nil {
                    Button("Refresh") { Task { await state.refreshTask(turn.id) } }
                        .disabled(!state.isAuthorized || state.isSubmitting)
                }
                if turn.pending, turn.taskID != nil {
                    Button("Stop", role: .destructive) { Task { await state.stop(turn.id) } }
                        .disabled(!state.isAuthorized || state.isSubmitting)
                }
                if turn.taskID == nil, !state.isSubmitting, !turn.abandoned {
                    Button("Retry same request") { Task { await state.retryUnconfirmed(turn.id) } }
                        .disabled(!state.isAuthorized)
                    Button("Leave unconfirmed") { state.leaveUnconfirmed(turn.id) }
                }
            }
            .font(AtlasStyle.body)
        }
        .accessibilityElement(children: .contain)
    }
}

@MainActor
struct MobileAnswerView: View {
    let answer: AnswerEnvelope
    let openCitation: ((Int) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Atlas", systemImage: "sparkle")
                .font(AtlasStyle.caption.weight(.semibold)).foregroundStyle(AtlasStyle.muted)
            Text(answer.answer).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            // The Core checks the answer after it is written; a failed check gets one short line under it.
            if !answer.verification.citationFailures.isEmpty || answer.verification.status == "unverified" {
                Text("Correction: a check did not pass on this answer.")
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            if !answer.limitations.isEmpty {
                DisclosureGroup("Limitations") {
                    ForEach(Array(answer.limitations.enumerated()), id: \.offset) { _, value in
                        Text(value).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                    }
                }.font(AtlasStyle.body)
            }
            if !answer.citations.isEmpty {
                DisclosureGroup("Sources (\(answer.citations.count))") {
                    ForEach(Array(answer.citations.enumerated()), id: \.offset) { index, citation in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(citation.evidence.sourceType.capitalized).font(AtlasStyle.caption.weight(.semibold))
                            if let quote = citation.quote { Text(quote).font(AtlasStyle.caption).textSelection(.enabled) }
                            if let openCitation {
                                Button("Open source evidence") { openCitation(index) }
                                    .font(AtlasStyle.caption.weight(.medium))
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 4)
                    }
                }.font(AtlasStyle.body)
            }
            DisclosureGroup("Details") {
                VStack(alignment: .leading, spacing: 7) {
                    detail("Model", answer.model?.modelId)
                    detail("Role", answer.model?.role)
                    detail("Runtime", answer.model?.runtime)
                    detail("Selection", answer.activity?.modelSelection)
                    detail("Input tokens", answer.activity?.inputTokens.map { String($0) })
                    detail("Output tokens", answer.activity?.outputTokens.map { String($0) })
                    detail("Generation", answer.activity?.generationMs.map { "\($0) ms" })
                    detail("Speed", answer.activity?.tokensPerSecond.map { String(format: "%.1f tokens/s", $0) })
                    detail("Coverage", answer.coverage.state)
                    detail("Searched items", String(answer.coverage.searched))
                    detail("Total items", answer.coverage.total.map { String($0) })
                    detail("As of", answer.coverage.asOf)
                    detail("Verification", answer.verification.status)
                    ForEach(Array(answer.notSearched.enumerated()), id: \.offset) { _, source in
                        detail("Not searched: \(source.sourceType)", source.reasonCode)
                    }
                    ForEach(Array((answer.withheldSources ?? []).enumerated()), id: \.offset) { _, source in
                        detail("Withheld: \(source.sourceType)", source.reasonCode)
                    }
                    Text("Only actual fields returned by the Core are shown. Unreported values are not estimated.")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }.padding(.top, 8)
            }.font(AtlasStyle.body)
        }
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func detail(_ name: String, _ value: String?) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(name).foregroundStyle(AtlasStyle.muted)
            Spacer(minLength: 8)
            Text(value ?? "Unavailable").multilineTextAlignment(.trailing)
        }.font(AtlasStyle.caption)
    }
}
