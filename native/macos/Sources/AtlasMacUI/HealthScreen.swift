import AtlasMacClient
import SwiftUI

/// Health: the latest reading as the hero figure, its position in the Core's lowest-to-highest range, and an insight carousel.
/// Tapping the hero opens the measure's values in a sheet. Shown only while the owner allows Health. With no readings, one next step.
@MainActor
struct HealthScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?
    @State private var index = 0

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Health")
                content
            }
        }
        .task { await model.refreshHealth() }
        .sheet(item: $open) { detail in
            DrillView(detail: detail) { open = nil }.padding(40).frame(minWidth: 420)
        }
    }

    @ViewBuilder private var content: some View {
        let measures = model.health?.measures ?? []
        if model.health == nil {
            EmptyView()
        } else if model.health?.state == "ready" && !measures.isEmpty {
            let measure = measures[min(index, measures.count - 1)]
            VStack(alignment: .leading, spacing: 28) {
                if measures.count > 1 {
                    HStack(spacing: 20) {
                        ForEach(Array(measures.enumerated()), id: \.offset) { i, item in
                            Button { index = i } label: {
                                Text(display(item.measure)).font(AtlasStyle.body)
                                    .foregroundStyle(i == index ? AtlasStyle.accent : AtlasStyle.muted)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                hero(measure)
                InsightCarousel(cards: HealthFacts.cards(measure))
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        } else {
            NextStepButton(title: model.health?.state == "denied"
                ? "Allow Health in Settings"
                : "Add a health reading to see progress") {
                if model.health?.state == "denied" {
                    model.openNextStep(.settings)
                } else {
                    model.openNextStep(.home, draft: "Add a health reading: ")
                }
            }
        }
    }

    /// The latest reading large, the Core's range underneath with the latest marked on it. Tap opens the measure.
    private func hero(_ measure: HealthSummary.Measure) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(display(measure.measure)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            if let latest = measure.latest {
                Text("\(latest.value) \(measure.unit)").font(AtlasStyle.display(44)).monospacedDigit()
                    .foregroundStyle(AtlasStyle.text)
            }
            RangeTrack(low: HealthFacts.number(measure.minimum), high: HealthFacts.number(measure.maximum),
                       latest: HealthFacts.number(measure.latest?.value))
            HStack {
                if let low = measure.minimum { Text("low \(low)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted) }
                Spacer()
                if let high = measure.maximum { Text("high \(high)").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted) }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(24)
        .background(RoundedRectangle(cornerRadius: 16).fill(AtlasStyle.tone))
        .contentShape(RoundedRectangle(cornerRadius: 16))
        .onTapGesture { open = HealthFacts.detail(measure) }
    }
}

/// Insights from the Core's measure fields only: the latest against the Core's average, and the range. Missing fields add nothing.
enum HealthFacts {
    static func number(_ text: String?) -> Double? { coreNumber(text) }

    /// Direction of the latest reading against the Core's average, and the reading count. Left out when the Core lacks either.
    static func cards(_ measure: HealthSummary.Measure) -> [InsightCarousel.Card] {
        var out: [InsightCarousel.Card] = []
        if let latest = number(measure.latest?.value), let average = number(measure.average) {
            let delta = latest - average
            let word = abs(delta) < 0.0001 ? "At average" : (delta > 0 ? "Above average" : "Below average")
            out.append(.init(id: "direction", title: "Against average", value: word,
                             note: "Average \(measure.average ?? "") \(measure.unit)",
                             status: abs(delta) < 0.0001 ? AtlasStyle.muted : AtlasStyle.accent))
        }
        if let range = rangeWidth(measure) {
            out.append(.init(id: "range", title: "Range", value: range, note: "Lowest to highest reading", status: AtlasStyle.muted))
        }
        out.append(.init(id: "count", title: "Readings", value: "\(measure.count)", note: "In the Core's record", status: AtlasStyle.muted))
        return out
    }

    private static func rangeWidth(_ measure: HealthSummary.Measure) -> String? {
        guard let lo = measure.minimum, let hi = measure.maximum else { return nil }
        return "\(lo) – \(hi) \(measure.unit)"
    }

    static func detail(_ measure: HealthSummary.Measure) -> DrillDetail {
        var pairs: [(label: String, value: String?)] = []
        if let latest = measure.latest {
            pairs.append((label: "Latest", value: "\(latest.value) \(measure.unit)"))
            pairs.append((label: "Date", value: shortDate(latest.date)))
            pairs.append((label: "Basis", value: latest.basis.map { display($0) }))
        }
        pairs.append((label: "Lowest", value: measure.minimum.map { "\($0) \(measure.unit)" }))
        pairs.append((label: "Average", value: measure.average.map { "\($0) \(measure.unit)" }))
        pairs.append((label: "Highest", value: measure.maximum.map { "\($0) \(measure.unit)" }))
        pairs.append((label: "Readings", value: "\(measure.count)"))
        return DrillDetail(id: measure.measure, title: display(measure.measure), rows: DrillDetail.makeRows(pairs))
    }
}
