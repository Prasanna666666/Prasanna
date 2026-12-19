import AtlasKit
import Foundation
import SwiftUI

struct ConnectedPortfolioPanel: View {
    let read: () async throws -> ConnectedPortfolio
    @Environment(\.scenePhase) private var scenePhase
    @State private var request: UUID?
    @State private var snapshot: ConnectedPortfolio?
    @State private var notice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Button("Check connected investments") {
                clear()
                request = UUID()
            }.disabled(scenePhase != .active || request != nil)
            Text("Read-only holdings and prices reported by your connected investment provider. Nothing is saved or traded.")
                .font(.caption)
            if let notice { StateNotice(text: notice, style: .warning) }
            if request != nil { ProgressView("Checking the provider’s snapshot…") }
            if scenePhase == .active, let snapshot { summary(snapshot) }
        }
        .task(id: request) {
            guard let request else { return }
            do {
                let current = try await read()
                guard self.request == request, scenePhase == .active, !Task.isCancelled else { return }
                snapshot = current
                self.request = nil
            } catch {
                guard self.request == request, scenePhase == .active, !Task.isCancelled else { return }
                notice = "Atlas couldn’t confirm reported investments."
                self.request = nil
            }
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear { clear() }
    }

    private func clear() { request = nil; snapshot = nil; notice = nil }

    @ViewBuilder private func summary(_ snapshot: ConnectedPortfolio) -> some View {
        switch snapshot.status {
        case .unavailable: StateNotice(text: "The service didn’t provide a usable snapshot.", style: .warning)
        case .notConnected: StateNotice(text: "Connect an investment account in Connections first.")
        case .notPermitted: StateNotice(text: "Finance access changed. No holdings are shown.", style: .warning)
        case .reported:
            if let time = snapshot.capturedAt, let date = SourceAccessHistory.date(time) {
                Text("Provider snapshot: " + date.formatted(date: .abbreviated, time: .shortened)).font(.headline)
            }
            if snapshot.stale == true { StateNotice(text: "This provider snapshot is more than 24 hours old. These aren’t current market quotes.") }
            if snapshot.coverage == "partial" { StateNotice(text: "The provider reported only part of the account. No total or exposure percentages are shown.") }
            if let totals = snapshot.totalsByCurrency, !totals.isEmpty {
                ForEach(totals.keys.sorted(), id: \.self) { code in
                    if let amount = totals[code] {
                        LabeledContent("Reported total (" + code + ")", value: TravelBookingPreview.displayAmount(amount, currency: code))
                    }
                }
                if totals.count > 1 { Text("Currencies stay separate. Atlas didn’t guess an exchange rate.").font(.caption) }
            }
            if let rows = snapshot.instruments {
                if rows.isEmpty { Text("No positions were reported.") }
                if !rows.isEmpty {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.sm) {
                            ForEach(rows) { row in
                                Text(verbatim: row.instrument).font(.headline)
                                Text(TravelBookingPreview.displayAmount(row.valueMinor, currency: row.currency))
                                if let weight = row.shareBPS {
                                    Text(String(format: "Reported exposure: %d.%02d%%", weight / 100, weight % 100)).font(.caption)
                                }
                                if let price = row.unitPriceMinor, let when = row.priceObservedAt, let date = SourceAccessHistory.date(when) {
                                    Text("Price reported: " + TravelBookingPreview.displayAmount(price, currency: row.currency)
                                         + " at " + date.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                                } else {
                                    Text("No unit price was reported.").font(.caption)
                                }
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 300)
                }
            }
        }
    }
}
