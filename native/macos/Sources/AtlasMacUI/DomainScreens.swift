import AtlasMacClient
import SwiftUI

/// Documents: the Core's list of the owner's document names (NA-93), loaded on open. The search field (NA-42) is kept as restored on the branch.
@MainActor
struct DocumentsScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Documents")
                if model.allowedSources.contains("documents") {
                    TextField("Search your documents", text: $model.documentQuery)
                        .textFieldStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                        .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                        .onSubmit { Task { await model.searchDocuments() } }
                    results
                } else {
                    NextStepButton(title: "Allow Documents in Settings") { model.openNextStep(.settings) }
                }
            }
        }
        .task { await model.loadDocuments() }
    }

    @ViewBuilder private var results: some View {
        if let library = model.library {
            if library.results.isEmpty {
                QuietLine(text: library.state == "denied" ? "Documents are not allowed right now." : "No documents match that search.")
            } else {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(library.results.enumerated()), id: \.offset) { _, item in
                        HairlineRule()
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.fileName ?? item.title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                            Text(item.excerpt).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(2)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10)
                    }
                    HairlineRule()
                }
                .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
            }
        } else if let documents = model.documents, !documents.documents.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(documents.documents.enumerated()), id: \.offset) { _, item in
                    HairlineRule()
                    VStack(alignment: .leading, spacing: 4) {
                        Text(item.title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                        if let modified = item.modified {
                            Text(String(modified.prefix(10))).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 10)
                }
                HairlineRule()
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        } else {
            NextStepButton(title: "Add documents in Settings") { model.openNextStep(.settings) }
        }
    }
}

/// Home & Energy: the Core's energy summary (GET /v1/home/energy). One line when there is none.
@MainActor
struct EnergyScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Home & Energy")
                if let energy = model.energy, energy.status == "available", let summary = energy.summary {
                    VStack(alignment: .leading, spacing: 28) {
                        // Hero: the measured share of the Core's total, with the split bar beneath. Tapping a part opens its values.
                        let total = summary.measuredWh + summary.estimatedWh
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Measured share").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            Text(total > 0 ? "\(Int((Double(summary.measuredWh) / Double(total) * 100).rounded())) %" : "–")
                                .font(AtlasStyle.display(44)).monospacedDigit().foregroundStyle(AtlasStyle.text)
                        }
                        SplitBar(parts: [
                            SplitBar.Part(label: "Measured", value: Double(summary.measuredWh), text: kWh(summary.measuredWh)),
                            SplitBar.Part(label: "Estimated", value: Double(summary.estimatedWh), text: kWh(summary.estimatedWh)),
                        ]) { part in
                            open = energyDetail(part.label, summary)
                        }
                        if summary.missingSeconds > 0 {
                            DataRow(label: "Missing data", value: "\(summary.missingSeconds / 60) min")
                        }
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                } else {
                    NextStepButton(title: "Connect a home energy source in Settings") { model.openNextStep(.settings) }
                }
            }
        }
        .task { await model.refreshEnergy() }
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }

    private func kWh(_ wh: Int) -> String { String(format: "%.1f kWh", Double(wh) / 1000) }

    /// The tapped bar's values from the Core's summary, plus its missing time when the Core reported any.
    private func energyDetail(_ label: String, _ summary: HomeEnergy.Summary) -> DrillDetail {
        let value = label == "Measured" ? summary.measuredWh : summary.estimatedWh
        return DrillDetail(id: label, title: label, rows: DrillDetail.makeRows([
            (label: "Energy", value: kWh(value)),
            (label: "Missing data", value: summary.missingSeconds > 0 ? "\(summary.missingSeconds / 60) min" : nil),
        ]))
    }
}

/// Investments (NA-48): shown in the rail only while the Core reports a connected portfolio.
@MainActor
struct InvestmentsScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Investments")
                if let portfolio = model.portfolio, portfolio.status == "reported" {
                    VStack(alignment: .leading, spacing: 28) {
                        if let totals = portfolio.totalsByCurrency, !totals.isEmpty {
                            group("Total") {
                                ForEach(totals.keys.sorted(), id: \.self) { currency in
                                    line(currency, money(totals[currency] ?? 0, currency))
                                }
                            }
                        }
                        if let instruments = portfolio.instruments, !instruments.isEmpty {
                            group("Holdings") {
                                ForEach(Array(instruments.enumerated()), id: \.offset) { _, item in
                                    line(item.instrument, money(item.valueMinor, item.currency))
                                }
                            }
                        }
                        if portfolio.stale == true {
                            QuietLine(text: "Values may be out of date.")
                        }
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                } else if model.portfolio?.status == "not_permitted" {
                    QuietLine(text: "Investments are not allowed right now.")
                } else {
                    QuietLine(text: "No investments connected yet.")
                }
            }
        }
        .task { await model.refreshPortfolio() }
    }

    /// Core amounts are integer minor units; two minor digits are assumed for display.
    private func money(_ minor: Int, _ currency: String) -> String {
        (Decimal(minor) / 100).formatted(.currency(code: currency))
    }

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
            content()
            HairlineRule()
        }
    }

    private func line(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(value).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.text)
            }
            .padding(.vertical, 10)
        }
    }
}

/// Mail: owner-actionable items as tiles on a day strip, loaded on open. One word or one date per tile; no search, no forms.
struct MailScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Mail")
                content
            }
        }
        .task { await model.loadMail() }
    }

    @ViewBuilder private var content: some View {
        if let mail = model.mail, mail.state == "available" {
            if mail.items.isEmpty {
                QuietLine(text: "Nothing to act on right now.")
            } else {
                ForEach(MailTileFacts.byDay(mail.items)) { day in
                    VStack(alignment: .leading, spacing: 12) {
                        Text(MailTileFacts.shortDate(day.day)).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                        HStack(alignment: .top, spacing: 12) {
                            ForEach(day.items) { item in MailTile(item: item) }
                        }
                    }
                }
            }
        } else {
            QuietLine(text: "Mail is not connected yet.")
        }
    }
}

/// One Mail item as a tile: its icon, a word, and the figure or date that matters.
struct MailTile: View {
    let item: MailUseful.Item

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: MailTileFacts.symbol(item.kind)).foregroundStyle(AtlasStyle.accent)
                Spacer()
                Text(MailTileFacts.label(item.kind)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            Spacer(minLength: 0)
            switch item.kind {
            case "bill":
                HStack {
                    Text(item.amount ?? "").font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Circle().trim(from: 0, to: MailTileFacts.dueFraction(item.due) ?? 0)
                        .stroke(AtlasStyle.accent, style: StrokeStyle(lineWidth: 4, lineCap: .round))
                        .rotationEffect(.degrees(-90)).frame(width: 26, height: 26)
                }
            case "reply_owed":
                Text(MailTileFacts.initial(item.sender)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    .frame(width: 36, height: 36).background(Circle().fill(AtlasStyle.canvas))
            case "delivery":
                ProgressView(value: 0).tint(AtlasStyle.accent)
            default:
                Text(item.due.map { MailTileFacts.shortDate(String($0.prefix(10))) } ?? "").font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
            }
        }
        .padding(14)
        .frame(width: 150, height: 120, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
    }
}
