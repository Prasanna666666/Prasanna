import AtlasKit
import SwiftUI

struct ApplicationFollowUpPanel: View {
    let records: [OwnRecord]
    let otherPages: Bool
    let open: (OwnRecord) -> Void
    @Environment(\.timeZone) private var zone
    @State private var showAll = false

    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { context in
            let due = ApplicationFollowUps.due(records, now: context.date, zone: zone)
            if !due.isEmpty || otherPages {
                DisclosureGroup("Application follow-ups on this page (\(due.count))") {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        if due.isEmpty { Text("No matching follow-ups on this page.").font(.caption) }
                        if otherPages { Text("Other pages can contain more follow-ups.").font(.caption) }
                        ForEach(due.prefix(showAll ? due.count : 5)) { item in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(item.record.title).fontWeight(.medium)
                                    if let employer = item.record.fields["employer"], !employer.isEmpty { Text(employer).font(.caption) }
                                    Text(label(item)).font(.caption)
                                }
                                Spacer()
                                Button("Edit") { open(item.record) }.accessibilityLabel("Edit application for \(item.record.title)")
                            }
                        }
                        if due.count > 5 {
                            Button(showAll ? "Show first five" : "Show all \(due.count) on this page") { showAll.toggle() }
                        }
                        Text("Based on your saved follow-up dates. Nothing is sent or scheduled.").font(.caption)
                    }
                }
            }
        }
    }

    private func label(_ item: ApplicationFollowUps.Row) -> String {
        switch item.timing {
        case .overdue: return "Past follow-up · " + item.date
        case .today: return "Follow up today · " + item.date
        case .upcoming: return "Upcoming follow-up · " + item.date
        }
    }
}
