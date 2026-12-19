import AtlasKit
import SwiftUI

struct TripPreparationView: View {
    @ObservedObject var model: AppModel
    let trip: OwnRecord
    @State private var saving = false
    @State private var message: String?
    @State private var showsOfflinePlan = false

    var body: some View {
        let checked = TripPreparation.allCases.filter { $0.isChecked(in: trip) }.count
        DisclosureGroup("Preparation: \(checked) of \(TripPreparation.allCases.count) reviewed") {
            Text("Your local checklist. Atlas does not verify bookings or entry rules here.")
                .font(.caption)
            ForEach(TripPreparation.allCases, id: \.rawValue) { item in
                let done = item.isChecked(in: trip)
                Button {
                    guard !saving else { return }
                    saving = true
                    message = nil
                    Task {
                        message = await model.togglePreparation(item, for: trip)
                        saving = false
                    }
                } label: {
                    Label(item.label, systemImage: done ? "checkmark.square" : "square")
                }
                .buttonStyle(.borderless)
                .accessibilityValue(Text(done ? "Reviewed" : "Not reviewed"))
                .disabled(saving)
            }
            Button("Preview an offline copy…") { showsOfflinePlan = true }
            if let message { Text(message).font(.caption).foregroundStyle(.secondary) }
        }
        .sheet(isPresented: $showsOfflinePlan) { OfflineTripSummarySheet(trip: trip).id(trip.version).atlasForegroundPrivacy(always: true) }
    }
}
