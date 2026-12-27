import AtlasMacClient
import SwiftUI

/// Photos: the owner's library by month and the newest items, metadata only.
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
                QuietLine(text: "No photos yet.")
            } else {
                VStack(alignment: .leading, spacing: 28) {
                    if !months.isEmpty {
                        group("By month") {
                            ForEach(Array(months.enumerated()), id: \.offset) { _, month in
                                line(month.month, "\(month.photos) photos · \(month.videos) videos")
                            }
                        }
                    }
                    if !latest.isEmpty {
                        group("Latest") {
                            ForEach(Array(latest.enumerated()), id: \.offset) { _, item in
                                line(shortDate(item.takenAt), item.kind == "video" ? "Video" : "Photo")
                            }
                        }
                    }
                }
                .frame(maxWidth: AtlasStyle.columnWidth, alignment: .leading)
            }
        } else if model.photos == nil {
            EmptyView()
        } else {
            QuietLine(text: "Connect a photo source in Settings.")
        }
    }

    private func group<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            // NA-11: a plain body-weight label, not a second heading; the ScreenHeader is the only heading.
            Text(title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted).padding(.bottom, 8)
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
                Text(value).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, 10)
        }
    }
}
