import AtlasKit
import SwiftUI

struct UnreadableFilesSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            HStack {
                Text("Files Atlas could not read").font(.title2).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            switch model.unreadableFiles {
            case .loaded(let listing):
                if listing.files.isEmpty {
                    Text("No unreadable files have been reported. Check indexing status for coverage.")
                } else {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: Space.md) {
                            ForEach(listing.files) { file in
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    Text(file.explanation)
                                    Button("Identify file") { Task { await model.identifyUnreadableFile(file) } }
                                        .accessibilityLabel("Identify file. \(file.explanation)")
                                    if let location = model.unreadableLocation, location.id == file.id {
                                        Text(location.text).textSelection(.enabled)
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                if listing.truncated { Text("More files could not be read than are shown here.") }
            case .loading: ProgressView("Loading files…")
            default:
                if let notice = model.unreadableFiles.notice { StateNotice(text: notice) }
            }
            Button("Refresh") { Task { await model.loadUnreadableFiles() } }
        }
        .padding(Space.lg)
        .frame(minWidth: 420, idealWidth: 530, minHeight: 220, idealHeight: 430)
        .task { await model.loadUnreadableFiles() }
    }
}
