import AtlasMacClient
import SwiftUI

/// Health: one tile per measure with the Core's latest reading. A tapped tile opens the measure's values in place.
/// Shown only while the owner allows Health. With no readings, one next step.
@MainActor
struct HealthScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var open: DrillDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Health")
                content
            }
        }
        .task { await model.refreshHealth() }
    }

    @ViewBuilder private var content: some View {
        let measures = model.health?.measures ?? []
        if model.health == nil {
            EmptyView()
        } else if let detail = open {
            DrillView(detail: detail) { open = nil }
        } else if model.health?.state == "ready" && !measures.isEmpty {
            VStack(alignment: .leading, spacing: 28) {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 200), spacing: 16)], alignment: .leading, spacing: 16) {
                    ForEach(Array(measures.enumerated()), id: \.offset) { _, measure in
                        Button { open = HealthFacts.detail(measure) } label: { tile(measure) }
                            .buttonStyle(.plain)
                    }
                }
                NextStepButton(title: "Ask Atlas how my health is trending") {
                    model.openNextStep(.home, draft: "How are my health measures trending?")
                }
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

    /// The tile: the measure's name, its latest value as the one figure, and the Core's range only when it reported one.
    private func tile(_ measure: HealthSummary.Measure) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(display(measure.measure)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            if let latest = measure.latest {
                Text("\(latest.value) \(measure.unit)").font(AtlasStyle.display(22)).foregroundStyle(AtlasStyle.text)
            }
            if let range = HealthFacts.rangeText(measure) {
                Text(range).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
        .contentShape(RoundedRectangle(cornerRadius: 14))
    }
}

/// Drill-in and range text built only from the Core's measure fields. Missing values add nothing.
enum HealthFacts {
    /// The Core's minimum, average and maximum for the measure, when it reported them.
    static func rangeText(_ measure: HealthSummary.Measure) -> String? {
        let parts = [
            measure.minimum.map { "min \($0)" },
            measure.average.map { "avg \($0)" },
            measure.maximum.map { "max \($0)" },
        ].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: " · ") + " \(measure.unit)"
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
