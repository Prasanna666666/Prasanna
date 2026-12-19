import AppKit
import AtlasKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

struct IngredientCheckPanel: View {
    let read: (String, [String]) async throws -> IngredientCheck
    @State private var label = ""
    @AppStorage("atlas.ingredients.remember") private var rememberExclusions = false
    @AppStorage("atlas.ingredients.saved-exclusions") private var savedExclusions = ""
    @State private var exclusions: Set<IngredientCheck.Preference> = []
    @State private var request: UUID?
    @State private var result: IngredientCheck?
    @State private var failed = false
    @State private var choosingPhoto = false
    @State private var photoRequest: UUID?
    @State private var photoNotice: String?
    @State private var speech = SystemSpeech()
    @State private var voice: VoiceSession?
    @State private var voiceState: VoiceState = .idle

    private var dictating: Bool { voiceState == .asking || voiceState.isListening || voiceState.needsReview }


    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Check an ingredient label").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text("Paste a label or read text from a photo, then choose what you avoid. Atlas checks a limited list of words in English, Dutch, French, Hindi, Japanese, German, Spanish and Italian. It doesn’t save the label.")
                .font(TextStyle.caption)
            TextField("Ingredient label", text: $label, axis: .vertical)
                .textFieldStyle(.roundedBorder)
                .lineLimit(3...6)
                .disabled(dictating)
                .onChange(of: label) { photoRequest = nil; reset() }
            Button("Choose vegetarian exclusions (eggs, fish and meat)") {
                exclusions = [.eggs, .fish, .meat]
                saveExclusionsIfEnabled()
                reset()
            }
            Toggle("Remember these exclusions on this Mac", isOn: $rememberExclusions)
                .onChange(of: rememberExclusions) { saveExclusionsIfEnabled() }
            ForEach(IngredientCheck.Preference.allCases, id: \.self) { item in
                Toggle("Flag \(item.title.lowercased())", isOn: toggle(item))
            }
            if case .reviewing(let transcript) = voiceState {
                VoiceTranscriptReview(text: transcript, accept: { voice?.acceptReview($0) }, discard: { voice?.cancel() })
                    .id(transcript)
            }
            HStack {
                Button("Choose label photo…") { choosingPhoto = true }.disabled(dictating)
                if speech.availability.isAvailable {
                    Button(voiceState.isListening ? "Stop dictating" : "Dictate label") { dictate() }
                        .disabled(voiceState == .asking || voiceState.needsReview || photoRequest != nil)
                }
                Button("Check label text") { inspect() }
                    .disabled(dictating || photoRequest != nil || request != nil || exclusions.isEmpty || label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || label.unicodeScalars.count > 2_000)
                if !label.isEmpty || photoRequest != nil || dictating {
                    Button("Clear") { clear() }
                }
            }
            if label.unicodeScalars.count > 2_000 { Text("Use no more than 2,000 characters.") }
            if case .failed(let reason) = voiceState { Text(reason).font(TextStyle.caption) }
            if photoRequest != nil { ProgressView("Reading the photo on this Mac…") }
            if let photoNotice { Text(photoNotice).font(TextStyle.caption) }
            if request != nil { ProgressView("Checking words…") }
            if failed { StateNotice(text: "The label check is unavailable. Try again after reconnecting to Atlas.", style: .warning) }
            if let result { report(result) }
        }
        .fileImporter(isPresented: $choosingPhoto, allowedContentTypes: [.jpeg, .png, .heic]) { selected in
            if case .success(let url) = selected { recognise(url) }
        }
        .onAppear {
            if rememberExclusions { exclusions = Set(savedExclusions.split(separator: ",").compactMap { IngredientCheck.Preference(rawValue: String($0)) }) }
        }
        .onDisappear { clear() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) { _ in
            if voiceState != .asking { voice?.cancel() }
        }
    }

    private func toggle(_ item: IngredientCheck.Preference) -> Binding<Bool> {
        Binding(get: { exclusions.contains(item) }, set: { enabled in
            if enabled { exclusions.insert(item) } else { exclusions.remove(item) }
            saveExclusionsIfEnabled()
            reset()
        })
    }

    private func saveExclusionsIfEnabled() {
        savedExclusions = rememberExclusions ? exclusions.map(\.rawValue).sorted().joined(separator: ",") : ""
    }

    private func reset() { request = nil; result = nil; failed = false }

    private func clear() {
        voice?.cancel()
        voice?.onChange = nil
        voice = nil
        voiceState = .idle
        label = ""; photoRequest = nil; photoNotice = nil; reset()
    }

    private func dictate() {
        if let voice { voice.toggle(); return }
        let session = VoiceSession(input: speech, draft: { label }, setDraft: { label = $0 })
        session.onChange = { voiceState = $0 }
        voice = session
        session.toggle()
    }

    private func recognise(_ url: URL) {
        let token = UUID(), previous = label
        photoRequest = token
        photoNotice = nil
        reset()
        Task {
            do {
                let found = try await Task.detached(priority: .userInitiated) { try IngredientPhoto.scan(url) }.value
                guard photoRequest == token else { return }
                photoRequest = nil
                guard label == previous else { return }
                label = found.text
                let review = found.reviewLineNumbers.map(String.init).joined(separator: ", ")
                photoNotice = review.isEmpty
                    ? "Check this transcription against the photo before using it. Photos can miss words."
                    : "Check the transcription, especially unclear lines " + review + ". If they’re hard to read, try a clearer photo."
            } catch {
                guard photoRequest == token else { return }
                photoRequest = nil
                photoNotice = "Couldn’t read this photo. Try a clear, cropped JPG, PNG or HEIC under 10 MiB."
            }
        }
    }

    private func inspect() {
        let token = UUID(), text = label, categories = exclusions.map(\.rawValue).sorted()
        result = nil; failed = false; request = token
        Task {
            do {
                let found = try await read(text, categories)
                guard request == token else { return }
                result = found
                request = nil
            } catch {
                guard request == token else { return }
                failed = true
                request = nil
            }
        }
    }

    @ViewBuilder private func report(_ outcome: IngredientCheck) -> some View {
        switch outcome.state {
        case .reviewMatches:
            Text("These words appeared. Check whether the label lists an ingredient, an advisory or an exclusion.")
            ForEach(outcome.matches, id: \.category) { match in
                LabeledContent(match.category.title, value: match.terms.joined(separator: ", "))
            }
        case .noSupportedMatch:
            Text("No supported terms matched. That doesn’t confirm this food fits your preferences.")
        }
        Text("Not an allergen or suitability check. Read the original label.").font(TextStyle.caption)
    }
}
