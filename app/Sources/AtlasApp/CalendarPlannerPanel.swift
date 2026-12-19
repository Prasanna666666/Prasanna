import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

struct CalendarPlannerPanel: View {
    private struct BlockExport: FileDocument {
        static var calendarType: UTType { UTType(filenameExtension: "ics") ?? .data }
        static var readableContentTypes: [UTType] { [calendarType] }
        let content: String
        init(_ content: String) { self.content = content }
        init(configuration: ReadConfiguration) throws { throw CocoaError(.fileReadUnsupportedScheme) }
        func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
            FileWrapper(regularFileWithContents: Data(content.utf8))
        }
    }


    private struct NativeReview: Equatable {
        let request: UUID
        let slot: CalendarWindows.Slot
        let target: LocalCalendarTargets.Target
        let grant: String
        let title: String
    }

    let accessStamp: [String]
    let appleAvailable: Bool
    let plan: (Date, Date, Int, Bool) async throws -> CalendarWindows
    let nativeCalendars: () async -> LocalCalendarTargets?
    let addNative: (String, String, String, Date, Date, UUID) async -> Bool
    let add: (RecordDraft) async -> Bool
    @Environment(\.scenePhase) private var scene
    @State private var start = Date().addingTimeInterval(3_600)
    @State private var end = Date().addingTimeInterval(8 * 3_600)
    @State private var duration = 30
    @State private var includeApple = false
    @State private var candidate: CalendarWindows?
    @State private var chosen: CalendarWindows.Slot?
    @State private var title = "Focus block"
    @State private var pending: UUID?
    @State private var notice: String?
    @State private var saving = false
    @State private var includeExportTitle = false
    @State private var exporting = false
    @State private var export: BlockExport?
    @State private var appleTargets: LocalCalendarTargets?
    @State private var selectedAppleCalendar: String?
    @State private var confirmsAppleSave = false
    @State private var appleReview: NativeReview?
    @State private var appleTargetRequest: UUID?

    var body: some View {
        DisclosureGroup("Find time in my calendar") {
            VStack(alignment: .leading, spacing: Space.sm) {
                DatePicker("From", selection: $start)
                DatePicker("Until", selection: $end)
                Picker("Length", selection: $duration) {
                    ForEach([15, 30, 45, 60, 90, 120], id: \.self) { Text("\($0) minutes").tag($0) }
                }
                if appleAvailable { Toggle("Also check my enabled Apple Calendar", isOn: $includeApple) }
                Button("Check for time") { Task { await prepare() } }.disabled(start >= end || pending != nil || saving)
                if pending != nil { ProgressView("Checking the selected calendars…") }
                if let notice { Text(notice).font(.caption) }
                if let candidate {
                    if candidate.state == "incomplete" {
                        StateNotice(text: "Some calendar times couldn’t be checked. Atlas hasn’t confirmed a free window.")
                    } else {
                        Text(candidate.basis == "atlas_and_apple" ? "Checked Atlas records and the enabled Apple Calendar." : "Checked only your local Atlas calendar. Other calendars aren’t included.").font(.caption)
                        if candidate.windows.isEmpty { Text("No matching windows in the selected range.") }
                        ForEach(candidate.windows) { slot in
                            if let dates = slot.dates {
                                Button("\(dates.start.formatted()) to \(dates.end.formatted(date: .omitted, time: .shortened))") {
                                    clearNativeReview()
                                    chosen = slot
                                    includeExportTitle = false
                                }
                            }
                        }
                        if candidate.more { Text("Showing the first 12 windows. Narrow the dates to see others.").font(.caption) }
                    }
                }
                if let chosen, let dates = chosen.dates {
                    Text("Local draft: \(dates.start.formatted()) to \(dates.end.formatted(date: .omitted, time: .shortened))")
                    TextField("Calendar block title", text: $title)
                    Button("Save this block to the Atlas calendar") { Task { await submit(chosen) } }
                        .disabled(saving || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || title.unicodeScalars.count > 100)
                    Text("Saving creates a local event only. No invitation is sent, and no time is reserved outside Atlas.").font(.caption)
                    DisclosureGroup("Calendar file") {
                        Toggle("Include this block’s title", isOn: $includeExportTitle)
                        Button("Save tentative calendar file…") { prepareExport(chosen) }
                        Text("Exports one tentative, non-blocking slot. Atlas doesn’t import it, send invitations or confirm the time is still free.").font(.caption)
                    }.disabled(exporting)
                    if appleAvailable { localAppleControls(chosen) }
                }
            }
            .disabled(saving)
        }
        .onChange(of: start) { _, _ in reset() }
        .onChange(of: end) { _, _ in reset() }
        .onChange(of: duration) { _, _ in reset() }
        .onChange(of: title) { _, _ in clearNativeReview() }
        .onChange(of: selectedAppleCalendar) { _, _ in clearNativeReview() }
        .onChange(of: includeApple) { _, _ in reset() }
        .onChange(of: accessStamp) { _, _ in if !appleAvailable { includeApple = false }; reset(); clearExport() }
        .onChange(of: scene) { _, phase in
            if phase != .active { reset() }
            if phase == .background { clearExport() }
        }
        .fileExporter(isPresented: $exporting, document: export, contentType: BlockExport.calendarType,
                      defaultFilename: "Atlas calendar block.ics") { outcome in
            clearExport()
            if scene == .active {
                switch outcome {
                case .success: notice = "Saved a tentative calendar file. It hasn’t been imported."
                case .failure: notice = "Atlas couldn’t confirm the file was saved."
                }
            }
        }
        .onDisappear(perform: clearExport)
    }

    private func reset() {
        pending = nil
        candidate = nil
        chosen = nil
        notice = nil
        appleTargets = nil
        selectedAppleCalendar = nil
        appleTargetRequest = nil
        clearNativeReview()
    }

    private func clearNativeReview() {
        appleReview = nil
        confirmsAppleSave = false
    }

    private func prepare() async {
        guard pending == nil, !saving, scene == .active else { return }
        reset()
        let token = UUID()
        pending = token
        defer { if pending == token { pending = nil } }
        do {
            let result = try await plan(start, end, duration, includeApple)
            if pending == token, scene == .active { candidate = result }
        } catch {
            if pending == token { notice = "Atlas couldn’t check those dates. Choose a forward window of at most seven days." }
        }
    }

    private func localAppleControls(_ slot: CalendarWindows.Slot) -> some View {
        DisclosureGroup("Local Apple Calendar") {
            Button("Choose an On My Mac calendar") { Task { await loadNativeCalendars() } }
                .disabled(appleTargetRequest != nil || saving || scene != .active)
            if let appleTargets {
                if appleTargets.calendars.isEmpty { Text("No writable local calendar supports non-blocking entries.").font(.caption) }
                else {
                    Picker("Local calendar", selection: $selectedAppleCalendar) {
                        Text("Choose one").tag(nil as String?)
                        ForEach(appleTargets.calendars) { item in Text(item.label).tag(Optional(item.id)) }
                    }
                    Button("Review save to Apple Calendar…") { reviewAppleBlock(slot) }
                        .disabled(selectedAppleCalendar == nil || saving || scene != .active || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        .confirmationDialog("Save the selected block on this Mac?", isPresented: $confirmsAppleSave,
                                            titleVisibility: .visible, presenting: appleReview) { review in
                            Button("Save local Apple Calendar block") { Task { await saveAppleBlock(review) } }
                            Button("Cancel", role: .cancel) { clearNativeReview() }
                        } message: { review in
                            if let dates = review.slot.dates {
                                Text("\(review.title) in \(review.target.label)\n\(dates.start.formatted()) to \(dates.end.formatted())\nNo cloud calendar or invitations are used.")
                            }
                        }
                }
            }
        }
    }

    private func loadNativeCalendars() async {
        guard appleAvailable, scene == .active, appleTargetRequest == nil else { return }
        let token = UUID(), stamp = accessStamp
        appleTargetRequest = token
        appleTargets = nil
        selectedAppleCalendar = nil
        let result = await nativeCalendars()
        guard appleTargetRequest == token, accessStamp == stamp, scene == .active else { return }
        appleTargetRequest = nil
        appleTargets = result
        if result == nil { notice = "Atlas couldn’t confirm access to a local Apple calendar." }
    }

    private func reviewAppleBlock(_ slot: CalendarWindows.Slot) {
        guard scene == .active, appleAvailable, !saving, chosen == slot, candidate?.state == "ready",
              candidate?.windows.contains(slot) == true, let appleTargets, let selectedAppleCalendar,
              let target = appleTargets.calendars.first(where: { $0.id == selectedAppleCalendar }) else { return }
        let label = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...100).contains(label.unicodeScalars.count) else { return }
        appleReview = NativeReview(request: UUID(), slot: slot, target: target, grant: appleTargets.grant, title: label)
        confirmsAppleSave = true
    }

    private func saveAppleBlock(_ review: NativeReview) async {
        guard scene == .active, appleAvailable, !saving, appleReview == review, chosen == review.slot,
              candidate?.state == "ready", candidate?.windows.contains(review.slot) == true,
              let dates = review.slot.dates, let appleTargets, appleTargets.grant == review.grant,
              selectedAppleCalendar == review.target.id, appleTargets.calendars.contains(review.target),
              title.trimmingCharacters(in: .whitespacesAndNewlines) == review.title else { return }
        clearNativeReview()
        saving = true
        defer { saving = false }
        let saved = await addNative(review.target.id, review.grant, review.title, dates.start, dates.end, review.request)
        guard scene == .active else { return }
        if saved { reset() }
        notice = saved ? "Saved to your local Apple Calendar. No invitation was sent."
            : "Atlas couldn’t confirm the save. Check the chosen calendar before retrying."
    }

    private func prepareExport(_ slot: CalendarWindows.Slot) {
        guard scene == .active, !saving, !exporting, chosen == slot, candidate?.state == "ready", candidate?.windows.contains(slot) == true,
              let dates = slot.dates,
              let file = OfflineTripSummary.calendarBlockFile(start: dates.start, end: dates.end,
                                                              title: includeExportTitle ? title : nil) else { return }
        export = BlockExport(file)
        exporting = true
    }

    private func clearExport() {
        export = nil
        exporting = false
        includeExportTitle = false
    }

    private func submit(_ slot: CalendarWindows.Slot) async {
        guard !saving, scene == .active, let dates = slot.dates else { return }
        saving = true
        defer { saving = false }
        var draft = RecordDraft(domain: .calendar)
        draft.title = title
        draft.starts = dates.start
        draft.ends = dates.end
        let saved = await add(draft)
        guard scene == .active else { return }
        reset()
        notice = saved ? "Added to your Atlas calendar. No invitation was sent." : "Atlas couldn’t confirm the save. Check your calendar before retrying."
    }
}
