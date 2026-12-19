import Foundation
import SwiftUI

struct HealthReadingPanel: View {
    let save: ([String: String]) async -> String?
    @State private var identifier = UUID()
    @State private var measure = ""
    @State private var value = ""
    @State private var unit = ""
    @State private var estimated = false
    @State private var observed = Date()
    @State private var saving = false
    @State private var result: String?
    @State private var failed = false

    var body: some View {
        DisclosureGroup("Enter a health reading") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Record a measurement you already have. Atlas keeps the value and units as entered; it does not interpret it as medical advice.")
                    .font(TextStyle.caption)
                VStack {
                    TextField("Measure (e.g. body weight)", text: $measure)
                    TextField("Value (use a decimal point)", text: $value)
                    TextField("Unit (e.g. kg)", text: $unit)
                    DatePicker("Measured at", selection: $observed, in: ...Date())
                    Toggle("Estimated rather than measured", isOn: $estimated)
                }.disabled(saving)
                Button("Save reading") { submit() }
                    .disabled(saving || blank(measure) || blank(value) || blank(unit))
                if let result { StateNotice(text: result, style: failed ? .warning : .info) }
            }
        }
        .onChange(of: measure) { changed() }
        .onChange(of: value) { changed() }
        .onChange(of: unit) { changed() }
        .onChange(of: observed) { changed() }
        .onChange(of: estimated) { changed() }
    }

    private func blank(_ value: String) -> Bool { value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private func changed() { if !saving { identifier = UUID(); result = nil } }

    private func submit() {
        guard !saving else { return }
        saving = true
        let reading = ["id": "owner-" + identifier.uuidString.lowercased(), "measure": measure,
                       "value": value.trimmingCharacters(in: .whitespacesAndNewlines), "unit": unit,
                       "observed_at": ISO8601DateFormatter().string(from: observed), "basis": estimated ? "estimated" : "measured"]
        Task {
            let error = await save(reading)
            failed = error != nil
            if !failed {
                identifier = UUID()
                measure = ""; value = ""; unit = ""
            }
            result = error ?? "Saved on this Mac."
            saving = false
        }
    }
}
