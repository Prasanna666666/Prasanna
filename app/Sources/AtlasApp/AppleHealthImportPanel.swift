import AtlasKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

struct AppleHealthImportPanel: View {
    let importExport: (URL, String, String) async throws -> AppleHealthImportReceipt
    @State private var choosing = false
    @State private var running = false
    @State private var first = Calendar.current.date(byAdding: .month, value: -1, to: .now) ?? .now
    @State private var last = Date.now
    @State private var outcome: String?
    @State private var failed = false

    var body: some View {
        DisclosureGroup("Import from Apple Health") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Export your data in Apple Health and choose its ZIP or XML here. Atlas reads body weight, heart rate, resting heart rate and blood glucose only. Nothing is uploaded or changed in the original file.")
                    .font(TextStyle.caption)
                DatePicker("From", selection: $first, in: ...last, displayedComponents: .date)
                DatePicker("Through", selection: $last, in: first...Date.now, displayedComponents: .date)
                Button("Choose file and import…") { choosing = true }.disabled(running)
                if let outcome { StateNotice(text: outcome, style: failed ? .warning : .info) }
            }
            .disabled(running)
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.zip, .xml]) { result in
            if case .success(let url) = result { submit(url) }
        }
    }

    private func submit(_ url: URL) {
        guard !running else { return }
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        let from = formatter.string(from: first)
        let through = formatter.string(from: last)
        running = true
        outcome = nil
        Task {
            defer { running = false }
            do {
                let receipt = try await importExport(url, from, through)
                let omitted = receipt.omitted
                let base = "Imported \(receipt.imported) readings. \(receipt.duplicates) were already saved or repeated in the file."
                failed = omitted.unreadable > 0
                outcome = receipt.skipped == 0 ? base : base + " Not imported: \(omitted.outsidePeriod) outside your dates, \(omitted.unsupported) unsupported items, and \(omitted.unreadable) with an unreadable date, value or unit."
            } catch AtlasError.core("conflict") {
                failed = true
                outcome = "Atlas didn’t import any readings. Choose a fresh export if the file changed, or try a shorter date range."
            } catch AtlasError.core("source_denied") {
                failed = true
                outcome = "Health access is no longer available. Review it in Settings before importing again."
            } catch AtlasError.core("invalid_request") {
                failed = true
                outcome = "Atlas didn’t import any readings. Check the file and try selecting a shorter date range (up to one year)."
            } catch {
                failed = true
                outcome = "Atlas couldn’t confirm the import. Importing the same file again won’t duplicate readings."
            }
        }
    }
}
