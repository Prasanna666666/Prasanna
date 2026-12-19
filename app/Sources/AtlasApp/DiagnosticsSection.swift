import AppKit
import AtlasKit
import SwiftUI

struct DiagnosticsSection: View {
    let read: () async throws -> [DiagnosticRow]
    @State private var reading = false
    @State private var rows: [DiagnosticRow] = []
    @State private var unavailable = false
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Check source permissions, disk space and indexing. This shows no files, messages, or questions.").font(TextStyle.caption)
            Button("Run checks") {
                reading = true
                unavailable = false
                copied = false
                rows = []
                Task {
                    defer { reading = false }
                    do { rows = try await read() }
                    catch { unavailable = true }
                }
            }.disabled(reading)
            if !rows.isEmpty {
                Button("Copy diagnostic summary") {
                    let report = rows.map { row in
                        row.detail.isEmpty ? "\(row.title): \(row.state)" : "\(row.title): \(row.state). \(row.detail)"
                    }.joined(separator: "\n")
                    let clipboard = NSPasteboard.general
                    clipboard.clearContents()
                    copied = clipboard.setString(report, forType: .string)
                }
                if copied { Text("Copied.").font(TextStyle.caption) }
            }
            if reading { ProgressView("Running local checks…") }
            if unavailable { StateNotice(text: "Atlas couldn’t run these checks.", style: .warning) }
            ForEach(rows) { row in
                VStack(alignment: .leading, spacing: Space.xs) {
                    LabeledContent(row.title, value: row.state)
                    if !row.detail.isEmpty { Text(row.detail).font(TextStyle.caption) }
                }
            }
        }
    }
}
