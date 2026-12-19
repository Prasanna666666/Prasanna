import AtlasKit
import SwiftUI

struct AtlasCapabilitiesList: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        switch model.capabilities {
        case .loading: ProgressView("Checking what Atlas can do…")
        case .loaded(let views), .partial(let views, _):
            ForEach(Capabilities.grouped(views), id: \.group) { entry in
                DisclosureGroup(entry.group.heading) {
                    ForEach(entry.items) { cap in
                        HStack(alignment: .top) {
                            Text(cap.title)
                            Spacer()
                            Text(cap.stateLine).foregroundStyle(theme.textSecondary)
                        }.accessibilityElement(children: .combine)
                    }
                }
            }
        default: StateNotice(text: "Atlas can’t check what’s available right now.", style: .warning)
        }
        Button("Refresh capability list") { Task { await model.loadCapabilities() } }
    }
}
