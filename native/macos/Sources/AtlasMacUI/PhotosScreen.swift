import AtlasMacClient
import SwiftUI

/// Photos: the library by month as bars. A segmented control switches Photos or Videos; a tapped bar opens that month in place.
/// The newest items are rows that open their date and kind. Metadata only. With nothing, one next step.
@MainActor
struct PhotosScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var kind = PhotoKind.photos
    @State private var open: DrillDetail?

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
            if let detail = open {
                DrillView(detail: detail) { open = nil }
            } else if latest.isEmpty && months.isEmpty {
                nextStep
            } else {
                VStack(alignment: .leading, spacing: 28) {
                    if !months.isEmpty {
                        VStack(alignment: .leading, spacing: 14) {
                            Picker("Kind", selection: $kind) {
                                ForEach(PhotoKind.allCases) { Text($0.label).tag($0) }
                            }
                            .pickerStyle(.segmented)
                            .labelsHidden()
                            BarChart(bars: months.map {
                                BarChart.Bar(label: $0.month, value: Double(kind.count($0)), text: "\(kind.count($0))")
                            }) { bar in
                                if let month = months.first(where: { $0.month == bar.label }) {
                                    open = PhotoFacts.monthDetail(month)
                                }
                            }
                        }
                    }
                    if !latest.isEmpty {
                        group("Latest") {
                            ForEach(Array(latest.enumerated()), id: \.offset) { _, item in
                                Button { open = PhotoFacts.itemDetail(item) } label: {
                                    DataRow(label: shortDate(item.takenAt), value: item.kind == "video" ? "Video" : "Photo")
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                    NextStepButton(title: "Ask Atlas about my photos") {
                        model.openNextStep(.home, draft: "What did I photograph most this year?")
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

/// The two counts the Core returns per month, chosen with the segmented control.
enum PhotoKind: String, CaseIterable, Identifiable {
    case photos, videos
    var id: String { rawValue }
    var label: String { self == .photos ? "Photos" : "Videos" }
    func count(_ month: PhotoTimeline.Month) -> Int { self == .photos ? month.photos : month.videos }
}

/// Drill-ins built from the Core's photo metadata only.
enum PhotoFacts {
    static func monthDetail(_ month: PhotoTimeline.Month) -> DrillDetail {
        DrillDetail(id: month.month, title: month.month, rows: DrillDetail.makeRows([
            (label: "Photos", value: "\(month.photos)"),
            (label: "Videos", value: "\(month.videos)"),
        ]))
    }

    static func itemDetail(_ item: PhotoTimeline.Item) -> DrillDetail {
        DrillDetail(id: item.id, title: shortDate(item.takenAt), rows: DrillDetail.makeRows([
            (label: "Type", value: item.kind == "video" ? "Video" : "Photo"),
            (label: "Favourite", value: item.favourite == true ? "Yes" : nil),
        ]))
    }
}
