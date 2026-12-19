import AtlasKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

struct PortfolioPreviewPanel: View {
    let read: (URL) async throws -> PortfolioPreview
    var savedActions: SavedActions? = nil

    struct SavedActions {
        let read: () async throws -> SavedPortfolio
        let save: (URL, Int, String) async throws -> SavedPortfolio
        let clear: (Int) async throws -> SavedPortfolio
    }

    private enum SavedChange {
        case save(Selection, Int, String)
        case clear(Int)

        var title: String {
            switch self {
            case .save: return "Save this reviewed portfolio snapshot?"
            case .clear: return "Remove the saved portfolio snapshot?"
            }
        }

        var label: String {
            switch self {
            case .save: return "Save on this Mac"
            case .clear: return "Remove saved snapshot"
            }
        }
    }
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    private struct Selection { let url: URL; let id = UUID() }
    @State private var selection: Selection?
    @State private var result: PortfolioPreview?
    @State private var errorText: String?
    @State private var saved: SavedPortfolio?
    @State private var pendingChange: SavedChange?
    @State private var showConfirmation = false
    @State private var saving = false
    @State private var savedNotice: String?
    @State private var savedEpoch = UUID()
    @State private var visible = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Portfolio preview").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text("Choose an Atlas snapshot JSON file to check allocations and any supplied performance history on this Mac. Atlas never fetches prices here, and only saves a snapshot if you explicitly choose to.")
                .font(TextStyle.caption)
            HStack {
                Button("Choose snapshot…") { choosing = true }
                if result != nil || selection != nil || errorText != nil {
                    Button("Clear preview") { selection = nil; result = nil; errorText = nil }
                }
            }
            if let result, let selection {
                report(result)
                AllocationScenarioView(snapshot: result).id(selection.id)
                PortfolioSnapshotComparisonPanel(baseline: result, read: read).id(selection.id)
                if let saved, let digest = result.snapshotSHA256, savedActions != nil {
                    Button(saved.preview == nil ? "Keep this snapshot…" : "Replace the saved snapshot…") {
                        pendingChange = .save(selection, saved.revision, digest)
                        showConfirmation = true
                    }.disabled(saving)
                }
            } else if let errorText {
                StateNotice(text: errorText, style: .warning)
            } else if selection != nil {
                ProgressView("Reading snapshot…")
            } else if let saved, let preview = saved.preview {
                Text("Saved on this Mac").font(.caption)
                report(preview)
                AllocationScenarioView(snapshot: preview).id(saved.revision)
                PortfolioSnapshotComparisonPanel(baseline: preview, read: read).id(saved.revision)
                Button("Remove saved snapshot…") {
                    pendingChange = .clear(saved.revision)
                    showConfirmation = true
                }.disabled(saving)
            }
            if saving { ProgressView("Updating the private saved snapshot…") }
            if let savedNotice {
                StateNotice(text: savedNotice)
                Button("Refresh saved snapshot") { Task { await refreshSaved() } }.disabled(saving)
            }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.json]) { chosen in
            switch chosen {
            case .success(let url):
                result = nil; errorText = nil; selection = Selection(url: url)
            case .failure:
                selection = nil; result = nil; errorText = "Couldn’t open the selected file."
            }
        }
        .onAppear {
            visible = true
            if scenePhase == .active { Task { await refreshSaved() } }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .background { clearPrivateViews() }
            if phase == .active { Task { await refreshSaved() } }
        }
        .onDisappear { visible = false; clearPrivateViews() }
        .confirmationDialog(pendingChange?.title ?? "Review saved snapshot", isPresented: $showConfirmation) {
            if let pendingChange {
                Button(pendingChange.label) { Task { await changeSaved(pendingChange) } }
            }
        } message: {
            Text("Atlas keeps one encrypted saved snapshot on this Mac. This doesn’t change your original file, any backup, or your investments.")
        }
        .task(id: selection?.id) {
            guard let selection else { return }
            do {
                let shown = try await read(selection.url)
                if !Task.isCancelled, self.selection?.id == selection.id, scenePhase != .background { result = shown }
            } catch {
                if !Task.isCancelled, self.selection?.id == selection.id, scenePhase != .background { errorText = Self.message(error) }
            }
        }
    }

    private func clearPrivateViews() {
        savedEpoch = UUID()
        saved = nil; selection = nil; result = nil; errorText = nil; savedNotice = nil
        pendingChange = nil; showConfirmation = false
    }

    private func refreshSaved() async {
        guard let savedActions, visible, scenePhase == .active, !saving else { return }
        let epoch = UUID()
        savedEpoch = epoch
        do {
            let item = try await savedActions.read()
            guard savedEpoch == epoch, scenePhase == .active, !Task.isCancelled else { return }
            saved = item
            savedNotice = nil
        } catch {
            if savedEpoch == epoch, scenePhase == .active, !Task.isCancelled {
                saved = nil
                savedNotice = "Atlas couldn’t reopen a saved snapshot."
            }
        }
    }

    private func changeSaved(_ change: SavedChange) async {
        guard let savedActions, let saved, visible, scenePhase == .active, !saving else { return }
        let epoch = UUID()
        savedEpoch = epoch
        saving = true
        defer {
            saving = false
            if savedEpoch == epoch { pendingChange = nil }
            else if visible, scenePhase == .active { Task { await refreshSaved() } }
        }
        do {
            let updated: SavedPortfolio
            switch change {
            case .save(let file, let revision, let digest):
                guard selection?.id == file.id, result?.snapshotSHA256 == digest, saved.revision == revision else { return }
                updated = try await savedActions.save(file.url, revision, digest)
                guard updated.preview?.snapshotSHA256 == digest else { throw AtlasError.core(code: "conflict") }
            case .clear(let revision):
                guard saved.revision == revision, saved.preview != nil else { return }
                updated = try await savedActions.clear(revision)
                guard updated.preview == nil else { throw AtlasError.core(code: "conflict") }
            }
            guard savedEpoch == epoch, scenePhase == .active, !Task.isCancelled else { return }
            self.saved = updated
            selection = nil; result = nil; savedNotice = nil; errorText = nil
        } catch {
            if savedEpoch == epoch, scenePhase == .active, !Task.isCancelled {
                self.saved = nil
                savedNotice = "Atlas couldn’t confirm the change. Refresh the saved view or reselect the file before trying again."
            }
        }
    }

    private static func message(_ error: Error) -> String {
        if let atlasError = error as? AtlasError, case .core(let code) = atlasError, code != "invalid_request" {
            return Catalogue.shared.error(code)
        }
        return "Couldn’t preview this snapshot. Choose a valid Atlas JSON file no larger than 64 KiB."
    }

    private func report(_ value: PortfolioPreview) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text("Valuation date: \(value.pricedOn)").font(TextStyle.caption)
            switch value.status {
            case .empty: Text("The file has no positions.")
            case .missingFX: Text("Multiple currencies: no combined total or allocation without exchange rates.")
            case .noPositiveTotal: Text("No positive portfolio value to calculate shares.")
            case .pricedSnapshot: EmptyView()
            }
            if let fx = value.fx, let total = value.allocationTotal {
                LabeledContent("Converted total using your rates", value: "\(total.total.formatted()) \(total.currency) minor units")
                DisclosureGroup("Exchange rates you supplied") {
                    Text("Converted to \(fx.reportingCurrency) using the supplied rates dated \(fx.asOf). Each position is rounded to the nearest reporting minor unit.")
                        .font(.caption)
                    ForEach(Array(fx.rates.enumerated()), id: \.offset) { _, rate in
                        LabeledContent(rate.currency + " · " + rate.source,
                                       value: "\(rate.reportingMinor) \(fx.reportingCurrency) minor units per \(rate.originalMinor) \(rate.currency) minor units")
                    }
                    Text("Atlas didn’t fetch or verify these rates. Original currency totals remain separate.").font(.caption)
                }
            }
            if let performance = value.performance {
                LabeledContent("Time-weighted return", value: percent(performance.returnBps))
                Text("\(performance.start) to \(performance.end) · \(performance.periodCount) periods · \(performance.currency)")
                    .font(TextStyle.caption)
                LabeledContent("Net deposits and withdrawals", value: "\(performance.netExternalFlowMinor.formatted()) \(performance.currency) minor units")
                if let deposits = performance.depositedMinor, let withdrawals = performance.withdrawnMinor,
                   let change = performance.valueChangeExcludingFlowsMinor {
                    LabeledContent("Deposits", value: "\(deposits.formatted()) \(performance.currency) minor units")
                    LabeledContent("Withdrawals", value: "\(withdrawals.formatted()) \(performance.currency) minor units")
                    LabeledContent("Value change excluding those flows", value: "\(change.formatted()) \(performance.currency) minor units")
                }
                Text("Calculated from the valuations you supplied. Deposits and withdrawals are not counted as gains or losses.")
                    .font(TextStyle.caption)
                if let drawdown = value.observedDrawdown, drawdown.isConsistent(with: performance) {
                    if let peak = drawdown.peak, let trough = drawdown.trough {
                        LabeledContent("Largest observed drop", value: drawdown.dropBps == 0 ? "Less than 0.01%" : percent(drawdown.dropBps))
                        Text("Peak \(peak) to trough \(trough); excludes deposits and withdrawals.").font(.caption)
                    } else {
                        Text("No drop between the supplied valuations.").font(.caption)
                    }
                    Text("This only measures the dates you supplied. It cannot show drops between those dates or predict losses.").font(.caption)
                }
            } else {
                Text("No performance history was supplied.").font(TextStyle.caption)
            }
            if let attribution = value.attribution { attributionReport(attribution) }
            if let benchmark = value.benchmark {
                LabeledContent("Benchmark: \(benchmark.label)", value: percent(benchmark.returnBps))
                LabeledContent("Portfolio minus benchmark", value: (Double(benchmark.portfolioMinusBps) / 100).formatted(.number.precision(.fractionLength(2))) + " percentage points")
                Text("Same dates and currency, using the benchmark levels you supplied. Atlas doesn’t verify them.")
                    .font(TextStyle.caption)
            }
            if let fees = value.feeScenario { feeReport(fees) }
            if let concentration = value.concentration {
                LabeledContent("Largest direct holding", value: percent(concentration.largestShareBps))
                LabeledContent("Five largest combined", value: percent(concentration.topFiveShareBps))
                if !concentration.instrumentsAcrossPies.isEmpty {
                    LabeledContent("Held in more than one pie", value: concentration.instrumentsAcrossPies.joined(separator: ", "))
                }
                Text("These concentration figures use direct holdings, not the underlying investments inside funds.")
                    .font(TextStyle.caption)
            }
            if let overlap = value.fundOverlap { overlapReport(overlap) }
            ForEach(value.totalsByCurrency.keys.sorted(), id: \.self) { currency in
                if let total = value.totalsByCurrency[currency] {
                    LabeledContent(currency, value: "\(total.formatted()) minor units")
                }
            }
            ForEach(Array(value.exposures.enumerated()), id: \.offset) { _, row in
                VStack(alignment: .leading) {
                    LabeledContent(row.instrument, value: "\(row.valueMinor.formatted()) \(row.currency) minor units")
                    if let actual = row.actualBps { Text("Allocation: \(percent(actual))") }
                    if let target = row.targetBps { Text("Target: \(percent(target))") }
                    if let difference = row.differenceBps, difference != 0 {
                        let amount = (Double(abs(difference)) / 100).formatted(.number.precision(.fractionLength(2)))
                        Text("\(amount) percentage points \(difference > 0 ? "below" : "above") target")
                    }
                    if !row.suppliedPositions.isEmpty {
                        DisclosureGroup("Positions supplied for \(row.instrument)") {
                            ForEach(Array(row.suppliedPositions.enumerated()), id: \.offset) { _, position in
                                Text("Account \(position.account) · Pie \(position.pie) · Position \(position.position)")
                                    .font(.caption).textSelection(.enabled)
                            }
                            Text("References from your file. They are not links to a broker.").font(.caption)
                        }
                    }
                }
            }
        }
    }

    private func overlapReport(_ overlap: PortfolioPreview.FundOverlap) -> some View {
        DisclosureGroup("Overlap in supplied fund holdings") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("You supplied fund data for holdings worth \(percent(overlap.fundValueBps)) of the portfolio. Disclosed components cover \(percent(overlap.disclosedValueBps)).")
                    .font(.caption)
                if overlap.overlappingCount == 0 {
                    Text("No component appears in more than one supplied fund. That does not rule out overlap in missing data.")
                } else {
                    Text("Showing \(overlap.rows.count) of \(overlap.overlappingCount) shared components.")
                    ForEach(overlap.rows) { row in
                        LabeledContent(row.id, value: row.knownBps == 0 ? "Less than 0.01%" : percent(row.knownBps))
                        Text("Disclosed through " + row.fundIDs.joined(separator: ", ")).font(.caption)
                    }
                }
                Text("Shares use only the component weights supplied for the snapshot date. Atlas doesn’t fetch constituents or include direct holdings in this comparison.")
                    .font(.caption)
            }
        }
    }

    private func attributionReport(_ value: PortfolioPreview.Attribution) -> some View {
        DisclosureGroup("Known income, fees and tax in this period") {
            LabeledContent("Retained income", value: suppliedMinor(value.retainedIncomeMinor, value.currency))
            LabeledContent("Charged fees", value: suppliedMinor(value.chargedFeeMinor, value.currency))
            LabeledContent("Tax withheld", value: suppliedMinor(value.withheldTaxMinor, value.currency))
            LabeledContent("Unattributed change", value: suppliedMinor(value.unattributedChangeMinor, value.currency))
            Text("Based on \(value.eventCount) entries from \(value.start) to \(value.end). These entries are already reflected in the valuations. Unattributed change may include missing entries; it isn’t a market-return figure.")
                .font(TextStyle.caption)
        }
    }

    private func suppliedMinor(_ amount: Int64?, _ currency: String) -> String {
        amount.map { "\($0.formatted()) \(currency) minor units" } ?? "Not supplied"
    }

    private func feeReport(_ fees: PortfolioPreview.FeeScenario) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text("Fee comparison").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text("\(fees.years) years at an assumed \(percent(fees.grossReturnBps)) annual return before fees.").font(TextStyle.caption)
            LabeledContent("Without fees", value: "\(fees.noFeeMinor.formatted()) \(fees.currency) minor units")
            LabeledContent("Current fee: \(percent(fees.currentFeeBps))", value: "\(fees.currentMinor.formatted())")
            LabeledContent("Alternative fee: \(percent(fees.alternativeFeeBps))", value: "\(fees.alternativeMinor.formatted())")
            LabeledContent("Alternative minus current", value: "\(fees.alternativeDeltaMinor.formatted()) \(fees.currency) minor units")
            Text("One scenario, not a forecast. Same starting value and gross return; no deposits, taxes, or exchange-rate changes.").font(TextStyle.caption)
        }
    }

    private func percent(_ bps: Int) -> String {
        (Double(bps) / 10_000).formatted(.percent.precision(.fractionLength(2)))
    }
}

private struct PortfolioSnapshotComparisonPanel: View {
    let baseline: PortfolioPreview
    let read: (URL) async throws -> PortfolioPreview
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var choosing = false
    @State private var sameAccounts = false
    @State private var ticket: UUID?
    @State private var comparison: PortfolioPreview.SnapshotComparison?
    @State private var notice: String?

    var body: some View {
        DisclosureGroup("Compare with another dated snapshot", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Choose two snapshots covering the same accounts and currency. Atlas doesn’t verify the account scope.")
                    .font(.caption)
                Toggle("Both files cover the same accounts", isOn: $sameAccounts)
                    .onChange(of: sameAccounts) { if !sameAccounts { clearComparison() } }
                Button("Choose second snapshot…") { choosing = true }.disabled(!sameAccounts || ticket != nil)
                if ticket != nil { ProgressView("Reading the second snapshot…") }
                if let comparison {
                    LabeledContent(comparison.earlier, value: amount(comparison.earlierMinor, comparison.currency))
                    LabeledContent(comparison.later, value: amount(comparison.laterMinor, comparison.currency))
                    LabeledContent("Change in value", value: amount(comparison.differenceMinor, comparison.currency))
                    Text("This is not a return. Deposits, withdrawals and changes in prices can all affect it. Nothing is saved.")
                        .font(.caption)
                }
                if let notice { StateNotice(text: notice, style: .warning) }
            }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.json]) { selection in
            if case .success(let url) = selection { Task { await load(url) } }
        }
        .onChange(of: expanded) { if !expanded { sameAccounts = false; clearComparison() } }
        .onChange(of: scenePhase) { _, phase in if phase == .background { sameAccounts = false; clearComparison() } }
        .onDisappear(perform: clearComparison)
    }

    private func clearComparison() { ticket = nil; comparison = nil; notice = nil }

    private func load(_ url: URL) async {
        guard expanded, sameAccounts, scenePhase != .background, ticket == nil else { return }
        clearComparison()
        let current = UUID()
        ticket = current
        defer { if ticket == current { ticket = nil } }
        do {
            let other = try await read(url)
            guard !Task.isCancelled, ticket == current, expanded, sameAccounts, scenePhase != .background else { return }
            comparison = baseline.compareSnapshot(other)
            if comparison == nil { notice = "Choose two reconciled snapshots with different dates and the same currency." }
        } catch {
            if ticket == current { notice = "Atlas couldn’t read the second snapshot." }
        }
    }

    private func amount(_ value: Int64, _ currency: String) -> String {
        "\(value.formatted()) \(currency) minor units"
    }
}
