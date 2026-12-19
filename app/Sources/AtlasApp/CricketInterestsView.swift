import AppKit
import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct CricketInterestsView: View {
    let statistics: (String) async -> CricketStatsOutcome
    let lookup: (String) async -> CricketHistoryOutcome
    let importArchive: (URL) async throws -> CricketImportSummary

    init(
        initialQuestion: String = "",
        statistics: @escaping (String) async -> CricketStatsOutcome,
        lookup: @escaping (String) async -> CricketHistoryOutcome,
        importArchive: @escaping (URL) async throws -> CricketImportSummary
    ) {
        self.statistics = statistics
        self.lookup = lookup
        self.importArchive = importArchive
        _question = State(initialValue: initialQuestion)
    }

    private enum Answer {
        case local(CricketStatsOutcome)
        case official(CricketHistoryOutcome)
    }

    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var question = ""
    @State private var result: Answer?
    @State private var pending: Task<Void, Never>?
    @State private var importing = false
    @State private var archiveNotice: String?
    private let examples = [
        ("Record", "What was India's men's Test record against Australia since 2020?"),
        ("Count", "How many men's Tests did India win against Australia between 2020 and 2024?"),
        ("List wins", "List men's Test wins for India against Australia between 2020 and 2024?"),
        ("Last win", "When did New Zealand last beat Australia in a men's Test?"),
        ("Last draw", "When did India last draw with Australia in a men's Test?"),
        ("Series summary", "Summarise the men's Test series \"Border-Gavaskar Trophy\" between India and Australia from 2020 to 2021?"),
        ("Player runs", "How many runs did \"V Kohli\" score for India against Australia in men's Tests between 2020 and 2024?"),
        ("Batting average", "What was the batting average of \"V Kohli\" for India against Australia in men's Tests between 2020 and 2024?"),
        ("Player wickets", "How many wickets did \"R Ashwin\" take for India against Australia in men's Tests between 2020 and 2024?"),
        ("Player runs at a venue", "How many runs did \"V Kohli\" score for India against Australia in men's Tests between 2020 and 2024 at \"Adelaide Oval\"?"),
        ("Top wicket takers", "Top 5 wicket takers for India against Australia in men's Tests between 2020 and 2024?"),
        ("Official scorecard", "When did New Zealand last beat Australia in a Test?"),
    ]

    private var validQuestion: Bool {
        (1...200).contains(question.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count) && pending == nil && !importing
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Test cricket", subtitle: "Ask about historical results. Neither source has live scores.")
                TextField("Ask a cricket question", text: $question)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit(ask)
                    .onChange(of: question) { result = nil }
                    .disabled(pending != nil)
                HStack {
                    Button("Check history", action: ask).disabled(!validQuestion)
                    if pending != nil { Button("Cancel", action: cancel) }
                }
                HStack {
                    Button("Import Cricsheet ZIP", action: chooseArchive).disabled(importing || pending != nil)
                    if importing { ProgressView("Reading the archive…") }
                }
                Text("Imports historical Test results into Atlas on this Mac, replacing the previous snapshot without changing your ZIP.")
                    .font(TextStyle.caption)
                if let archiveNotice { StateNotice(text: archiveNotice) }
                DisclosureGroup("Example questions") {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        ForEach(examples.indices, id: \.self) { index in
                            Button(examples[index].0) { question = examples[index].1 }
                        }
                        Text("Use men’s or women’s Tests. “Since 2020” includes 2020 through today. You can also give exact dates as YYYY-MM-DD. Add at “venue”, in “city”, or in the series “name” on result, player-stat or leaderboard queries. Atlas only counts matches with that exact label in your archive.")
                            .font(TextStyle.caption)
                    }.disabled(pending != nil)
                }
                if pending != nil { ProgressView("Checking the historical records…") }
                if let result {
                    switch result {
                    case .local(let local): CricketStatsPanel(result: local)
                    case .official(let official): officialAnswer(official)
                    }
                }
                Button("Done") { dismiss() }.disabled(importing)
            }
            .padding(Space.xl)
        }
        .frame(minWidth: 450, maxWidth: 580, minHeight: 420)
        .onDisappear(perform: cancel)
        .onChange(of: scenePhase) { _, phase in if phase != .active { cancel(); result = nil } }
    }

    @ViewBuilder private func officialAnswer(_ result: CricketHistoryOutcome) -> some View {
        switch result {
        case .unsupported:
            StateNotice(text: "Try a question from the examples. Atlas doesn’t have a source for this one.")
        case .unavailable:
            StateNotice(text: "Atlas couldn’t read the official historical record.", style: .problem)
        case .historical(let row):
            if let match = row.match {
                Text(match.summary).fixedSize(horizontal: false, vertical: true)
                Link("New Zealand Cricket scorecard", destination: match.source)
            } else {
                Text("No matching win in the covered period.")
            }
            Text("Official snapshot coverage: \(row.coveredFrom) through \(row.coveredThrough).")
            if row.stale { Text("Historical snapshot only; this doesn’t confirm the latest result.") }
            Link("Coverage source", destination: row.coverageSource)
        }
    }

    private func chooseArchive() {
        guard !importing, pending == nil else { return }
        let chooser = NSOpenPanel()
        chooser.allowedContentTypes = [.zip]
        chooser.canChooseDirectories = false
        chooser.allowsMultipleSelection = false
        chooser.prompt = "Import"
        chooser.message = "Choose a local Cricsheet JSON ZIP. Atlas replaces only its own local snapshot after checking the archive."
        guard chooser.runModal() == .OK, let url = chooser.url else { return }
        importing = true
        archiveNotice = nil
        result = nil
        Task { @MainActor in
            defer { importing = false }
            do {
                let summary = try await importArchive(url)
                archiveNotice = "Imported \(summary.matches) Test matches, \(summary.first) through \(summary.last), from this archive."
            } catch AtlasError.core(let code) where code == "invalid_request" {
                archiveNotice = "Atlas couldn’t use that ZIP. Choose a Cricsheet JSON archive containing Test matches. The previous snapshot was kept."
            } catch {
                archiveNotice = "Atlas couldn’t confirm the import. Check the historical results before trying again."
            }
        }
    }

    private func cancel() {
        pending?.cancel()
        pending = nil
        result = nil
    }

    private func ask() {
        guard validQuestion, scenePhase == .active else { return }
        let text = question.trimmingCharacters(in: .whitespacesAndNewlines)
        result = nil
        pending = Task { @MainActor in
            let local = await statistics(text)
            guard !Task.isCancelled else { return }
            if case .unsupported = local {
                let official = await lookup(text)
                guard !Task.isCancelled else { return }
                result = .official(official)
            } else {
                result = .local(local) // Never mask missing data or no match by swapping sources.
            }
            pending = nil
        }
    }
}
