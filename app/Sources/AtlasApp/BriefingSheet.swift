import AtlasKit
import SwiftUI

struct BriefingSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            HStack {
                Text("Latest briefing").font(.title2).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            switch model.latestBriefing {
            case .loaded(let briefing), .partial(let briefing, _):
                Text("Prepared \(briefing.generatedAt.formatted(date: .abbreviated, time: .shortened))")
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.lg) {
                        ForEach(briefing.sections) { section in
                            VStack(alignment: .leading, spacing: Space.sm) {
                                Text(section.title).font(.headline).accessibilityAddTraits(.isHeader)
                                if let notice = section.notice { Text(notice) }
                                ForEach(section.items) { item in
                                    VStack(alignment: .leading) {
                                        Text(item.urgent ? "Urgent: \(item.title)" : item.title)
                                        if let detail = item.detail { Text(detail).foregroundStyle(.secondary) }
                                    }
                                    .accessibilityElement(children: .combine)
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            case .loading: ProgressView("Loading briefing…")
            case .empty: StateNotice(text: "Atlas has not prepared a briefing yet. You can set a schedule in Settings.")
            default:
                if let notice = model.latestBriefing.notice { StateNotice(text: notice) }
                Button("Reload briefing") { Task { await model.loadLatestBriefing() } }
            }
        }
        .padding(Space.lg)
        .frame(minWidth: 360, idealWidth: 530, minHeight: 250, idealHeight: 440)
        .task { await model.loadLatestBriefing() }
    }
}
