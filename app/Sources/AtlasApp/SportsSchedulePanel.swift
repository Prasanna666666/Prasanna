import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct SportsSchedulePanel: View {
    let read: (URL) async throws -> SportsSchedulePreview
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scene
    @State private var choosing = false
    @State private var working: UUID?
    @State private var result: SportsSchedulePreview?
    @State private var issue: String?
    @State private var sport = ""

    private var shown: [SportsSchedulePreview.Fixture] {
        (result?.fixtures ?? []).filter { sport.isEmpty || $0.sport == sport }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.md) {
                PageHeader(title: "Sports fixtures", subtitle: "Preview a local schedule without saving it, checking live scores, or buying tickets.")
                Button("Choose a schedule JSON file") { choosing = true }.disabled(working != nil)
                if working != nil { ProgressView("Checking dates and sources…") }
                if let issue { StateNotice(text: issue) }
                if let result {
                    Text(verbatim: "Snapshot supplied as of \(result.checkedAt)").font(.caption)
                    Text("Check the original source before making plans. Atlas hasn’t independently verified this schedule.").font(.caption)
                    Picker("Sport", selection: $sport) {
                        Text("All sports").tag("")
                        ForEach(Array(Set(result.fixtures.map(\.sport))).sorted(), id: \.self) { item in
                            Text(item.replacingOccurrences(of: "_", with: " ").capitalized).tag(item)
                        }
                    }
                    if shown.isEmpty { StateNotice(text: "No matching fixtures in this file.") }
                    ForEach(shown) { fixture in
                        VStack(alignment: .leading, spacing: Space.sm) {
                            Text(verbatim: fixture.title).font(.headline)
                            Text(verbatim: fixture.competition)
                            Text(fixture.statusText)
                            if let start = fixture.starts, let zone = fixture.zone { Text(verbatim: "\(start) · \(zone)") }
                            if let venue = fixture.venue { Text(verbatim: venue) }
                            Text(verbatim: fixture.source).font(.caption).textSelection(.enabled)
                        }
                    }
                }
                Button("Done") { dismiss() }
            }
            .padding(Space.xl)
        }
        .frame(minWidth: 450, maxWidth: 580, minHeight: 420)
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.json]) { picked in
            if case let .success(url) = picked { Task { await prepare(url) } }
        }
        .onChange(of: scene) { _, value in if value == .background { clear() } }
        .onDisappear(perform: clear)
    }

    private func prepare(_ url: URL) async {
        guard working == nil, scene == .active else { return }
        let token = UUID()
        working = token; result = nil; issue = nil; sport = ""
        defer { if working == token { working = nil } }
        do {
            let candidate = try await read(url)
            guard working == token, scene == .active, candidate.basis == "supplied_snapshot" else { return }
            result = candidate
        } catch {
            if working == token { issue = "Atlas couldn’t verify the file’s format, fixture dates or source references." }
        }
    }

    private func clear() {
        working = nil; result = nil; issue = nil
    }
}
