import AtlasKit
import SwiftUI

struct ReversiblePolicyPanel: View {
    let apply: (Bool?) async throws -> Bool
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var preference: Bool?
    @State private var request: UUID?
    @State private var issue: String?

    var body: some View {
        DisclosureGroup("Reversible changes", isExpanded: $expanded) {
            Text("Turning this off blocks new changes to your records and linked services that Atlas could otherwise undo. It doesn’t undo past changes or change what needs approval.")
                .font(.caption)
            if let preference {
                Toggle("Allow new reversible changes", isOn: Binding(
                    get: { preference }, set: { next in Task { await refresh(next) } }
                )).disabled(request != nil || scenePhase != .active)
            } else if request == nil {
                Button("Check current setting") { Task { await refresh(nil) } }
            }
            if request != nil { ProgressView() }
            if let issue { StateNotice(text: issue, style: .warning) }
        }
        .task(id: expanded) { if expanded { await refresh(nil) } }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active && expanded { Task { await refresh(nil) } }
            else if phase != .active { clear() }
        }
        .onChange(of: expanded) { _, open in if !open { clear() } }
        .onDisappear { clear() }
    }

    private func refresh(_ enabled: Bool?) async {
        guard expanded, scenePhase == .active, request == nil else { return }
        let current = UUID()
        request = current; issue = nil
        defer { if request == current { request = nil } }
        do {
            let state = try await apply(enabled)
            if request == current, expanded, scenePhase == .active { preference = state }
        } catch {
            if request == current {
                preference = nil
                issue = "Atlas couldn’t confirm the current setting. Check it before making another change."
            }
        }
    }

    private func clear() { request = nil; preference = nil; issue = nil }
}
