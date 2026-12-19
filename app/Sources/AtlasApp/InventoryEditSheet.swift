import AtlasKit
import SwiftUI

struct InventoryEditSheet: View {
    let domain: OwnDomain
    let record: OwnRecord
    let projects: [OwnRecord]
    let save: (OwnRecord, RecordDraft) async -> String?
    @Environment(\.dismiss) private var dismiss
    @State private var draft: RecordDraft
    @State private var saving = false
    @State private var notice: String?

    init(domain: OwnDomain, record: OwnRecord, projects: [OwnRecord], save: @escaping (OwnRecord, RecordDraft) async -> String?) {
        self.domain = domain
        self.record = record
        self.projects = projects
        self.save = save
        let initial: RecordDraft
        switch domain {
        case .admin: initial = RecordDraft(admin: record)
        case .projects: initial = RecordDraft(project: record)
        case .commitments: initial = RecordDraft(commitment: record)
        case .groceries: initial = RecordDraft(grocery: record)
        default: initial = RecordDraft(inventory: record)
        }
        _draft = State(initialValue: initial)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            Text("Edit \(domain.title.lowercased())").font(TextStyle.title).accessibilityAddTraits(.isHeader)
            TextField("Item name", text: $draft.title)
            if domain == .admin {
                AdminRecordFields(draft: $draft, editing: true)
            } else if domain == .projects {
                ProjectRecordFields(draft: $draft, candidates: projects.filter { $0.id != record.id }, allowsCompletion: true)
            } else if domain == .commitments {
                CommitmentFields(draft: $draft, editing: true)
            } else if domain == .groceries {
                TextField("Quantity (optional)", text: $draft.groceryQuantity)
                TextField("Note (optional)", text: $draft.text)
            } else {
                TextField("Category", text: $draft.category)
                TextField("Where it is", text: $draft.location)
                TextField("Warranty ends (YYYY-MM-DD)", text: $draft.warrantyUntil)
                TextField("Return by (YYYY-MM-DD)", text: $draft.returnBy)
                Picker("Ownership", selection: $draft.ownership) {
                    ForEach(InventoryOwnership.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                DisclosureGroup("Repair details (only on this Mac)") {
                    Picker("Repair status", selection: $draft.repair) {
                        ForEach(InventoryRepair.allCases, id: \.self) { Text($0.title).tag($0) }
                    }
                    TextField("Follow-up date (YYYY-MM-DD)", text: $draft.repairDue)
                    TextField("Repair notes or reference", text: $draft.repairNote)
                }
                DisclosureGroup("Receipt and serial references") {
                    TextField("Receipt reference or filename", text: $draft.receiptReference)
                    TextField("Serial reference", text: $draft.serialReference)
                }
                TextField("Notes", text: $draft.text)
            }
            if let notice { StateNotice(text: notice, style: .warning) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).disabled(saving)
                Spacer()
                Button("Save") {
                    saving = true
                    notice = nil
                    Task {
                        defer { saving = false }
                        if let failure = await save(record, draft) { notice = failure }
                        else { dismiss() }
                    }
                }.keyboardShortcut(.defaultAction).disabled(saving || draft.problem() != nil)
            }
        }
        .padding(Space.xl).frame(minWidth: 420)
        .interactiveDismissDisabled(saving)
    }
}
