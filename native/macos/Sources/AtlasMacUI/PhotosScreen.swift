import AtlasMacClient
import SwiftUI

/// Photos: the owner's library by month as bars, and the newest items, metadata only. With nothing, one next step.
@MainActor
struct PhotosScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Photos")
                content
            }
        }
        .task { await model.refreshPhotos() }
    }

    @ViewBuilder private var content: some View {
        if let timeline = model.photos, timeline.state == "metadata_snapshot" {
            let months = timeline.months ?? []
            let latest = timeline.latest ?? []
            if latest.isEmpty && months.isEmpty {
                nextStep
            } else {
                VStack(alignment: .leading, spacing: 28) {
                    if !months.isEmpty {
                        group("By month") {
                            BarChart(bars: months.map {
                                BarChart.Bar(label: $0.month, value: Double($0.photos), text: "\($0.photos)")
                            })
                            ForEach(Array(months.enumerated()), id: \.offset) { _, month in
                                DataRow(label: month.month, value: "\(month.photos) photos · \(month.videos) videos")
                            }
                        }
                    }
                    if !latest.isEmpty {
                        group("Latest") {
                            ForEach(Array(latest.enumerated()), id: \.offset) { _, item in
                                DataRow(label: shortDate(item.takenAt), value: item.kind == "video" ? "Video" : "Photo")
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

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            // NA-11: a plain body-weight label, not a second heading; the ScreenHeader is the only heading.
            Text(title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
            content()
            HairlineRule()
        }
    }
}
