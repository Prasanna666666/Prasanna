import AtlasKit
import SwiftUI

struct SpaceWorkPanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var phase
    @State private var expanded = false
    @State private var chosen: ContextSpace = .projects
    @State private var page: SpaceWorkContext?
    @State private var record: SpaceRecordSnippet?
    @State private var serial = UUID()
    @State private var displayLease = UUID()
    @State private var reopen: Task<Void, Never>?
    @State private var message: String?

    private var selectable: [ContextSpace] {
        ContextSpace.allCases.filter { $0.askSource != nil && $0.isAvailable(in: model.availability) }
    }

    var body: some View {
        if !selectable.isEmpty {
            DisclosureGroup("Continue work in a Space", isExpanded: $expanded) {
                VStack(alignment: .leading, spacing: Space.sm) {
                    Picker("Space", selection: $chosen) {
                        ForEach(selectable, id: \.self) { space in Text(space.title).tag(space) }
                    }
                    Text("Saved links are private. Suggestions use dates recorded in your own projects and trips. Nothing is sent or changed.")
                        .font(TextStyle.caption)
                    Button("Check saved work") { refresh() }.disabled(phase != .active || !selectable.contains(chosen))
                    if let message { StateNotice(text: message) }
                    if let page { contents(page) }
                    if let record {
                        DisclosureGroup(record.title, isExpanded: .constant(true)) {
                            ForEach(record.fields.keys.sorted(), id: \.self) { key in
                                LabeledContent(key.replacingOccurrences(of: "_", with: " ").capitalized, value: record.fields[key, default: ""])
                            }
                            Button("Hide record") { self.record = nil }
                        }
                    }
                }
            }
            .onChange(of: expanded) { _, open in
                if open {
                    if !selectable.contains(chosen), let first = selectable.first { chosen = first }
                    refresh()
                } else { clear() }
            }
            .onChange(of: chosen) { _, _ in clear(); if expanded { refresh() } }
            .onChange(of: model.spaceWorkEpoch) { _, _ in clear(); if expanded { refresh() } }
            .onChange(of: model.goalPreviewAccessStamp) { _, _ in clear() }
            .onChange(of: phase) { _, state in if state != .active { clear() } }
            .onDisappear(perform: clear)
            .task(id: displayLease) {
                guard page != nil else { return }
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
                clear()
            }
        }
    }

    @ViewBuilder private func contents(_ value: SpaceWorkContext) -> some View {
        if value.items.isEmpty && value.discovery.items.isEmpty {
            Text("No saved links or relevant local dates in this Space yet.").font(TextStyle.caption)
        }
        ForEach(value.items) { item in
            VStack(alignment: .leading, spacing: Space.xs) {
                if item.available, let title = item.title {
                    Text(verbatim: title).font(.headline)
                    if item.kind == "answer" {
                        Button("Open saved source") { openAnswer(item) }
                    } else if let reference = item.reference, let version = item.version {
                        Button("Review saved record") { openRecord(reference: reference, version: version) }
                    }
                } else { Text("A saved link no longer matches an available version.").font(TextStyle.caption) }
                Button("Remove saved link") { remove(item) }
                    .accessibilityHint("Leaves the original record or conversation unchanged.")
            }.accessibilityElement(children: .contain)
        }
        if !value.discovery.items.isEmpty {
            Text("From your recorded dates").font(.headline)
            ForEach(value.discovery.items) { row in
                VStack(alignment: .leading, spacing: Space.xs) {
                    Button(action: { openRecord(reference: row.reference, version: row.version) }) { Text(verbatim: row.title) }
                    Text(row.note + " · " + row.date).font(TextStyle.caption)
                }
            }
            if value.discovery.more { Text("Showing the first four relevant dates. See this area for the rest.").font(TextStyle.caption) }
        }
    }

    private func clear() {
        serial = UUID()
        reopen?.cancel()
        reopen = nil
        page = nil
        record = nil
        message = nil
    }

    private func refresh() {
        guard expanded, phase == .active, selectable.contains(chosen) else { return }
        clear()
        let id = serial, space = chosen
        Task {
            let result = try? await model.readSpaceWork(space)
            guard serial == id, chosen == space, phase == .active, expanded, !Task.isCancelled else { return }
            page = result
            displayLease = UUID()
            if result == nil { message = "Atlas couldn’t check the current links and dates for this Space." }
        }
    }

    private func openRecord(reference: String, version: Int) {
        let id = serial, space = chosen
        record = nil
        Task {
            let result = try? await model.previewSpaceRecord(space, reference: reference, version: version)
            guard serial == id, chosen == space, phase == .active, expanded, !Task.isCancelled else { return }
            record = result
            if result == nil { message = "That record changed or is no longer available. Check saved work again." }
        }
    }

    private func openAnswer(_ item: SpaceSavedWork) {
        reopen?.cancel()
        let id = serial, space = chosen
        reopen = Task {
            let opened = await model.openSavedSpaceAnswer(space, item: item.id)
            guard serial == id, chosen == space, phase == .active, expanded, !Task.isCancelled else { return }
            if !opened { message = "That source changed or Atlas no longer has access. Check saved work again." }
        }
    }

    private func remove(_ item: SpaceSavedWork) {
        let id = serial, space = chosen
        Task {
            let removed = await model.removeSavedSpaceWork(space, item: item.id)
            guard serial == id, chosen == space, phase == .active, expanded, !Task.isCancelled else { return }
            if removed { refresh() }
            else { message = "Atlas couldn’t confirm the link was removed." }
        }
    }
}
