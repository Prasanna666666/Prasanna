import AppKit
import AtlasKit
import SwiftUI

struct TripPackingPanel: View {
    let save: ([TripPacking.Item], OwnRecord) async -> String?
    let trip: OwnRecord
    let preview: (URL, String, String, String, Bool) async throws -> [TripPacking.Item]
    @State private var draft: [TripPacking.Item]
    @State private var itemName = ""
    @State private var busy = false
    @State private var notice: String?

    init(trip: OwnRecord, save: @escaping ([TripPacking.Item], OwnRecord) async -> String?,
         preview: @escaping (URL, String, String, String, Bool) async throws -> [TripPacking.Item]) {
        self.trip = trip
        self.save = save
        self.preview = preview
        _draft = State(initialValue: TripPacking.items(in: trip))
    }

    var body: some View {
        let savedWire = trip.fields["packing_checklist"] ?? ""
        let original = TripPacking.decode(savedWire)
        let packed = draft.filter(\.packed).count
        let validName = itemName.trimmingCharacters(in: .whitespacesAndNewlines)
        DisclosureGroup("Packing list · \(packed) of \(draft.count) packed") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Private to this Mac. Add up to \(TripPacking.maxItems) items, then save the checklist.").font(.caption)
                ForEach($draft) { $item in
                    let id = item.id
                    HStack {
                        Toggle(item.label, isOn: $item.packed).toggleStyle(.checkbox)
                        Spacer()
                        Button("Remove") { draft.removeAll { $0.id == id } }
                            .accessibilityLabel("Remove " + item.name)
                    }
                }
                HStack {
                    TextField("Packing item", text: $itemName)
                    Button("Add item") {
                        draft.append(.init(name: validName))
                        itemName = ""
                    }.disabled(!TripPacking.validName(validName) || draft.count >= TripPacking.maxItems)
                }
                if draft.isEmpty && savedWire.isEmpty {
                    LegacyPackingImport(trip: trip, read: preview) { draft = $0 }
                }
                if original == nil {
                    StateNotice(text: "Atlas couldn’t read the original packing list. Nothing will replace it here.", style: .warning)
                } else if TripPacking.wire(draft) == nil {
                    StateNotice(text: "This packing list is too large to save as one change. Remove some items to continue.", style: .warning)
                }
                Button("Save packing list") {
                    let snapshot = draft
                    busy = true
                    Task {
                        notice = await save(snapshot, trip)
                        busy = false
                    }
                }.disabled(original == nil || draft == (original ?? []) || !validName.isEmpty || TripPacking.wire(draft) == nil)
                if let notice { StateNotice(text: notice, style: .warning) }
            }.disabled(busy)
        }
    }
}

private struct LegacyPackingImport: View {
    let read: (URL, String, String, String, Bool) async throws -> [TripPacking.Item]
    let use: ([TripPacking.Item]) -> Void
    @Environment(\.scenePhase) private var phase
    @State private var place: String
    @State private var day: String
    @State private var key = ""
    @State private var sealed = false
    @State private var file: URL?
    @State private var request: UUID?
    @State private var found: [TripPacking.Item] = []
    @State private var failure: String?

    init(trip: OwnRecord, read: @escaping (URL, String, String, String, Bool) async throws -> [TripPacking.Item],
         use: @escaping ([TripPacking.Item]) -> Void) {
        self.read = read
        self.use = use
        _place = State(initialValue: trip.title)
        _day = State(initialValue: String((trip.fields["starts"] ?? "").prefix(10)))
    }

    var body: some View {
        DisclosureGroup("Bring in a packing list from the old Library") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Choose an offline Library export or sealed Atlas vault. Enter the old trip’s place and first day. Nothing is imported until you save the list.").font(.caption)
                TextField("Old trip place", text: $place)
                TextField("Old first day (YYYY-MM-DD)", text: $day)
                Toggle("This is a sealed Atlas vault", isOn: $sealed)
                SecureField(sealed ? "Vault passphrase" : "Legacy database key, if encrypted", text: $key)
                Button(file == nil ? "Choose an offline export…" : "Change the offline export…", action: choose)
                Button("Check this old trip", action: check).disabled(file == nil || place.isEmpty || day.isEmpty || (sealed && key.isEmpty))
                if request != nil { ProgressView("Checking the old list…") }
                if !found.isEmpty {
                    Text("Found \(found.count) items, \(found.filter(\.packed).count) marked packed.").font(.caption)
                    Button("Put these items in the editor") { use(found); clear() }
                    Text("Review the items, then choose Save packing list. The old database isn’t changed.").font(.caption)
                }
                if let failure { StateNotice(text: failure, style: .warning) }
            }
            .disabled(request != nil || phase != .active)
        }
        .onChange(of: place) { invalidateResult() }
        .onChange(of: day) { invalidateResult() }
        .onChange(of: key) { if request == nil { invalidateResult() } }
        .onChange(of: sealed) { key = ""; invalidateResult() }
        .onChange(of: phase) { if phase != .active { clear() } }
        .onDisappear { clear() }
    }

    private func choose() {
        let picker = NSOpenPanel()
        picker.canChooseDirectories = false
        picker.allowsMultipleSelection = false
        picker.prompt = "Choose export"
        if picker.runModal() == .OK { file = picker.url; key = ""; invalidateResult() }
    }

    private func check() {
        guard request == nil, phase == .active, let file else { return }
        let token = UUID(), oldPlace = place, oldDay = day, unlock = key, isSealed = sealed
        key = ""
        request = token
        found = []
        failure = nil
        Task {
            defer { if request == token { request = nil } }
            do {
                let readback = try await read(file, oldPlace, oldDay, unlock, isSealed)
                guard request == token, phase == .active else { return }
                found = readback
                if found.isEmpty { failure = "That place and date did not match a packing list in this export." }
            } catch {
                if request == token && phase == .active {
                    failure = (error as? AtlasError)?.message ?? "Atlas couldn’t read the old list. Nothing was imported."
                }
            }
        }
    }

    private func invalidateResult() { found = []; failure = nil }
    private func clear() { request = nil; file = nil; key = ""; invalidateResult() }
}
