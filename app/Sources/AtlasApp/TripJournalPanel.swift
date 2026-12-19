import AtlasKit
import SwiftUI

struct TripJournalPanel: View {
    let trip: OwnRecord
    let write: (TripJournal, OwnRecord) async -> String?
    @State private var draft: TripJournal
    @State private var busy = false
    @State private var message: String?

    init(trip: OwnRecord, write: @escaping (TripJournal, OwnRecord) async -> String?) {
        self.trip = trip
        self.write = write
        _draft = State(initialValue: TripJournal(record: trip))
    }

    var body: some View {
        DisclosureGroup("Trip journal · " + JourneyStatus.of(trip).title) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Record where you went and what you attended. This changes only your Atlas record, not a reservation.")
                    .font(TextStyle.caption)
                Picker("Trip status", selection: $draft.status) {
                    ForEach(JourneyStatus.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                TextField("Places visited, one per line", text: $draft.places, axis: .vertical).lineLimit(2...5)
                TextField("Events attended, one per line", text: $draft.events, axis: .vertical).lineLimit(2...5)
                Button("Save trip journal") {
                    let entry = draft
                    busy = true
                    Task {
                        message = await write(entry, trip)
                        busy = false
                    }
                }.disabled(draft == TripJournal(record: trip) || draft.editPayload(for: trip) == nil)
                if let message { StateNotice(text: message, style: .warning) }
            }.disabled(busy)
        }
    }
}
