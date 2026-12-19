import AtlasKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

struct HealthCSVPanel: View {
    let importReadings: (URL) async throws -> Int
    @State private var choosing = false
    @State private var selected: URL?
    @State private var confirming = false
    @State private var importing = false
    @State private var outcome: String?
    @State private var failed = false

    var body: some View {
        DisclosureGroup("Import readings from CSV") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Choose a UTF-8 CSV with up to 250 readings and 16 KB. Include this header:")
                    .font(TextStyle.caption)
                Text("observed_at,measure,unit,value,basis").monospaced().textSelection(.enabled)
                Text("Use an ISO 8601 timestamp with an offset, a decimal point, and measured or estimated. Atlas keeps the readings on this Mac and never changes the file.")
                    .font(TextStyle.caption)
                Button("Choose CSV…") { choosing = true }.disabled(importing)
                if let outcome { StateNotice(text: outcome, style: failed ? .warning : .info) }
            }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.commaSeparatedText]) { result in
            guard case .success(let url) = result else { return }
            selected = url
            outcome = nil
            confirming = true
        }
        .confirmationDialog("Import these readings to Health?", isPresented: $confirming) {
            Button("Import readings") { submit() }
            Button("Cancel", role: .cancel) { selected = nil }
        } message: {
            Text("Atlas will copy the readings from the selected file into your encrypted Health records.")
        }
    }

    private func submit() {
        guard let url = selected, !importing else { return }
        selected = nil
        importing = true
        Task {
            defer { importing = false }
            do {
                let count = try await importReadings(url)
                failed = false
                outcome = count == 0 ? "These readings were already imported." : "Imported \(count) new health reading(s). Identical CSV readings were skipped."
            } catch AtlasError.core(let code) where code == "invalid_request" {
                failed = true
                outcome = "Atlas couldn’t import this CSV. Check the header, row limit, timestamps, values and basis. No readings from this attempt were added."
            } catch {
                failed = true
                outcome = "Atlas couldn’t confirm the import. You can try the same file again without duplicating readings."
            }
        }
    }
}
