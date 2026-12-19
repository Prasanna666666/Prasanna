import AppKit
import AtlasKit
import SwiftUI

/// A foreground navigation shortcut, not an app-automation grant.
struct LocalAppHandoff: View {
    @Environment(\.scenePhase) private var phase
    @State private var notice: String?
    let allowed: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Menu("Open a Mac app") {
                ForEach(LocalAppTarget.allCases) { target in
                    Button(target.title) { open(target) }
                }
            }
            .disabled(!allowed || phase != .active)
            .accessibilityHint("Opens a built-in app only. Atlas doesn’t read or change anything there.")
            if let notice { StateNotice(text: notice) }
        }
        .onChange(of: allowed) { _, current in if !current { notice = nil } }
        .onChange(of: phase) { _, current in if current != .active { notice = nil } }
    }

    @MainActor private func open(_ target: LocalAppTarget) {
        guard allowed, phase == .active, NSApplication.shared.isActive else { return }
        let location = URL(fileURLWithPath: target.expectedPath, isDirectory: true).resolvingSymlinksInPath()
        guard target.matchesSystemApp(location: location, identifier: Bundle(url: location)?.bundleIdentifier),
              allowed, phase == .active, NSApplication.shared.isActive else {
            notice = "Atlas couldn’t find the built-in \(target.title) app."
            return
        }
        notice = NSWorkspace.shared.open(location) ? nil : "Atlas couldn’t open \(target.title)."
    }
}
