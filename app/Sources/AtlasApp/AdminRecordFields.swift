import AtlasKit
import SwiftUI

struct AdminRecordFields: View {
    @Binding var draft: RecordDraft
    let editing: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Save your own notes and deadlines from an official letter. Atlas won’t send or file this draft.")
                .font(TextStyle.caption)
            TextField("Issuer", text: $draft.issuer)
            TextField("Reference", text: $draft.reference)
            TextField("Due date (YYYY-MM-DD)", text: $draft.dueOn)
            TextField("What the letter says", text: $draft.text, axis: .vertical)
            TextField("Evidence to gather", text: $draft.evidenceNotes, axis: .vertical)
            TextField("Draft response", text: $draft.responseDraft, axis: .vertical)
            if editing { Toggle("Resolved", isOn: $draft.resolved) }
        }
        .textFieldStyle(.roundedBorder)
    }
}
