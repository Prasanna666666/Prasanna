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
                    QuietLine(text: "Connect a document source in Settings.")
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
            QuietLine(text: "Nothing in Documents yet.")
        }
    }
}

/// Home & Energy: the Core's energy summary (GET /v1/home/energy). One line when there is none.
@MainActor
struct EnergyScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Home & Energy")
                if let energy = model.energy, energy.status == "available", let summary = energy.summary {
                    VStack(alignment: .leading, spacing: 0) {
                        line("Measured", kWh(summary.measuredWh))
                        line("Estimated", kWh(summary.estimatedWh))
                        HairlineRule()
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                } else {
                    QuietLine(text: "No energy records yet.")
                }
            }
        }
        .task { await model.refreshEnergy() }
    }

    private func kWh(_ wh: Int) -> String { String(format: "%.1f kWh", Double(wh) / 1000) }

    private func line(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 16) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer()
                Text(value).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, 14)
        }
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
