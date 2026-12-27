import AtlasMacClient
import SwiftUI

/// Health: the owner's measures with the latest reading and the Core's range, shown only while the owner allows Health.
/// With no readings, one next step.
@MainActor
struct HealthScreen: View {
    @ObservedObject var model: WorkspaceModel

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
        } else if model.health?.state == "ready" && !measures.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(measures.enumerated()), id: \.offset) { _, measure in
                    DataRow(label: display(measure.measure), value: latestText(measure))
                    if let range = rangeText(measure) {
                        Text(range).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            .frame(maxWidth: .infinity, alignment: .leading).padding(.bottom, 10)
                    }
                }
                HairlineRule()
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

    private func latestText(_ measure: HealthSummary.Measure) -> String {
        guard let latest = measure.latest else { return measure.unit }
        return "\(latest.value) \(measure.unit) · \(latest.date)"
    }

    /// The Core's minimum, average and maximum for the measure, when it reported them.
    private func rangeText(_ measure: HealthSummary.Measure) -> String? {
        let parts = [
            measure.minimum.map { "min \($0)" },
            measure.average.map { "avg \($0)" },
            measure.maximum.map { "max \($0)" },
        ].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: " · ") + " \(measure.unit)"
    }
}
