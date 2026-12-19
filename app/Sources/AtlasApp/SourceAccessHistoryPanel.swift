import AtlasKit
import SwiftUI

struct SourceAccessHistoryPanel: View {
    let grants: [String]
    let read: () async throws -> SourceAccessHistory
    @State private var opened = false
    @State private var timeline: SourceAccessHistory?
    @State private var message: String?
    @State private var request: UUID?

    var body: some View {
        DisclosureGroup("Recent changes to source access", isExpanded: $opened) {
            VStack(alignment: .leading, spacing: Space.sm) {
                if request != nil { ProgressView("Checking access history…") }
                if let message { StateNotice(text: message, style: .warning) }
                if let timeline {
                    if timeline.entries.isEmpty { Text("No access changes recorded.") }
                    if timeline.hasEarlier { Text("Showing the newest 30 changes.").font(TextStyle.caption) }
                    ForEach(timeline.entries) { row in
                        VStack(alignment: .leading) {
                            Text(row.source + " · " + row.label)
                            Text(row.date.formatted(date: .abbreviated, time: .shortened)).font(TextStyle.caption)
                        }.accessibilityElement(children: .combine)
                    }
                }
                Button("Refresh access history") { Task { await load() } }.disabled(request != nil)
            }
        }
        .task(id: opened ? grants : nil) { if opened { await load() } }
    }

    private func load() async {
        let ticket = UUID()
        request = ticket
        defer { if request == ticket { request = nil } }
        do {
            let history = try await read()
            guard request == ticket, !Task.isCancelled else { return }
            timeline = history
            message = nil
        } catch {
            guard request == ticket, !Task.isCancelled else { return }
            timeline = nil
            message = "Atlas couldn’t read the local access history."
        }
    }
}
