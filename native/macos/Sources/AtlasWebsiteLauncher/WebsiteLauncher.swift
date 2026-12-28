import AppKit
import Combine
import SwiftUI

@MainActor
final class WebsiteLauncher: ObservableObject {
    static let shared = WebsiteLauncher()

    @Published private(set) var status = "Ready"
    @Published private(set) var isRunning = false
    private var process: Process?

    func start() {
        guard process?.isRunning != true else { return }
        let repo = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("atlas", isDirectory: true)
        let script = repo.appendingPathComponent("scripts/start_atlas.command")
        guard FileManager.default.isExecutableFile(atPath: script.path) else {
            status = "Atlas is not installed in ~/atlas. Run the Mac setup first."
            return
        }

        do {
            let logDirectory = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Logs/Atlas", isDirectory: true)
            try FileManager.default.createDirectory(at: logDirectory, withIntermediateDirectories: true)
            let log = logDirectory.appendingPathComponent("website-launcher.log")
            FileManager.default.createFile(atPath: log.path, contents: nil)
            let output = try FileHandle(forWritingTo: log)
            try output.seekToEnd()

            let child = Process()
            child.executableURL = URL(fileURLWithPath: "/bin/bash")
            child.arguments = [script.path]
            child.currentDirectoryURL = repo
            child.standardInput = FileHandle.nullDevice
            child.standardOutput = output
            child.standardError = output
            child.terminationHandler = { [weak self] finished in
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.isRunning = false
                    self.process = nil
                    self.status = finished.terminationStatus == 0
                        ? "Website stopped"
                        : "Website stopped (see website-launcher.log)"
                }
            }
            try child.run()
            process = child
            isRunning = true
            status = "Starting Atlas Website…"
        } catch {
            status = "Could not start Atlas Website: \(error.localizedDescription)"
        }
    }

    func stop() {
        guard let child = process, child.isRunning else { return }
        status = "Stopping Atlas Website…"
        child.terminate()
    }
}

final class WebsiteAppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated {
            WebsiteLauncher.shared.stop()
        }
    }
}

@main
struct AtlasWebsiteLauncherApp: App {
    @NSApplicationDelegateAdaptor(WebsiteAppDelegate.self) private var appDelegate
    @StateObject private var launcher = WebsiteLauncher.shared

    var body: some Scene {
        WindowGroup {
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 10) {
                    Image(systemName: "globe")
                        .font(.system(size: 28, weight: .medium))
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Atlas Website").font(.title2.weight(.semibold))
                        Text("Your private Atlas website on this Mac").foregroundStyle(.secondary)
                    }
                }
                Divider()
                HStack(spacing: 8) {
                    Circle().fill(launcher.isRunning ? Color.green : Color.secondary).frame(width: 8, height: 8)
                    Text(launcher.status).font(.callout)
                }
                HStack {
                    Button("Start") { launcher.start() }.disabled(launcher.isRunning)
                    Button("Stop") { launcher.stop() }.disabled(!launcher.isRunning)
                    Spacer()
                    Button("Open Website") {
                        NSWorkspace.shared.open(URL(string: "http://127.0.0.1:8765")!)
                    }
                    .disabled(!launcher.isRunning)
                }
                Text("No Terminal window is needed. The website runs locally; closing this app stops its launcher.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            .padding(24)
            .frame(width: 440)
            .task { launcher.start() }
        }
        .defaultSize(width: 440, height: 190)
    }
}
