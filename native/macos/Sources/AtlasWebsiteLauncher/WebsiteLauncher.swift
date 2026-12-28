import AppKit
import Combine
import Foundation
import Darwin
import SwiftUI

@MainActor
final class WebsiteLauncher: ObservableObject {
    static let shared = WebsiteLauncher()

    @Published private(set) var status = "Ready"
    @Published private(set) var isRunning = false
    @Published private(set) var websiteReady = false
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
                    self.websiteReady = false
                    self.process = nil
                    self.status = finished.terminationStatus == 0
                        ? "Website stopped"
                        : "Website stopped (see website-launcher.log)"
                }
            }
            try child.run()
            process = child
            isRunning = true
            websiteReady = false
            status = "Starting Atlas Website…"
            Task { await waitUntilReady() }
        } catch {
            status = "Could not start Atlas Website: \(error.localizedDescription)"
        }
    }

    func stop() {
        guard let child = process, child.isRunning else { return }
        status = "Stopping Atlas Website…"
        websiteReady = false
        // The shell launcher owns the website and may have started a Core child.
        // Stop the complete descendant tree so no web server is orphaned when this app quits.
        for pid in Self.descendants(of: child.processIdentifier).reversed() {
            _ = kill(pid, SIGTERM)
        }
        child.terminate()
    }

    private func waitUntilReady() async {
        let url = URL(string: "http://127.0.0.1:8765/")!
        for _ in 0..<180 {
            guard isRunning else { return }
            do {
                var request = URLRequest(url: url)
                request.timeoutInterval = 2
                let (_, response) = try await URLSession.shared.data(for: request)
                if let http = response as? HTTPURLResponse, (200..<400).contains(http.statusCode) {
                    websiteReady = true
                    status = "Website running"
                    return
                }
            } catch {
                // First-run setup can take several minutes; keep waiting while its launcher is alive.
            }
            try? await Task.sleep(nanoseconds: 1_000_000_000)
        }
        if isRunning && !websiteReady {
            status = "Still starting; check website-launcher.log"
        }
    }

    private static func descendants(of root: pid_t) -> [pid_t] {
        let command = Process()
        let pipe = Pipe()
        command.executableURL = URL(fileURLWithPath: "/bin/ps")
        command.arguments = ["-axo", "pid=,ppid="]
        command.standardOutput = pipe
        command.standardError = FileHandle.nullDevice
        do { try command.run() } catch { return [] }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        command.waitUntilExit()

        var children: [pid_t: [pid_t]] = [:]
        for line in (String(data: data, encoding: .utf8) ?? "").split(separator: "\n") {
            let fields = line.split(whereSeparator: { $0 == " " || $0 == "\t" })
            guard fields.count == 2, let pid = pid_t(fields[0]), let parent = pid_t(fields[1]) else { continue }
            children[parent, default: []].append(pid)
        }

        func walk(_ parent: pid_t, into result: inout [pid_t], visited: inout Set<pid_t>) {
            for child in children[parent, default: []] where visited.insert(child).inserted {
                result.append(child)
                walk(child, into: &result, visited: &visited)
            }
        }
        var result: [pid_t] = []
        var visited: Set<pid_t> = [root]
        walk(root, into: &result, visited: &visited)
        return result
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
                    .disabled(!launcher.websiteReady)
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
