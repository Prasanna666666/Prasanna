import SwiftUI

struct VoiceTranscriptReview: View {
    @State private var draft: String
    let accept: (String) -> Void
    let discard: () -> Void

    init(text: String, accept: @escaping (String) -> Void, discard: @escaping () -> Void) {
        _draft = State(initialValue: text)
        self.accept = accept
        self.discard = discard
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Check what Atlas heard before adding it. Nothing has been sent.")
            TextField("Dictation to review", text: $draft, axis: .vertical)
            HStack {
                Button("Use this text") { accept(draft) }
                    .disabled(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Button("Discard dictation", action: discard)
            }
        }
    }
}
