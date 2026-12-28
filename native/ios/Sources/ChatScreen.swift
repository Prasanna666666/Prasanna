import SwiftUI
import Foundation
import UIKit
import AVFoundation
import Speech
import AtlasMacClient

/// Chat, the phone's Chat tab: the conversation, with the field fixed at the bottom. An empty chat shows only the greeting; the field is the
/// invitation. The model is chosen by the Core for each question; there is no row, chip or canned prompt about it here.
@MainActor
struct MobileHomeView: View {
    @ObservedObject var state: MobileState
    @State private var showCitation = false

    var body: some View {
        VStack(spacing: 0) {
            LinkStatusView(state: state).padding(.horizontal, 20).padding(.top, 8)
            if state.currentTurns.isEmpty { greeting } else { conversation }
            MobileComposer(state: state)
        }
        .background(AtlasStyle.canvas.ignoresSafeArea())
        .animation(.spring(duration: 0.4), value: state.currentTurns.isEmpty)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("New chat", systemImage: "square.and.pencil") { state.newChat() }
                    .labelStyle(.iconOnly)
                    .disabled(state.currentTurns.isEmpty || state.unresolvedTurn != nil || state.isSubmitting)
            }
        }
        .sheet(isPresented: $showCitation, onDismiss: { state.clearCitation() }) { citationSheet }
    }

    private var greeting: some View {
        VStack(spacing: 22) {
            Spacer()
            Image(systemName: "a.circle.fill").font(.system(size: 58)).foregroundStyle(AtlasStyle.accent).accessibilityHidden(true)
            Text(MobileTodayView.greeting).font(.system(size: 32, weight: .bold)).accessibilityAddTraits(.isHeader)
            if state.isFirstRun {
                Button("Allow Atlas to read your records") { Task { await state.allowDefaultSources() } }
                    .buttonStyle(.borderedProminent).controlSize(.large).tint(AtlasStyle.accent).disabled(!state.isAuthorized)
                if let notice = state.firstRunNotice { QuietLine(text: notice) }
            }
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity).padding(24)
        .contentShape(Rectangle())
    }

    private var conversation: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 28) {
                ForEach(Array(state.currentTurns)) { turn in
                    MobileTurnView(turn: turn, state: state) { index in
                        showCitation = true
                        Task { await state.openCitation(turn.id, index: index) }
                    }
                }
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
            .padding(20)
            .frame(maxWidth: .infinity)
        }
        .defaultScrollAnchor(.bottom)  // follows the answer as it is written
        .scrollDismissesKeyboard(.interactively)
    }

    private var citationSheet: some View {
        NavigationStack {
            CanvasPage {
                if let text = state.citationText {
                    Text(text).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text).textSelection(.enabled)
                } else {
                    QuietLine(text: state.citationNotice ?? "Opening…")
                }
            }
            .navigationTitle("Source").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showCitation = false } } }
        }
    }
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
            HStack(alignment: .bottom, spacing: 8) {
                MobileAttachmentControls(state: state)
                Menu {  // what a question may use, out of the way until it is wanted
                    if let internet = state.internetForAnswers {
                        Toggle("Internet", isOn: Binding(get: { internet }, set: { on in Task { await state.setInternetForAnswers(on) } }))
                    }
                    Toggle("Temporary chat", isOn: $state.temporary)
                    Button("Sources", systemImage: "square.stack") { showSources = true }
                } label: {
                    Image(systemName: "slider.horizontal.3").font(.title3).frame(minWidth: 40, minHeight: 44)
                }
                .accessibilityLabel("Chat options")
                TextField("Ask Atlas", text: $state.draft, axis: .vertical)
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
                if let running = state.currentTurns.last(where: { $0.pending && $0.taskID != nil }) {
                    Button { Task { await state.stop(running.id) } } label: {
                        Image(systemName: "stop.circle.fill").font(.system(size: 34))
                    }
                    .frame(minWidth: 44, minHeight: 44)
                    .accessibilityLabel("Stop")
                    .disabled(!state.isAuthorized || state.isSubmitting)
                } else {
                    Button { Task { await state.send() } } label: {
                        Image(systemName: "arrow.up.circle.fill").font(.system(size: 34))
                    }
                    .frame(minWidth: 44, minHeight: 44)
                    .accessibilityLabel("Send question")
                    .disabled(!state.canSend)
                }
            }
        }
        .modifier(ComposerSurface())
        .padding(.horizontal, 14).padding(.bottom, 10)
        .task { await state.loadInternetForAnswers() }
        .sheet(isPresented: $showSources) { sourceSheet }
    }

    private var sourceSheet: some View {
        NavigationStack {
            CanvasPage {
                VStack(alignment: .leading, spacing: 28) {
                    ScreenHeader(title: "Sources for this question")
                    MobileGroup("Sources") {
                        if state.allowedSources.isEmpty {
                            PlainRow(text: "No source is allowed for this device yet.")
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
                }
            }
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showSources = false } } }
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
            // Transcribe on the phone when this language supports it; audio is not sent to a server then.
            request.requiresOnDeviceRecognition = recognizer.supportsOnDeviceRecognition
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
                    let final = result?.isFinal == true
                    if error != nil || final { self.stop() }
                    // The finished transcript is sent as a normal question, through the same gate as the Send button.
                    if final, state.canSend { await state.send() }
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

/// One question and its answer, drawn as on the Mac and the website (AtlasMacClient/PageDesign.swift).
@MainActor
struct MobileTurnView: View {
    let turn: MobileTurn
    @ObservedObject var state: MobileState
    let openCitation: (Int) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            AskBubble(turn.question)
            if state.isAuthorized {
                ReplyView(text: words, work: turn.work, working: turn.pending && turn.answer == nil, sources: turn.answer.map { ReplySource.of($0) } ?? [],
                          openSource: openCitation)
            } else {
                QuietLine(text: "Your Mac is not connected.")
            }
            if let issue = turn.issue { QuietLine(text: issue) }
            if turn.taskID == nil, !state.isSubmitting, !turn.abandoned {
                HStack(spacing: 18) {
                    Button("Try again") { Task { await state.retryUnconfirmed(turn.id) } }.disabled(!state.isAuthorized)
                    Button("Leave it") { state.leaveUnconfirmed(turn.id) }.foregroundStyle(AtlasStyle.muted)
                }
                .buttonStyle(.plain).font(AtlasStyle.body.weight(.medium)).foregroundStyle(AtlasStyle.accent)
            }
        }
    }

    private var words: String {
        if let answer = turn.answer { return answer.answer }
        if let draft = turn.streamed.shown { return draft }
        switch turn.task?.state {
        case .failed: return "I couldn’t finish that. Try again."
        case .cancelled: return "Stopped."
        case .expired: return "That took too long. Try again."
        case .waitingForOwner: return "This needs your decision in Activity."
        default: return ""
        }
    }
}
