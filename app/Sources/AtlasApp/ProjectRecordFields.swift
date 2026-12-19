import AtlasKit
import SwiftUI

struct ProjectRecordFields: View {
    @Binding var draft: RecordDraft
    let candidates: [OwnRecord]
    let allowsCompletion: Bool

    var body: some View {
        let application = draft.applicationStage != .project
        VStack(alignment: .leading, spacing: Space.sm) {
            Picker("Type", selection: Binding(
                get: { application },
                set: { draft.applicationStage = $0 ? .saved : .project }
            )) {
                Text("Project").tag(false)
                Text("Job application").tag(true)
            }
            if application {
                TextField("Employer", text: $draft.employer)
                Picker("Application stage", selection: $draft.applicationStage) {
                    ForEach(ApplicationStage.allCases.filter { $0 != .project }, id: \.self) { Text($0.title).tag($0) }
                }
                Text("This is your private tracker. Saving a stage does not contact the employer.").font(.caption)
            }
            TextField("Deliverable", text: $draft.deliverable, axis: .vertical)
            TextField(application ? "Follow-up date (YYYY-MM-DD)" : "Due date (YYYY-MM-DD)", text: $draft.dueOn)
            TextField("Blocker or next action", text: $draft.blocker, axis: .vertical)
            Picker("Prerequisite", selection: $draft.blockedBy) {
                Text("None").tag("")
                if !draft.blockedBy.isEmpty && !candidates.contains(where: { $0.id == draft.blockedBy }) {
                    Text("Unavailable prerequisite").tag(draft.blockedBy)
                }
                ForEach(candidates) { project in Text(project.title).tag(project.id) }
            }
            TextField("Decision", text: $draft.decision, axis: .vertical)
            TextField("Reference to a file or mail subject", text: $draft.reference)
            if allowsCompletion && !application { Toggle("Done", isOn: $draft.resolved) }
        }
        .textFieldStyle(.roundedBorder)
    }
}
