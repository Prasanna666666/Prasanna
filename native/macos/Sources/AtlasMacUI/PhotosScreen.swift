import AtlasMacClient
import SwiftUI

/// Photos: the newest items as a grid of tiles, the library total as the hero figure, and insight cards from the Core's monthly counts.
/// A tapped tile opens its date and kind in a sheet. Metadata only; the Core returns no places or events, so none are shown. With nothing, one next step.
@MainActor
struct PhotosScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Photos")
                content
            }
        }
        .task { await model.refreshPhotos() }
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }

    @ViewBuilder private var content: some View {
        if let timeline = model.photos, timeline.state == "metadata_snapshot" {
            let months = timeline.months ?? []
            let latest = timeline.latest ?? []
            if latest.isEmpty && months.isEmpty {
                nextStep
            } else {
                VStack(alignment: .leading, spacing: 28) {
                    PhotoHero(total: timeline.totalInSnapshot ?? months.reduce(0) { $0 + $1.photos + $1.videos })
                    InsightCarousel(cards: PhotoFacts.cards(months: months))
                    if !latest.isEmpty {
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 132), spacing: 14)], alignment: .leading, spacing: 14) {
                            ForEach(latest, id: \.id) { item in
                                Button { open = PhotoFacts.itemDetail(item) } label: {
                                    VStack(alignment: .leading, spacing: 8) {
                                        Image(systemName: item.kind == "video" ? "video.fill" : "photo.fill")
                                            .font(.system(size: 22)).foregroundStyle(AtlasStyle.accent)
                                        Spacer(minLength: 0)
                                        Text(shortDate(item.takenAt)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.text)
                                    }
                                    .padding(14)
                                    .frame(maxWidth: .infinity, minHeight: 110, alignment: .topLeading)
                                    .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
                                    .contentShape(RoundedRectangle(cornerRadius: 14))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
                .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
            }
        } else if model.photos == nil {
            EmptyView()
        } else {
            nextStep
        }
    }

    private var nextStep: some View {
        NextStepButton(title: "Allow Photos in Settings") { model.openNextStep(.settings) }
    }
}

/// The library total as one large figure. Shown only with a total.
private struct PhotoHero: View {
    let total: Int
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("In your library snapshot").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            Text("\(total)").font(AtlasStyle.display(44)).monospacedDigit().foregroundStyle(AtlasStyle.text)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Drill-ins and insight cards built from the Core's photo metadata only.
enum PhotoFacts {
    static func monthCount(_ month: PhotoTimeline.Month) -> Int { month.photos + month.videos }

    /// Busiest month, the latest month's count, and the newest month's share of the snapshot. Left out when the Core has no months.
    static func cards(months: [PhotoTimeline.Month]) -> [InsightCarousel.Card] {
        var out: [InsightCarousel.Card] = []
        if let busiest = months.max(by: { monthCount($0) < monthCount($1) }), monthCount(busiest) > 0 {
            out.append(.init(id: "busiest", title: "Busiest month", value: busiest.month,
                             note: "\(monthCount(busiest)) items", status: AtlasStyle.accent))
        }
        if let newest = months.max(by: { $0.month < $1.month }) {
            out.append(.init(id: "newest", title: "Latest month", value: "\(monthCount(newest))",
                             note: "\(newest.photos) photos, \(newest.videos) videos · \(newest.month)", status: AtlasStyle.muted))
        }
        return out
    }

    static func itemDetail(_ item: PhotoTimeline.Item) -> DrillDetail {
        DrillDetail(id: item.id, title: shortDate(item.takenAt), rows: DrillDetail.makeRows([
            (label: "Type", value: item.kind == "video" ? "Video" : "Photo"),
            (label: "Favourite", value: item.favourite == true ? "Yes" : nil),
        ]))
    }
}
