import AtlasKit
import SwiftUI

struct WellnessPlanPanel: View {
    let read: () async throws -> WellnessPlan
    let save: (WellnessPlan) async throws -> WellnessPlan
    @Environment(\.scenePhase) private var scenePhase
    @State private var opened = false
    @State private var draft: WellnessPlan?
    @State private var saved: WellnessPlan?
    @State private var work: Task<Void, Never>?
    @State private var notice: String?

    var body: some View {
        DisclosureGroup("Meal and fitness plan", isExpanded: $opened) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Write your own plan. It stays in the private Health store on this Mac and isn’t used for advice or search.")
                    .font(TextStyle.caption)
                if let draft {
                    editor("Meal plan", text: binding(\.meals))
                    if draft.meals.isEmpty {
                        Button("Add meal planning prompts") { self.draft?.addPrompts(.meals) }.disabled(work != nil)
                    }
                    editor("Fitness plan", text: binding(\.fitness))
                    if draft.fitness.isEmpty {
                        Button("Add fitness planning prompts") { self.draft?.addPrompts(.movement) }.disabled(work != nil)
                    }
                    if !draft.valid { StateNotice(text: "Shorten each field to 4,000 characters and at most 8 KB.") }
                    Button("Save plan") { start(replace: draft) }
                        .disabled(!draft.valid || draft == saved || work != nil)
                }
                Button(draft == nil ? "Load plan" : "Reload saved plan") { start(replace: nil) }
                    .disabled(work != nil || (draft != nil && draft != saved))
                if draft != nil && draft != saved {
                    Button("Revert unsaved edits") { draft = saved; notice = nil }.disabled(work != nil)
                }
                if work != nil { ProgressView() }
                if let notice { StateNotice(text: notice) }
            }
        }
        .onChange(of: opened) { if opened { start(replace: nil) } else { clear() } }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { clear(); opened = false }
        }
        .onDisappear(perform: clear)
    }

    private func editor(_ label: String, text: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(label).font(TextStyle.headline)
            TextEditor(text: text).frame(minHeight: 75)
                .accessibilityLabel(label).disabled(work != nil)
        }
    }

    private func binding(_ key: WritableKeyPath<WellnessPlan, String>) -> Binding<String> {
        Binding(get: { draft?[keyPath: key] ?? "" }, set: { draft?[keyPath: key] = $0 })
    }

    private func clear() {
        work?.cancel()
        work = nil
        draft = nil
        saved = nil
        notice = nil
    }

    private func start(replace: WellnessPlan?) {
        guard opened, scenePhase == .active, work == nil else { return }
        notice = nil
        work = Task { @MainActor in
            defer { if !Task.isCancelled { work = nil } }
            do {
                let current: WellnessPlan
                if let replace { current = try await save(replace) } else { current = try await read() }
                guard !Task.isCancelled, opened, scenePhase == .active else { return }
                draft = current
                saved = current
                if replace != nil { notice = "Plan saved. Empty fields remove that part of your current plan." }
            } catch {
                guard !Task.isCancelled, opened, scenePhase == .active else { return }
                notice = replace == nil ? "Atlas couldn’t load the plan." : "Atlas couldn’t confirm the save. Your edits are still here. To check for another saved version, revert and reload."
            }
        }
    }
}
