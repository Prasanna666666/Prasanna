import AtlasMacClient
import SwiftUI

/// Draws one page exactly as the Core sent it: each visual in its order by kind, then the insight cards.
/// Visuals with nothing in them are hidden. A page the Core marks `no_source`, or one not yet loaded, shows the one next step (or nothing while loading).
@MainActor
struct PageSurfaceView: View {
    let page: PageSurface?
    let nextStepTitle: String
    let onNextStep: () -> Void
    @State private var open: DrillDetail?

    var body: some View {
        Group {
            if let page {
                let visuals = page.visuals.filter { $0.hasContent }
                if page.status == "ok" && (!visuals.isEmpty || !page.insights.isEmpty) {
                    VStack(alignment: .leading, spacing: 28) {
                        if page.modelUnavailable {
                            QuietLine(text: "The model is unavailable. Showing the Core's figures only.")
                        }
                        ForEach(Array(visuals.enumerated()), id: \.offset) { _, visual in
                            PageVisualView(visual: visual, open: $open)
                        }
                        if !page.insights.isEmpty {
                            InsightCarousel(cards: page.insights.enumerated().map { index, insight in
                                InsightCarousel.Card(id: "\(index)", title: insight.title ?? "", value: insight.value ?? "",
                                                     note: insight.detail ?? insight.source ?? "", status: AtlasStyle.muted)
                            })
                        }
                    }
                    .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
                } else {
                    NextStepButton(title: nextStepTitle) { onNextStep() }
                }
            }
        }
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }
}

/// One visual, drawn by its kind. An unknown kind draws nothing, so a newer Core never breaks the page.
@MainActor
struct PageVisualView: View {
    let visual: PageVisual
    @Binding var open: DrillDetail?

    var body: some View {
        switch visual.kind {
        case "ring": ring
        case "split": split
        case "track": track
        case "timeline": timeline
        case "grid": grid
        case "list": list
        case "carousel": carousel
        case "map": TripMapView(pins: visual.mapPins)
        default: EmptyView()
        }
    }

    @ViewBuilder private var heading: some View {
        if let title = visual.title, !title.isEmpty {
            Text(title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
        }
    }

    private var ring: some View {
        HeroRing(fraction: visual.rows.first?.number("fraction") ?? 0, title: visual.title ?? "", value: visual.value ?? "")
            .frame(maxWidth: .infinity)
    }

    private var split: some View {
        VStack(alignment: .leading, spacing: 10) {
            heading
            SplitBar(parts: visual.rows.map { row in
                SplitBar.Part(label: row.label, value: row.number("share") ?? row.number("value") ?? 0, text: row.value)
            }) { part in
                if let row = visual.rows.first(where: { $0.label == part.label }) { open = PageVisualView.detail(row) }
            }
        }
    }

    private var track: some View {
        let row = visual.rows.first
        return VStack(alignment: .leading, spacing: 14) {
            heading
            if let value = visual.value, !value.isEmpty {
                Text(value).font(AtlasStyle.display(44)).monospacedDigit().foregroundStyle(AtlasStyle.text)
            }
            RangeTrack(low: row?.number("low"), high: row?.number("high"), latest: row?.number("latest"))
            HStack {
                if let low = row?.text("low") { Text("low \(low)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted) }
                Spacer()
                if let high = row?.text("high") { Text("high \(high)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted) }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var timeline: some View {
        let rows = visual.rows
        return VStack(alignment: .leading, spacing: 0) {
            heading
            ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                Button { open = PageVisualView.detail(row) } label: {
                    HStack(alignment: .top, spacing: 18) {
                        VStack(spacing: 0) {
                            Circle().fill(row.due ? AtlasStyle.accent : AtlasStyle.muted).frame(width: 12, height: 12).padding(.top, 6)
                            if index < rows.count - 1 {
                                Rectangle().fill(AtlasStyle.rule).frame(width: 2).frame(maxHeight: .infinity)
                            }
                        }
                        .frame(width: 12)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(row.label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                            Text(row.value).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        }
                        Spacer()
                        if let badge = row.text("badge") {
                            Text(badge).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.accent)
                        }
                    }
                    .padding(.bottom, 22)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
    }

    private var grid: some View {
        VStack(alignment: .leading, spacing: 14) {
            heading
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 132), spacing: 14)], alignment: .leading, spacing: 14) {
                ForEach(visual.rows) { row in
                    Button { open = PageVisualView.detail(row) } label: {
                        VStack(alignment: .leading, spacing: 8) {
                            if row.due { DueMarker() }
                            Spacer(minLength: 0)
                            Text(row.label).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.text)
                            if !row.value.isEmpty {
                                Text(row.value).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                        }
                        .padding(14)
                        .frame(maxWidth: .infinity, minHeight: 110, alignment: .topLeading)
                        .contentShape(RoundedRectangle(cornerRadius: 14))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private var list: some View {
        VStack(alignment: .leading, spacing: 0) {
            heading
            ForEach(visual.rows) { row in
                Button { open = PageVisualView.detail(row) } label: {
                    DataRow(label: row.label, value: row.value)
                }
                .buttonStyle(.plain)
            }
            HairlineRule()
        }
    }

    private var carousel: some View {
        InsightCarousel(cards: visual.rows.map { row in
            InsightCarousel.Card(id: "\(row.id)", title: row.label, value: row.value, note: row.text("note") ?? "", status: AtlasStyle.muted)
        })
    }

    /// The drill-in for one item: its value, then the other text the Core sent for it.
    static func detail(_ row: PageRow) -> DrillDetail {
        var pairs: [(label: String, value: String?)] = [(label: "Value", value: row.value)]
        pairs += row.details.map { (label: display($0.name), value: $0.text) }
        return DrillDetail(id: "\(row.id)-\(row.label)", title: row.label, rows: DrillDetail.makeRows(pairs))
    }
}

extension PageVisual {
    /// True when the visual has something to draw: at least one item or a value the Core wrote.
    var hasContent: Bool {
        if kind == "map" { return !mapPins.isEmpty }
        return !rows.isEmpty || !(value ?? "").isEmpty
    }
}
