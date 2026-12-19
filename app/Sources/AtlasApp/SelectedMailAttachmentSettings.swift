import AtlasKit
import SwiftUI

struct SelectedMailAttachmentSettings: View {
    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var phase
    @State private var access: SelectedMailAttachmentAccess?
    @State private var changing = false
    @State private var notice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            if let access {
                Toggle("Allow previewing selected Mail attachments for this session", isOn: Binding(
                    get: { access.enabled },
                    set: { enabled in Task { await refresh(enabled) } }
                )).disabled(changing || phase != .active || (!access.mailAccess && !access.enabled))
                if !access.mailAccess { Text("Turn on Mail first.").font(.caption) }
                Text("Atlas opens only the attachment you choose. It stays out of Ask and search. Permission turns off when Atlas restarts.")
                    .font(TextStyle.caption)
            } else if changing {
                ProgressView("Checking attachment access…")
            } else {
                Button("Check Mail attachment access") { Task { await refresh() } }.disabled(phase != .active)
            }
            if let notice { StateNotice(text: notice) }
        }
        .task { await refresh() }
        .onChange(of: phase) { _, state in
            if state != .active { access = nil }
            else { Task { await refresh() } }
        }
    }

    private func refresh(_ enabled: Bool? = nil) async {
        guard phase == .active, !changing else { return }
        changing = true
        notice = nil
        defer { changing = false }
        do {
            let current = try await model.manageSelectedMailAttachments(enabled)
            guard !Task.isCancelled, phase == .active else { return }
            access = current
        } catch {
            guard !Task.isCancelled, phase == .active else { return }
            access = nil
            notice = "Atlas couldn’t confirm the attachment setting. Check access before trying again."
        }
    }
}
