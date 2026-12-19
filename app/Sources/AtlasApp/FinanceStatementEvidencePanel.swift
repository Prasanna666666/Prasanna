import AtlasKit
import SwiftUI

struct FinanceStatementEvidencePanel: View {
    let rows: [FinanceView.StatementLine]

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Amounts on your statements").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text("These are dated figures recorded on your statements, not your current bank balance. Only the latest 24 statements are shown.").font(.caption)
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                DisclosureGroup {
                    Text(row.explanation).font(.caption)
                    if let id = row.statementID { Text("Statement reference: \(id)").textSelection(.enabled) }
                    if row.contributorCount > 0 {
                        Text("Recorded expenses and income used: \(row.contributorCount).")
                        if row.transactionIDs.count < row.contributorCount {
                            Text("Showing the oldest \(row.transactionIDs.count) references. Use the monthly record view for more.").font(.caption)
                        }
                        Text(row.transactionIDs.joined(separator: ", ")).font(.caption).textSelection(.enabled)
                    }
                } label: {
                    LabeledContent(row.label, value: row.statedClosing)
                }
            }
        }
    }
}
