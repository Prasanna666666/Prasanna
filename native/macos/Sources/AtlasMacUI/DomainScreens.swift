import AtlasMacClient
import SwiftUI

/// Documents: the owner's papers as sheets, newest first. Finding something in them is asking Atlas in the chat; there is no search field here.
@MainActor
struct DocumentsScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .documents, page: model.pages[.documents], notice: model.pageNotices[.documents], lastUpdated: model.pageUpdatedAt[.documents]) { model.openNextStep(.settings) }
            .task { await model.keepPage(.documents) }
    }
}

/// Home & Energy: the Core's energy page. The Core computes the split and the missing time; this screen lays out what it returns.
@MainActor
struct EnergyScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        AtlasPageView(name: .energy, page: model.pages[.energy], notice: model.pageNotices[.energy], lastUpdated: model.pageUpdatedAt[.energy]) { model.openNextStep(.settings) }
        .task { await model.keepPage(.energy) }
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
                if let updated = model.mailUpdatedAt {
                    Text("Updated at \(updated.formatted(date: .omitted, time: .shortened))")
                        .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                content
            }
        }
        .task { await model.keepMail() }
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
    }
}
