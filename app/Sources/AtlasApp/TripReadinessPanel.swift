import AtlasKit
import SwiftUI

struct TripReadinessPanel: View {
    let records: [OwnRecord]
    let otherPages: Bool
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var showAll = false

    var body: some View {
        if scenePhase == .active {
            TimelineView(.periodic(from: .now, by: 60)) { context in
                let upcoming = TripReadiness.upcoming(records, now: context.date)
                if !upcoming.isEmpty || otherPages {
                    DisclosureGroup("Upcoming trip preparation on this page", isExpanded: $expanded) {
                        Text("From your saved plans only. Checks overlap only between fully dated saved plans. Atlas does not verify a booking or entry rules.")
                            .font(.caption)
                        if otherPages { Text("Dates and overlaps are compared only within this page. Other saved plans may also overlap.").font(.caption) }
                        if upcoming.isEmpty { Text("No upcoming dated plans on this page.").font(.caption) }
                        ForEach(upcoming.prefix(showAll ? upcoming.count : 3)) { trip in
                            VStack(alignment: .leading, spacing: Space.xs) {
                                Text(trip.title).font(.headline)
                                Text(trip.departureLabel).font(.caption)
                                if trip.remaining.isEmpty {
                                    Text("All preparation items marked reviewed")
                                } else {
                                    Text("To review: " + trip.remaining.joined(separator: ", "))
                                }
                                let overlaps = TripReadiness.overlaps(for: trip.id, among: records)
                                if !overlaps.isEmpty {
                                    DisclosureGroup("Saved dates overlap with \(overlaps.count) plans on this page") {
                                        ForEach(overlaps) { other in
                                            Text("\(other.title): \(other.departureLabel) to \(other.endLabel)").font(.caption)
                                        }
                                    }
                                }
                                Text(trip.packingCount == 0 ? "No packing list entered" : "\(trip.unpacked) of \(trip.packingCount) items not marked packed")
                                    .font(.caption)
                            }
                        }
                        if upcoming.count > 3 {
                            Button(showAll ? "Show next three" : "Show all \(upcoming.count) on this page") { showAll.toggle() }
                        }
                    }
                }
            }
        }
    }
}
