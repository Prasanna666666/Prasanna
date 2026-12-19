import AtlasKit
import SwiftUI

struct HomeEnergyView: View {
    let epoch: UUID
    let read: (Date?) async -> HomeEnergyOutcome
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var response: HomeEnergyOutcome?
    @State private var changeAt = Date()
    @State private var comparedChange: Date?
    @State private var reading = false
    @State private var flatRate = ""
    @State private var priorRate = ""
    @State private var revisedRate = ""
    @State private var newRateDay = ""
    @State private var comparisonFirstDay = ""
    @State private var comparisonLength = "7"
    @State private var request: UUID?
    private struct TariffDraft: Identifiable {
        let id = UUID()
        var day = ""
        var rate = ""
    }
    @State private var tariffDrafts = [TariffDraft(), TariffDraft()]
    @State private var refreshRequired = false
    @State private var accessChanged = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.lg) {
            PageHeader(title: "Home energy", subtitle: "One report from your connected home bridge.")
            if refreshRequired {
                StateNotice(text: accessChanged ? "The home connection changed. Read a fresh report to continue." : "Read a fresh report to show your meter readings again.")
                Button("Read a fresh report") { Task { await load(change: nil) } }.disabled(reading)
            } else {
                switch response {
                case nil: ProgressView("Reading the home bridge…")
                case .some(.notConnected): StateNotice(text: "The home bridge isn’t connected.", style: .warning)
                case .some(.unavailable): StateNotice(text: "The home bridge didn’t provide a readable energy report.", style: .warning)
                case .some(.available(let report)):
                    if reading { ProgressView("Checking the home bridge again…") }
                    Text("From \(report.start.formatted(date: .abbreviated, time: .shortened)) to \(report.end.formatted(date: .abbreviated, time: .shortened))")
                    if report.measuredSeconds > 0 {
                        LabeledContent("Measured", value: detail(report.measuredWh, report.measuredSeconds))
                    }
                    if report.estimatedSeconds > 0 {
                        LabeledContent("Estimated", value: detail(report.estimatedWh, report.estimatedSeconds))
                    }
                    if report.missingSeconds > 0 {
                        LabeledContent("Missing coverage", value: HomeEnergyReport.duration(report.missingSeconds))
                    }
                    if comparedChange == nil, let comparison = report.comparison {
                        LabeledContent("First half", value: HomeEnergyReport.kWh(comparison.earlier))
                        LabeledContent("Second half", value: HomeEnergyReport.kWh(comparison.later))
                        Text("Both periods are the same length and fully measured. Split at \(comparison.split.formatted(date: .abbreviated, time: .shortened)).")
                            .font(TextStyle.caption)
                    }
                    DisclosureGroup("Fully measured days (UTC)") {
                        ScrollView {
                            VStack(alignment: .leading, spacing: Space.sm) {
                                if report.measuredDays.isEmpty {
                                    Text("No complete UTC days from this meter.").font(TextStyle.caption)
                                }
                                ForEach(report.measuredDays.reversed()) { day in
                                    LabeledContent(day.id, value: HomeEnergyReport.kWh(day.energyWh))
                                }
                                Text("Days with gaps, estimates, or meter readings that cross midnight are omitted, not counted as zero.")
                                    .font(TextStyle.caption)
                            }
                        }.frame(maxHeight: 180)
                    }
                    periodControls(report)
                    if let comparison = HomeEnergyReport.largeWeeklyChange(report.measuredDays) {
                        StateNotice(text: comparison + " This is a measured change in use, not a diagnosis of its cause.")
                    }
                    deviceMeters(report)
                    comfortHistory(report)
                    changeControls(report)
                    if report.measuredSeconds > 0 { costScenario(report) }
                    if report.measuredDays.count >= 2 {
                        rateChangeScenario(report)
                        datedTariffScenario(report)
                    }
                    Text("Measured and estimated readings are shown separately. Missing time does not mean zero usage.").font(TextStyle.caption)
                }
            }
            HStack {
                if !refreshRequired, response != nil {
                    Button("Refresh readings") { Task { await load(change: nil) } }.disabled(reading)
                }
                Spacer()
                Button("Done") { dismiss() }
            }
        }
        .padding(Space.xl)
        .frame(minWidth: 450, maxWidth: 560)
        .task {
            if scenePhase == .active { await load(change: nil) }
            else { clearReport(connectionChanged: false) }
        }
        .onChange(of: epoch) { _, _ in clearReport(connectionChanged: true) }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { clearReport(connectionChanged: accessChanged) }
        }
        .onDisappear { clearReport(connectionChanged: false) }
    }

    private func deviceMeters(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Device meters") {
            if report.devices.isEmpty {
                Text("The bridge supplied no separate device readings. Atlas doesn’t allocate the home total across devices.").font(.caption)
            } else {
                Text("Separate bridge-reported meters. Atlas never adds them to the home total or infers a missing device.").font(.caption)
                ForEach(report.devices) { meter in
                    DisclosureGroup(meter.id) {
                        if meter.measuredSeconds > 0 { LabeledContent("Measured", value: detail(meter.measuredWh, meter.measuredSeconds)) }
                        if meter.estimatedSeconds > 0 { LabeledContent("Estimated", value: detail(meter.estimatedWh, meter.estimatedSeconds)) }
                        if meter.missingSeconds > 0 { LabeledContent("Missing coverage", value: HomeEnergyReport.duration(meter.missingSeconds)) }
                        if let weeks = HomeEnergyReport.adjacentMeasuredWeeks(meter.days) {
                            LabeledContent("Earlier measured week", value: HomeEnergyReport.kWh(weeks.earlier.wattHours))
                            LabeledContent("Later measured week", value: HomeEnergyReport.kWh(weeks.later.wattHours))
                        }
                    }
                }
            }
        }
    }

    private func comfortHistory(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Indoor temperature and humidity") {
            if report.comfort.isEmpty {
                Text("No indoor readings were supplied for this period.").font(.caption)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.xs) {
                        ForEach(report.comfort.reversed()) { row in
                            let temperature = HomeEnergyReport.decimalTenths(row.temperatureTenths)
                            let humidity = HomeEnergyReport.decimalTenths(row.humidityTenths)
                            let quality = row.measured ? "Measured" : "Estimated"
                            LabeledContent(row.id.formatted(date: .abbreviated, time: .shortened), value: "\(temperature) °C · \(humidity)% · \(quality)")
                        }
                    }
                }.frame(maxHeight: 160)
                Text("Only reported observations are shown. Atlas doesn’t fill gaps or assume that heating caused a change.").font(.caption)
            }
        }
    }

    private func clearReport(connectionChanged: Bool) {
        request = nil
        reading = false
        response = nil
        comparedChange = nil
        changeAt = Date()
        flatRate = ""
        priorRate = ""
        revisedRate = ""
        newRateDay = ""
        tariffDrafts = [TariffDraft(), TariffDraft()]
        comparisonFirstDay = ""
        comparisonLength = "7"
        accessChanged = connectionChanged
        refreshRequired = true
    }

    private func periodControls(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Compare measured periods (UTC)") {
            VStack(alignment: .leading, spacing: Space.sm) {
                TextField("First day (YYYY-MM-DD, UTC; blank for latest)", text: $comparisonFirstDay)
                TextField("Days per period (1–31)", text: $comparisonLength)
                let firstDay = comparisonFirstDay.trimmingCharacters(in: .whitespacesAndNewlines)
                if let length = Int(comparisonLength), let periods = HomeEnergyReport.measuredPeriods(
                    report.measuredDays, firstDay: firstDay.isEmpty ? nil : firstDay, length: length
                ) {
                    LabeledContent("\(periods.earlier.firstDay) to \(periods.earlier.lastDay)",
                                   value: HomeEnergyReport.kWh(periods.earlier.wattHours))
                    LabeledContent("\(periods.later.firstDay) to \(periods.later.lastDay)",
                                   value: HomeEnergyReport.kWh(periods.later.wattHours))
                } else {
                    Text("No comparison is shown. Choose a start day and 1–31 days per period with complete readings in both periods.")
                }
                Text("The periods are consecutive and the same length. Only complete whole-home meter days count.").font(.caption)
            }.textFieldStyle(.roundedBorder)
        }
    }

    @ViewBuilder private func changeControls(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Compare around a heating schedule change") {
            VStack(alignment: .leading, spacing: Space.sm) {
                DatePicker("When it changed", selection: $changeAt, in: ...Date())
                Button("Compare measured usage") { Task { await load(change: changeAt) } }
                if let change = report.changeComparison, let expected = comparedChange,
                   abs(change.split.timeIntervalSince(expected)) < 1, abs(changeAt.timeIntervalSince(expected)) < 1 {
                    LabeledContent("Before", value: detail(change.earlier, change.seconds))
                    LabeledContent("After", value: detail(change.later, change.seconds))
                    Text("This compares equal measured periods. It doesn’t establish why usage changed.").font(TextStyle.caption)
                } else if let comparedChange, !reading, abs(changeAt.timeIntervalSince(comparedChange)) < 1 {
                    StateNotice(text: "The meter doesn’t have matching, fully measured intervals around that time.", style: .warning)
                }
                if reading { ProgressView("Comparing…") }
            }.disabled(reading)
        }
    }

    private func costScenario(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Estimate cost at your rate") {
            VStack(alignment: .leading, spacing: Space.sm) {
                TextField("Flat electricity rate (€ per kWh)", text: $flatRate)
                    .textFieldStyle(.roundedBorder)
                if let rate = HomeEnergyReport.flatRateEUR(flatRate),
                   let amount = HomeEnergyReport.energyCostEUR(wattHours: report.measuredWh, at: rate) {
                    LabeledContent("Cost of measured usage", value: amount.formatted(.currency(code: "EUR")))
                    if let change = report.changeComparison, let expected = comparedChange,
                       abs(change.split.timeIntervalSince(expected)) < 1, abs(changeAt.timeIntervalSince(expected)) < 1,
                       let before = HomeEnergyReport.energyCostEUR(wattHours: change.earlier, at: rate),
                       let after = HomeEnergyReport.energyCostEUR(wattHours: change.later, at: rate) {
                        LabeledContent("Before at this rate", value: before.formatted(.currency(code: "EUR")))
                        LabeledContent("After at this rate", value: after.formatted(.currency(code: "EUR")))
                    }
                } else if !flatRate.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    StateNotice(text: "Enter a flat rate, for example 0.30 or 0,30.", style: .warning)
                }
                Text("This is not a bill. It leaves out estimated or missing usage, standing charges and changes in rates. Atlas does not save the rate.")
                    .font(TextStyle.caption)
            }
        }
    }

    private func rateChangeScenario(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Estimate cost across a rate change") {
            VStack(alignment: .leading, spacing: Space.sm) {
                TextField("Previous rate (€ per kWh)", text: $priorRate)
                TextField("New rate (€ per kWh)", text: $revisedRate)
                TextField("First day at new rate (YYYY-MM-DD, UTC)", text: $newRateDay)
                if let before = HomeEnergyReport.flatRateEUR(priorRate), let after = HomeEnergyReport.flatRateEUR(revisedRate),
                   let result = HomeEnergyReport.rateChangeCost(
                        measuredDays: report.measuredDays,
                        newRateDay: newRateDay.trimmingCharacters(in: .whitespacesAndNewlines),
                        previousRate: before, newRate: after
                   ) {
                    LabeledContent("Cost of complete meter days", value: result.totalEUR.formatted(.currency(code: "EUR")))
                    Text("Includes \(result.earlierDays) complete days at the old rate and \(result.laterDays) at the new rate.")
                } else if !priorRate.isEmpty || !revisedRate.isEmpty || !newRateDay.isEmpty {
                    Text("Enter two rates and a UTC date with complete meter days on both sides.")
                }
                Text("This assumes the rate changed at midnight UTC. It omits incomplete days and fixed charges and isn’t a bill. Rates aren’t saved.")
                    .font(.caption)
            }.textFieldStyle(.roundedBorder)
        }
    }

    private func datedTariffScenario(_ report: HomeEnergyReport) -> some View {
        DisclosureGroup("Estimate cost with several electricity rates") {
            VStack(alignment: .leading, spacing: Space.sm) {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        ForEach($tariffDrafts) { $draft in
                            let draftID = draft.id
                            let number = (tariffDrafts.firstIndex { $0.id == draftID } ?? 0) + 1
                            HStack {
                                TextField("Starts YYYY-MM-DD (UTC)", text: $draft.day)
                                    .accessibilityLabel("Rate \(number) start date in UTC")
                                TextField("€ per kWh", text: $draft.rate)
                                    .accessibilityLabel("Rate \(number) in euros per kilowatt-hour")
                                if tariffDrafts.count > 2 {
                                    Button("Remove", role: .destructive) {
                                        tariffDrafts.removeAll { $0.id == draftID }
                                    }.accessibilityLabel("Remove rate \(number)")
                                }
                            }
                        }
                    }
                }.frame(height: CGFloat(min(tariffDrafts.count, 5)) * 30)
                Button("Add a rate") { tariffDrafts.append(TariffDraft()) }
                    .disabled(tariffDrafts.count >= 8)
                if tariffDrafts.count >= 8 { Text("This estimate supports up to eight rates at a time.").font(.caption) }
                let rates = tariffDrafts.compactMap { draft -> HomeEnergyReport.DatedRate? in
                    guard let rate = HomeEnergyReport.flatRateEUR(draft.rate) else { return nil }
                    return .init(startDay: draft.day.trimmingCharacters(in: .whitespacesAndNewlines), eurPerKWh: rate)
                }
                if rates.count == tariffDrafts.count, let result = HomeEnergyReport.datedTariffCost(report.measuredDays, rates: rates) {
                    LabeledContent("Cost of covered measured days", value: result.totalEUR.formatted(.currency(code: "EUR")))
                    Text("\(result.pricedDays) complete days priced between \(result.firstPricedDay) and \(result.lastPricedDay). \(result.unpricedDays) complete days had no rate.")
                } else if tariffDrafts.contains(where: { !$0.day.isEmpty || !$0.rate.isEmpty }) {
                    StateNotice(text: "Enter each rate with a distinct UTC start day and include a rate that covers at least one measured day.")
                }
                Text("A rate applies from midnight UTC until the next rate starts. Missing or estimated usage and fixed charges are excluded. Rates aren’t saved.")
                    .font(.caption)
            }.textFieldStyle(.roundedBorder)
        }
    }

    private func load(change: Date?) async {
        guard scenePhase == .active, !reading else { return }
        let current = UUID()
        request = current
        reading = true
        defer { if request == current { reading = false; request = nil } }
        let outcome = await read(change)
        guard !Task.isCancelled, request == current, scenePhase == .active else { return }
        accessChanged = false
        refreshRequired = false
        comparedChange = change
        response = outcome
    }

    private func detail(_ wh: Int, _ seconds: Int) -> String {
        "\(HomeEnergyReport.kWh(wh)) over \(HomeEnergyReport.duration(seconds))"
    }
}
