import AtlasKit
import SwiftUI

struct CommitmentFields: View {
    @Binding var draft: RecordDraft
    let editing: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Save only the details you want Atlas to remember. The draft stays here and won’t be sent.")
                .font(TextStyle.caption)
            TextField("Person’s name", text: $draft.person)
            TextField("Date (YYYY-MM-DD, optional)", text: $draft.dueOn)
            TextField("Preferences or details to remember", text: $draft.preferences, axis: .vertical)
            TextField("Unsent message", text: $draft.responseDraft, axis: .vertical)
            Toggle("Prioritise this follow-up in Briefing", isOn: $draft.priorityCommitment)
                .disabled(draft.resolved)
            if draft.priorityCommitment && draft.dueOn.isEmpty {
                Text("Add a date for this to appear in Briefing. Nothing is sent to the person.").font(.caption)
            }
            if editing { Toggle("Done", isOn: $draft.resolved) }
            Button("Start a message draft") {
                let name = draft.person.trimmingCharacters(in: .whitespacesAndNewlines)
                draft.responseDraft = "Hi \(name),\n\n[Add what you’d like to say here.]"
            }
            .disabled(draft.person.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !draft.responseDraft.isEmpty)
        }
        .textFieldStyle(.roundedBorder)
    }
}
