import AtlasKit
import SwiftUI

struct CricketStatsPanel: View {
    let result: CricketStatsOutcome

    var body: some View {
        report(result)
    }

    @ViewBuilder private func report(_ result: CricketStatsOutcome) -> some View {
        switch result {
        case .unavailable: StateNotice(text: "Atlas couldn’t read the local cricket snapshot.", style: .warning)
        case .unsupported: StateNotice(text: "Try the example. Choose men’s or women’s Tests and a year range. For player figures, you can say “against any opponent”.")
        case .snapshotUnavailable: StateNotice(text: "No usable Test archive is installed. Choose Import Cricsheet ZIP to add one.")
        case .noRows: StateNotice(text: "No matching rows in this snapshot. That doesn’t establish that no matches happened.")
        case .noBatting: StateNotice(text: "None of the matching records has usable delivery data. Re-import a Cricsheet JSON Test archive to add any available player detail.")
        case .noBattingAverage: StateNotice(text: "The selected archive doesn’t establish all dismissals in this range. Re-import the Test JSON archive or narrow the dates.")
        case .noBattingHighest: StateNotice(text: "The snapshot doesn’t establish individual innings scores for this player. Re-import the Test JSON archive to calculate them.")
        case .noBowling: StateNotice(text: "No matching record had usable bowling detail. This is not zero wickets. Re-import a Cricsheet JSON Test archive for the available deliveries.")
        case .ambiguousPlayer: StateNotice(text: "More than one player has that name in the archive. Try a narrower year range or the name as shown in a scorecard.")
        case .batting(let player):
            LabeledContent(player.player, value: "\(player.runs) runs recorded here")
            if let outcome = player.outcomeFilter { Text("Match scope: " + outcome + " only").font(.caption) }
            if let highest = player.highest {
                LabeledContent("Highest recorded innings", value: "\(highest.runs) runs")
                Text("Recorded in \(highest.matches) matching Tests. Cricsheet IDs: " + highest.matchIDs.joined(separator: ", "))
                    .font(.caption).textSelection(.enabled)
            }
            if let dismissals = player.dismissals {
                LabeledContent("Batting average in this snapshot", value: player.average ?? "Not defined (no dismissals)")
                Text("Recorded runs divided by \(dismissals) dismissals; retiring hurt doesn’t count as a dismissal.").font(.caption)
            }
            Text("Runs credited to the batter, excluding extras, in \(player.appearances) matching Tests from \(player.first) to \(player.last).")
            Text("Delivery data was usable in \(player.battingMatches) of \(player.matches) matching records. This is not a complete career total.")
                .font(TextStyle.caption)
            Text("Cricsheet IDs (newest \(player.matchIDs.count)): " + player.matchIDs.joined(separator: ", "))
                .font(TextStyle.caption)
                .textSelection(.enabled)
        case .bowling(let player):
            LabeledContent(player.player, value: "\(player.wickets) wickets credited here")
            if let outcome = player.outcomeFilter { Text("Match scope: " + outcome + " only").font(.caption) }
            Text("Credited wickets in \(player.appearances) matching Tests from \(player.first) to \(player.last). Run-outs are not credited to the bowler.")
            Text("Usable bowling data in \(player.bowlingMatches) of \(player.matches) matching records. This is not a full career total.")
                .font(TextStyle.caption)
            Text("Cricsheet IDs (newest \(player.matchIDs.count)): " + player.matchIDs.joined(separator: ", "))
                .font(TextStyle.caption).textSelection(.enabled)
        case .leaders(let leaders):
            if leaders.comparison == true { Text("Compare recorded " + leaders.metric).font(.headline) }
            Text(leaders.team.capitalized + " against " + (leaders.opponent == "any opponent" ? "any opponent" : leaders.opponent.capitalized)).font(.headline)
            if let outcome = leaders.outcomeFilter { Text("Match scope: " + outcome + " only").font(.caption) }
            Text("Recorded " + leaders.metric + " only. Usable deliveries in \(leaders.covered) of \(leaders.matches) local Tests, \(leaders.firstDate) to \(leaders.lastDate).").font(.caption)
            ForEach(leaders.rows) { row in
                VStack(alignment: .leading) {
                    LabeledContent("\(row.rank). \(row.player)", value: "\(row.total) \(leaders.metric)")
                    Text("\(row.appearances) matching appearances; Cricsheet IDs: " + row.matchIds.joined(separator: ", ")).font(.caption).textSelection(.enabled)
                }
            }
            if leaders.tiedCutoff { Text("More players tied at the display limit.").font(.caption) }
        case .list(let matches, let rows):
            Text("Showing \(rows.count) of \(matches) matching local records, newest first. Coverage may be incomplete.")
                .font(TextStyle.caption)
            ForEach(rows) { row in
                VStack(alignment: .leading) {
                    LabeledContent(row.date + " · Cricsheet ID " + row.id, value: row.outcome)
                    let place = [row.venue, row.city].compactMap { $0 }.joined(separator: " · ")
                    if !place.isEmpty { Text(place).font(TextStyle.caption) }
                }
            }
        case .series(let series):
            Text(series.label).font(.headline)
            LabeledContent("Match wins in this snapshot", value: "\(series.team.capitalized) \(series.won)–\(series.lost) \(series.opponent.capitalized)")
            Text("\(series.drawn) drawn, \(series.tied) tied, \(series.noResult) no result")
            Text("\(series.matches) local records dated \(series.first) to \(series.last). This does not establish the official series result.")
                .font(TextStyle.caption)
            Text("Cricsheet IDs (newest \(series.matchIDs.count)): " + series.matchIDs.joined(separator: ", "))
                .font(TextStyle.caption)
                .textSelection(.enabled)
        case .counts(let count, let matches, let first, let last, let won, let lost, let drawn, let tied, let noResult):
            LabeledContent("Requested result", value: "\(count)")
            Text("\(won) won, \(lost) lost, \(drawn) drawn, \(tied) tied, \(noResult) no result")
            Text("Computed from \(matches) local records dated \(first) to \(last). Coverage may be incomplete.").font(TextStyle.caption)
            Text("Data source: Cricsheet JSON files you imported.").font(TextStyle.caption)
        }
    }

}
