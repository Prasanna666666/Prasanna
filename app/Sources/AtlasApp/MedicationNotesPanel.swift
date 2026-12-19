import AtlasKit
import SwiftUI

struct MedicationNotesPanel: View {
    let read: (String?) async throws -> MedicationLog
    let save: ([String: String]) async throws -> Void
    let remove: (String) async throws -> Void
    @Environment(\.scenePhase) private var scenePhase
    @State private var visible = false
    @State private var generation = UUID()
    @State private var log: MedicationLog?
    @State private var name = ""
    @State private var note = ""
    @State private var entryID = UUID().uuidString
    @State private var date = Date()
    @State private var busy = false
    @State private var notice: String?
    @State private var opened = false
    @State private var removing: MedicationLog.Entry?

    var body: some View {
        DisclosureGroup("Medication notes", isExpanded: $opened) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Keep your own dated notes on this Mac. Unsaved text clears when you close this section. Atlas doesn’t suggest medicines, doses or when to take them.")
                    .font(TextStyle.caption)
                TextField("Medication name as you know it", text: $name)
                TextField("Your note (optional)", text: $note)
                DatePicker("When recorded", selection: $date, in: ...Date())
                HStack {
                    Button("Save note") { Task { await add() } }.disabled(!valid)
                    Button("Refresh") { Task { await refresh() } }
                }
                if let notice { StateNotice(text: notice, style: .warning) }
                if busy { ProgressView() }
                if let log {
                    if log.entries.isEmpty { Text("No medication notes yet.") }

                    if !log.summary.isEmpty {
                        DisclosureGroup("Summary of loaded notes") {
                            Text("Source: notes you entered. A note isn’t a confirmed dose or a current medicine list.")
                                .font(TextStyle.caption)
                            if log.hasEarlier { Text("Earlier notes aren’t included yet.").font(TextStyle.caption) }
                            ForEach(log.summary) { summary in
                                VStack(alignment: .leading) {
                                    Text(summary.label).font(TextStyle.headline)
                                    Text("Notes: \(summary.noteCount). Latest recorded \(summary.latestRecordedAt.formatted(date: .abbreviated, time: .omitted)).")
                                        .font(TextStyle.caption)
                                }.accessibilityElement(children: .combine)
                            }
                        }
                    }

                    ForEach(log.entries) { entry in
                        HStack(alignment: .top) {
                            VStack(alignment: .leading) {
                                Text(entry.name).font(TextStyle.headline)
                                Text(entry.recordedAt.formatted(date: .abbreviated, time: .shortened)).font(TextStyle.caption)
                                if !entry.note.isEmpty { Text(entry.note) }
                            }
                            Spacer()
                            Button("Remove…", role: .destructive) { removing = entry }
                                .accessibilityLabel("Remove note for " + entry.name)
                        }
                    }
                    if log.hasEarlier { Button("Load earlier notes") { Task { await loadEarlier() } } }
                }
            }.disabled(busy)
        }
        .onAppear { visible = true }
        .onDisappear { visible = false; clear() }
        .onChange(of: opened) { _, open in if !open { clear() } }
        .onChange(of: scenePhase) { _, phase in
            if phase == .background { opened = false; clear() }
        }
        .task(id: opened) { if opened { await refresh() } }
        .confirmationDialog("Remove this medication note?", isPresented: Binding(
            get: { removing != nil }, set: { if !$0 { removing = nil } }
        )) {
            if let entry = removing { Button("Remove note", role: .destructive) { Task { await delete(entry.id) } } }
        }
        .onChange(of: name) { entryID = UUID().uuidString }
        .onChange(of: note) { entryID = UUID().uuidString }
        .onChange(of: date) { entryID = UUID().uuidString }
    }

    private var valid: Bool {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return (1...120).contains(trimmed.unicodeScalars.count) && note.unicodeScalars.count <= 300
    }

    private func clear() {
        generation = UUID()
        log = nil
        removing = nil
        name = ""; note = ""; date = Date(); entryID = UUID().uuidString
        notice = nil
        busy = false
    }

    private func isCurrent(_ ticket: UUID) -> Bool {
        visible && opened && generation == ticket && scenePhase != .background && !Task.isCancelled
    }

    private func refresh() async {
        let ticket = generation
        guard !busy, isCurrent(ticket) else { return }
        busy = true
        defer { if generation == ticket { busy = false } }
        await reread(ticket, failure: "Atlas couldn’t read the medication notes.")
    }

    private func add() async {
        let ticket = generation
        guard !busy, valid, isCurrent(ticket) else { return }
        busy = true
        defer { if generation == ticket { busy = false } }
        let entry = ["id": entryID, "name": name, "note": note, "recorded_at": ISO8601DateFormatter().string(from: date)]
        do {
            try await save(entry)
            guard isCurrent(ticket) else { return }
            name = ""; note = ""; date = Date(); entryID = UUID().uuidString
        } catch { if isCurrent(ticket) { notice = "Atlas couldn’t confirm the note was saved. Refresh or try again." }; return }
        await reread(ticket)
    }

    private func delete(_ id: String) async {
        let ticket = generation
        guard !busy, isCurrent(ticket) else { return }
        busy = true
        defer { if generation == ticket { busy = false } }
        do { try await remove(id) }
        catch { if isCurrent(ticket) { notice = "Atlas couldn’t confirm the note was removed. Refresh to check." }; return }
        await reread(ticket)
    }

    private func loadEarlier() async {
        let ticket = generation
        guard !busy, isCurrent(ticket), let current = log, let cursor = current.entries.last?.id else { return }
        busy = true
        defer { if generation == ticket { busy = false } }
        do {
            let earlier = try await read(cursor)
            let combined = try current.appending(earlier)
            if isCurrent(ticket) { log = combined; notice = nil }
        } catch { if isCurrent(ticket) { notice = "Atlas couldn’t load earlier notes. Refresh to see the current list." } }
    }

    private func reread(_ ticket: UUID, failure: String = "Refresh to see your updated medication notes.") async {
        guard isCurrent(ticket) else { return }
        do { let fetched = try await read(nil); if isCurrent(ticket) { log = fetched; notice = nil } }
        catch { if isCurrent(ticket) { log = nil; notice = failure } }
    }
}
