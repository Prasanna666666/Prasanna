import AtlasKit
import SwiftUI

struct CommandPalettePanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @FocusState private var queryFocused: Bool
    @State private var query = ""
    @State private var selection: String?
    @State private var message: String?

    private var canDraftAsk: Bool { model.question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !model.busy }
    private var canDraftLibrary: Bool { !model.libraryReceiptOnly && model.libraryQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private var items: [PaletteChoice] {
        CommandPalette.choices(query, availability: model.availability, canDraftAsk: canDraftAsk, canDraftLibrary: canDraftLibrary)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            PageHeader(title: "Find in Atlas", subtitle: "Open an area or prepare a question or Library search. Nothing is sent automatically.")
            TextField("Find an area or prepare a search", text: $query)
                .textFieldStyle(.roundedBorder)
                .focused($queryFocused)
                .onSubmit { if let selected = chosen { open(selected) } }
            if items.isEmpty { StateNotice(text: "No available area matches. Existing drafts won’t be replaced.") }
            else {
                List(items, selection: $selection) { item in
                    VStack(alignment: .leading) {
                        Label(item.title, systemImage: item.symbol)
                        if let detail = item.detail { Text(detail).font(TextStyle.caption).lineLimit(1) }
                    }.tag(item.id)
                }.frame(minHeight: 180, maxHeight: 320)
            }
            if let message { StateNotice(text: message, style: .warning) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("Open") { if let selected = chosen { open(selected) } }
                    .disabled(chosen == nil)
            }
        }
        .padding(Space.xl)
        .frame(minWidth: 450, maxWidth: 580)
        .task { queryFocused = true }
        .onChange(of: query) { selection = nil; message = nil }
    }

    private var chosen: PaletteChoice? { items.first(where: { $0.id == selection }) ?? items.first }

    private func open(_ item: PaletteChoice) {
        switch item {
        case .go(let destination):
            guard Sidebar.destinations(model.availability).contains(destination) else { message = "That area is no longer available."; return }
            model.select(destination)
        case .draftAsk(let text):
            guard canDraftAsk else { message = "Your existing Ask draft won’t be replaced."; return }
            model.question = text
            model.select(.ask)
        case .draftLibrary(let text):
            guard canDraftLibrary, model.availability.library else { message = "Your existing search won’t be replaced, or Library is no longer available."; return }
            model.libraryQuery = text
            model.select(.library)
        }
        dismiss()
    }
}
