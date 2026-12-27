import SwiftUI
import Foundation
import UIKit
import AVFoundation
import Speech
import AtlasMacClient

/// Home on the phone, as on the Mac: a greeting, the briefing groups, and the one Ask field. Once a question is asked,
/// the conversation replaces the greeting (HomeScreen.swift on the Mac).
@MainActor
struct MobileHomeView: View {
    @ObservedObject var state: MobileState
    @State private var showSources = false
    @State private var showCitation = false
    @State private var briefing: DomainPanel?
    @State private var briefingNotice: String?
    @State private var modelNotice: String?
    @StateObject private var voice = MobileVoiceInput()

    /// The Core's briefing lines in the Mac's order: the first is the lead item, the next three are "For you today".
    private var briefingLines: [String] { (briefing?.blocks ?? []).flatMap { $0.lines } }
    private var digest: [String] { Array(briefingLines.dropFirst().prefix(3)) }

    var body: some View {
        VStack(spacing: 0) {
            LinkStatusView(state: state).padding(.horizontal, 20).padding(.top, 8)
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 28) {
                        if state.currentTurns.isEmpty { homeContent }
                        ForEach(Array(state.currentTurns)) { turn in
                            MobileTurnView(turn: turn, state: state) { index in
                                showCitation = true
                                Task { await state.openCitation(turn.id, index: index) }
                            }
                            .id(turn.id)
                        }
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                    .padding(20)
                    .frame(maxWidth: .infinity)
                    Color.clear.frame(height: 1).id("bottom")
                }
                .refreshable { await loadHome() }
                .onChange(of: state.turns.count) { _, _ in
                    withAnimation { proxy.scrollTo("bottom", anchor: .bottom) }
                }
            }
            composer
        }
        .background(AtlasStyle.canvas.ignoresSafeArea())
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("New chat", systemImage: "square.and.pencil") { state.newChat() }
                    .labelStyle(.iconOnly)
                    .disabled(state.unresolvedTurn != nil || state.isSubmitting)
            }
        }
        .task { await loadHome() }
        .sheet(isPresented: $showSources) { sourceSheet }
        .sheet(isPresented: $showCitation, onDismiss: { state.clearCitation() }) { citationSheet }
    }

    /// NA-20, NA-22, NA-23: the greeting, the Mac's briefing groups, the earlier questions, and one calm line when there is nothing.
    @ViewBuilder private var homeContent: some View {
        ScreenHeader(title: greeting)
        if let lead = briefingLines.first {
            VStack(alignment: .leading, spacing: 0) {
                PlainRow(text: lead)
                HairlineRule()
            }
        }
        if !digest.isEmpty {
            MobileGroup("For you today") {
                ForEach(Array(digest.enumerated()), id: \.offset) { _, line in
                    PlainRow(text: line)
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
        if let briefingNotice {
            QuietLine(text: briefingNotice)
        } else if briefingLines.isEmpty {
            QuietLine(text: "Nothing needs your attention today. Ask Atlas a question to begin.")
        }
        if let modelNotice {
            QuietLine(text: modelNotice)
        }
    }

    private var greeting: String {
        let hour = Calendar.current.component(.hour, from: Date())
        if hour < 12 { return "Good morning" }
        if hour < 18 { return "Good afternoon" }
        return "Good evening"
    }

    /// The briefing and the model state come from the same paired client as the Mac screens; the Core decides what it returns.
    private func loadHome() async {
        let result = await DomainCall.run(state) { try await DomainLoaders.home($0) }
        briefing = result.0
        briefingNotice = result.1
        modelNotice = await loadModelNotice()
    }

    /// NA-74: one plain line when the Core reports no installed model, or when the phone cannot read the model state.
    private func loadModelNotice() async -> String? {
        guard let client = state.nativeClient else { return nil }
        do {
            let choice = try await client.modelChoice()
            return choice.eligible?.isEmpty == true ? "No local model is installed yet." : nil
        } catch {
            return "Model state is not available on this phone."
        }
    }

    private var composer: some View {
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
