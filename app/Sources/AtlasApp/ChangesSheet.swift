import AtlasKit
import SwiftUI

struct ChangesSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            HStack {
                Text("What changed?").font(.title2).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if let message = model.changesMessage { Text(message) }
            switch model.changesPage {
            case .loaded(let page), .partial(let page, _):
                Text(page.summary.headline)
                if !page.summary.lines.isEmpty {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: Space.sm) {
                            ForEach(Array(page.summary.lines.enumerated()), id: \.offset) { _, line in Text(line) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                HStack {
                    if let cursor = page.nextPage {
                        Button("Next page") { Task { await model.loadChangesPage(after: cursor) } }
                    } else if page.canAcknowledge && page.summary.state != "no_changes" {
                        Button("Mark report as seen") { Task { await model.loadChangesPage(acknowledging: page) } }
                    }
                    Button("Start again") { Task { await model.loadChangesPage() } }
                }
            case .loading: ProgressView("Loading changes…")
            default:
                if let notice = model.changesPage.notice { StateNotice(text: notice) }
                Button("Start again") { Task { await model.loadChangesPage() } }
            }
        }
        .padding(Space.lg)
        .frame(minWidth: 360, idealWidth: 530, minHeight: 250, idealHeight: 440)
        .task { await model.loadChangesPage() }
    }
}
