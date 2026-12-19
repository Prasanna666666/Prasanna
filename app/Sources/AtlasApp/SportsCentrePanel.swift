import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct SportsCentrePanel: View {
    let search: (String) async throws -> SportsCentreReport
    let searchSnapshot: (String, URL) async throws -> SportsCentreReport
    @Environment(\.scenePhase) private var scenePhase
    @State private var question = ""
    @State private var request: UUID?
    @State private var result: SportsCentreReport?
    @State private var failed: String?
    @State private var choosingSnapshot = false
    @State private var snapshot: URL?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Sports centre", subtitle: "Fixtures, live scores, results, standings and player or team figures from a linked feed or a local sports snapshot.")
            Text("Try “standings for Test Championship season 2026-27 team India” or “compare India and Australia in Test Championship season 2026-27”. For a specific figure, try “How many runs did player Ravi Example score in Test Championship season 2026-27?” Use the names in your source.")
                .font(.caption)
            HStack {
                TextField("Ask about a competition", text: $question).onSubmit { submit() }
                Button(snapshot == nil ? "Check the sports feed" : "Search snapshot") { submit() }.disabled(!canSubmit)
            }
            HStack {
                Button("Choose sports snapshot…") { choosingSnapshot = true }
                    .disabled(scenePhase != .active || request != nil)
                if snapshot != nil { Button("Use connected feed") { snapshot = nil; clear() } }
            }
            if let snapshot {
                Text("Offline snapshot: " + snapshot.lastPathComponent).font(.caption)
            }
            if request != nil { ProgressView("Checking the selected source…") }
            if let failed { StateNotice(text: failed, style: .warning) }
            if let result, scenePhase == .active { present(result) }
        }
        .onChange(of: question) { _, _ in clear() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear(); snapshot = nil } }
        .onDisappear { clear(); snapshot = nil }
        .fileImporter(isPresented: $choosingSnapshot, allowedContentTypes: [.json]) { selection in
            clear()
            if case .success(let url) = selection, scenePhase == .active { snapshot = url }
        }
        .task(id: request) {
            guard let id = request else { return }
            do {
                let query = question.trimmingCharacters(in: .whitespacesAndNewlines)
                let report: SportsCentreReport
                if let snapshot { report = try await searchSnapshot(query, snapshot) }
                else { report = try await search(query) }
                guard !Task.isCancelled, request == id, scenePhase == .active else { return }
                result = report
                request = nil
            } catch {
                guard !Task.isCancelled, request == id, scenePhase == .active else { return }
                failed = (error as? AtlasError)?.message ?? "Atlas couldn’t confirm the selected source."
                request = nil
            }
        }
    }

    private var canSubmit: Bool {
        scenePhase == .active && request == nil && (3...160).contains(question.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count)
    }
    private func clear() { request = nil; result = nil; failed = nil }
    private func submit() { if canSubmit { clear(); request = UUID() } }

    @ViewBuilder private func present(_ report: SportsCentreReport) -> some View {
        switch report.status {
        case .unavailable: StateNotice(text: "The selected source didn’t provide a usable report.", style: .warning)
        case .notConnected: StateNotice(text: "Link a sports data service in Connections first.")
        case .unsupportedQuestion: StateNotice(text: "Start with fixtures, live scores, results, standings, team stats or player stats, then name a competition. For player stats, name the player too.")
        case .chooseSeason: StateNotice(text: "More than one season matched. Add “season” and the exact year or season, then try again.")
        case .reported:
            if let source = report.source {
                Text(verbatim: "Reported by " + source.publisher).font(.headline)
                if let digest = source.snapshotSHA256 {
                    Text("Offline snapshot. No score here is live. Publisher details are from the file, not independently confirmed.").font(.caption)
                    Text("File fingerprint: " + String(digest.prefix(12))).font(.caption)
                } else {
                    Text("From your configured feed, not independently confirmed.").font(.caption)
                    if let url = source.publicLink { Link("Open provider source", destination: url) }
                }
                if let time = SourceAccessHistory.date(source.updatedAt) {
                    Text((source.snapshotSHA256 == nil ? "Feed update: " : "Snapshot dated: ") + time.formatted()).font(.caption)
                }
            }
            if report.coverage == "partial" { Text("This feed reports only partial competition coverage. A missing result is not proof that it didn’t happen.").font(.caption) }
            if let comparison = report.comparison {
                Text("Recorded head-to-head: " + comparison.firstTeam + " and " + comparison.secondTeam).font(.headline)
                Text("\(comparison.recordedMatches) recorded matches. Wins: \(comparison.firstWins) and \(comparison.secondWins). "
                     + "Draws: \(comparison.draws). Ties: \(comparison.ties). No result: \(comparison.noResult).")
                if comparison.unknown > 0 { Text("No outcome was reported for \(comparison.unknown) of these matches.").font(.caption) }
                Text("Wins come from reported outcomes, not from guessing based on score totals.").font(.caption)
            }
            if let rows = report.rows {
                if rows.isEmpty { Text("This feed didn’t report any matching facts.") }
                ForEach(rows) { row in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Text(verbatim: row.competition + " · " + row.season).font(.caption)
                        Text(verbatim: line(row))
                        if let when = row.observedAt, let day = SourceAccessHistory.date(when) {
                            Text("Score observed: " + day.formatted()).font(.caption)
                        } else if let when = row.startsAt, let day = SourceAccessHistory.date(when) {
                            Text("Listed start: " + day.formatted()).font(.caption)
                        }
                    }
                }
            }
            if report.truncated == true { Text("More entries matched. Narrow by season, team or player.").font(.caption) }
        }
    }

    private func line(_ row: SportsCentreReport.Row) -> String {
        if row.kind == "standing", let team = row.team, let rank = row.rank, let played = row.played, let points = row.points {
            return "\(rank). \(team) · \(played) played · \(points) points"
        }
        if row.kind == "stat", let subject = row.subject, let metric = row.metric, let value = row.value {
            return "\(subject): \(value) \(metric)"
        }
        if row.kind == "match", let home = row.home, let away = row.away {
            let state = [
                "scheduled": "Scheduled", "live": "Live when reported", "final": "Final", "postponed": "Postponed", "cancelled": "Cancelled",
                "last_reported_live": "Earlier live report, not current", "past_start_unconfirmed": "Past listed start, status unknown",
            ][row.state ?? ""] ?? "Status unknown"
            if let first = row.homeScore, let second = row.awayScore, let context = row.scoreContext {
                return "\(home) \(first), \(away) \(second) · \(context) · \(state)"
            }
            return "\(home) vs \(away) · \(state)"
        }
        return "Some details were unavailable."
    }
}
