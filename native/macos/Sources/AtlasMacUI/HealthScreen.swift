import AtlasMacClient
import SwiftUI

/// Health: the owner's measures, shown only while the owner allows Health.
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
        switch model.health?.state {
        case .some("ready"):
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array((model.health?.measures ?? []).enumerated()), id: \.offset) { _, measure in
                    VStack(alignment: .leading, spacing: 0) {
                        HairlineRule()
                        HStack(spacing: 16) {
                            Text(measure.measure).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                            Spacer()
                            Text(latestText(measure)).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.text)
                        }
                        .padding(.vertical, 10)
                    }
                }
                HairlineRule()
            }
            .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
        case .some("denied"):
            QuietLine(text: "Health is off. Allow it in Settings.")
        case .none:
            EmptyView()
        default:
            QuietLine(text: "No health readings yet.")
        }
    }

    private func latestText(_ measure: HealthSummary.Measure) -> String {
        guard let latest = measure.latest else { return measure.unit }
        return "\(latest.value) \(measure.unit) · \(latest.date)"
    }
}
