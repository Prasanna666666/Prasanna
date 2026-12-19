import AtlasKit
import Foundation
import SwiftUI

struct LocalTimePanel: View {
    let endpoint: String
    let read: (String, String) async throws -> LocalTimePreview
    let apply: (Date, String) -> Void
    @State private var minute = ""
    @State private var zone = ""
    @State private var ticket: UUID?
    @State private var preview: LocalTimePreview?
    @State private var note: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Enter the \(endpoint) time where it happens. Nothing is scheduled from this preview.")
                .font(TextStyle.caption)
            TextField("Local \(endpoint) (YYYY-MM-DDTHH:MM)", text: $minute).onChange(of: minute) { reset() }
            TextField("Time zone (e.g. Europe/Amsterdam)", text: $zone).onChange(of: zone) { reset() }
            Button("Check time") { check() }
                .disabled(ticket != nil || minute.count != 16 || zone.isEmpty || zone.count > 131)
            if ticket != nil { ProgressView("Checking time…") }
            if let preview { choices(preview) }
            if let note { Text(note).font(TextStyle.caption) }
        }
        .onDisappear { reset() }
    }

    private func reset() { ticket = nil; note = nil; preview = nil }

    private func check() {
        let entered = minute, namedZone = zone, id = UUID()
        reset()
        ticket = id
        Task {
            do {
                let found = try await read(entered, namedZone)
                guard ticket == id else { return }
                preview = found
                ticket = nil
            } catch {
                guard ticket == id else { return }
                note = "Couldn’t check that time. Verify the date, time and time-zone name."
                ticket = nil
            }
        }
    }

    @ViewBuilder private func choices(_ value: LocalTimePreview) -> some View {
        Text("\(value.localMinute.replacingOccurrences(of: "T", with: " ")) · \(value.timeZone)")
        switch value.state {
        case .nonexistent:
            Text("That local minute doesn’t exist because the clocks change. Enter a different time.")
        case .ambiguous:
            Text("That local minute happens twice. Choose the intended UTC offset.")
        case .exact: EmptyView()
        }
        ForEach(value.choices) { choice in
            if let instant = choice.instant {
                Button("Use \(choice.offsetLabel) for \(endpoint)") {
                    apply(instant, value.timeZone)
                    note = "Applied \(value.localMinute.replacingOccurrences(of: "T", with: " ")) · \(value.timeZone) · \(choice.offsetLabel). The date picker uses this device’s time zone."
                }
                Text("\(choice.utc) (UTC)").font(TextStyle.caption)
            }
        }
    }
}
