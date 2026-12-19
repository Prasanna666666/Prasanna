import AtlasKit
import SwiftUI

struct RecordReconciliationPanel: View {
    let domain: OwnDomain
    let rows: [OwnRecord]
    let otherPages: Bool
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        if scenePhase == .active {
            let groups = RecordReconciliation.inspect(rows, domain: domain)
            if !groups.isEmpty || otherPages {
                DisclosureGroup("Review shared references on this page (\(groups.count))") {
                    Text("These records share a reference and may still be separate. Atlas did not merge or delete anything.").font(.caption)
                    if otherPages { Text("Records on other pages weren’t compared with these records.").font(.caption) }
                    if groups.isEmpty { Text("No shared references found on this page.").font(.caption) }
                    ForEach(groups) { group in
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(group.title).font(.headline)
                            if group.differingFields.isEmpty { Text("The compared fields agree.").font(.caption) }
                            else {
                                let labels = Set(group.differingFields.map { RecordReconciliation.fieldLabel($0, domain: domain) })
                                Text("Different fields: " + labels.sorted().joined(separator: ", ")).font(.caption)
                            }
                            ForEach(group.records) { row in
                                Text(row.title + " · " + row.date + " · version " + String(row.version))
                            }
                        }
                    }
                }
            }
        }
    }
}
