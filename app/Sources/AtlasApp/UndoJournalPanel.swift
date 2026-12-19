import AtlasKit
import SwiftUI

struct UndoJournalPanel: View {
    let read: (String?) async throws -> UndoJournalPage
    let undo: (UndoJournalEntry) async -> String?
    @Environment(\.scenePhase) private var scenePhase
    @State private var opened = false
    @State private var readID: UUID?
    @State private var undoing = false
    @State private var undoTask: Task<Void, Never>?
    @State private var onlyNeedsCheck = false
    @State private var search = ""
    @State private var visibleID = UUID()
    @State private var page: UndoJournalPage?
    @State private var choice: UndoJournalEntry?
    @State private var message: String?

    private var busy: Bool { readID != nil || undoing }

    private func matched(_ rows: [UndoJournalEntry]) -> [UndoJournalEntry] {
        let terms = search.split(whereSeparator: \.isWhitespace)
        return rows.filter { row in
            let label = [row.name, row.detail, row.receiptReference, row.approvalReference ?? ""].joined(separator: " ")
            return (!onlyNeedsCheck || row.needsOutcomeCheck) && terms.allSatisfy { label.localizedCaseInsensitiveContains(String($0)) }
        }
    }

    var body: some View {
        DisclosureGroup("Action receipts and undo", isExpanded: $opened) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Browse the local action journal. Receipts omit the values that changed.")
                    .font(TextStyle.caption)
                Button("Refresh action receipts") { Task { await refresh() } }.disabled(busy)
                if let message { StateNotice(text: message) }
                if let page {
                    let rows = page.rows
                    if rows.isEmpty { Text("No action receipts yet.") }
                    if !rows.isEmpty {
                        Text("Showing \(page.offset + 1)–\(page.offset + rows.count) of \(page.total) action receipts.")
                            .font(TextStyle.caption).accessibilityAddTraits(.isHeader)
                        TextField("Search receipts on this page", text: $search)
                        Toggle("Only outcomes to check", isOn: $onlyNeedsCheck)
                        let uncertain = rows.filter(\.needsOutcomeCheck)
                        if onlyNeedsCheck && uncertain.isEmpty {
                            Text("No unconfirmed outcomes in these receipts.")
                        }
                        if !uncertain.isEmpty {
                            StateNotice(text: "Check unconfirmed actions at the original service. Atlas won’t offer Undo for those receipts.")
                        }
                    }
                    let shown = matched(rows)
                    if !search.isEmpty && shown.isEmpty { Text("No matching action receipts on this page.") }
                    ForEach(shown) { row in
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: Space.xs) {
                                Text(row.name).font(TextStyle.headline)
                                if let at = row.timestamp { Text(at.formatted(date: .abbreviated, time: .standard)).font(TextStyle.caption) }
                                Text(row.detail).font(TextStyle.caption)
                                Text("Receipt reference: " + row.receiptReference).font(.caption.monospaced()).textSelection(.enabled)
                                if let approval = row.approvalReference {
                                    Text("Owner approval reference: " + approval).font(.caption.monospaced()).textSelection(.enabled)
                                }
                            }
                            Spacer()
                            if row.undoActionID != nil { Button("Undo…") { choice = row }.disabled(busy) }
                        }
                    }
                    HStack {
                        if let previous = page.previous {
                            Button("Previous receipts") { Task { await refresh(cursor: previous) } }
                        }
                        if let next = page.next {
                            Button("Next receipts") { Task { await refresh(cursor: next) } }
                        }
                    }.disabled(busy)
                }
            }
        }
        .task(id: opened) { if opened { await refresh() } else { clear() } }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { clear() }
            else if opened { Task { await refresh() } }
        }
        .onDisappear { clear() }
        .confirmationDialog("Undo this saved action?", isPresented: Binding(get: { choice != nil }, set: { if !$0 { choice = nil } })) {
            if let row = choice {
                Button("Undo this action") {
                    guard undoTask == nil else { return }
                    undoTask = Task { await reverse(row); undoTask = nil }
                }
            }
        } message: {
            if let row = choice {
                Text(row.name + (row.timestamp.map { " on " + $0.formatted(date: .abbreviated, time: .standard) } ?? "")
                     + (row.externalUndo
                        ? ". This asks the same connected service to restore the previous state. If it doesn’t confirm, Atlas won’t send it again."
                        : ". This affects only the existing local record."))
            }
        }
    }

    private func clear() {
        visibleID = UUID()
        undoTask?.cancel()
        readID = nil
        page = nil
        choice = nil
        message = nil
        onlyNeedsCheck = false
        search = ""
    }

    private func refresh(cursor: String? = nil) async {
        guard !busy, opened, scenePhase == .active else { return }
        let ticket = UUID()
        readID = ticket
        defer { if readID == ticket { readID = nil } }
        do {
            let next = try await read(cursor)
            guard !Task.isCancelled, readID == ticket, opened, scenePhase == .active else { return }
            page = next
            message = nil
        } catch {
            guard !Task.isCancelled, readID == ticket, opened, scenePhase == .active else { return }
            page = nil
            message = cursor != nil ? "The journal changed or this page is no longer available. Refresh to start again." : "Atlas couldn’t read the action receipts."
        }
    }

    private func reverse(_ row: UndoJournalEntry) async {
        guard !busy, opened, scenePhase == .active, !row.needsOutcomeCheck,
              row.undoActionID != nil, page?.rows.contains(row) == true else { return }
        undoing = true
        let ticket = visibleID
        defer { undoing = false }
        let failure = await undo(row)
        guard !Task.isCancelled, visibleID == ticket, opened, scenePhase == .active else { return }
        let next = try? await read(nil)
        guard visibleID == ticket, opened, scenePhase == .active else { return }
        page = next
        message = failure ?? "Undone."
    }
}
