import AppKit
import SwiftUI
import WebKit

/// The Mac app's window shows the website's own pages, so the two are one set of screens (owner, 1 Jan 2027).
/// It starts the website the same way "Atlas Website" does, without opening a browser, and signs in with the link the website printed.
@MainActor
struct AtlasWebWindow: View {
    @State private var link: URL?
    @State private var failed = false

    var body: some View {
        Group {
            if let link {
                AtlasWebView(link: link)
            } else if failed {
                VStack(spacing: 12) {
                    Text("Atlas's pages did not start.").foregroundStyle(.secondary)
                    Button("Try again") { Task { await start() } }.keyboardShortcut(.defaultAction)
                }
            } else {
                Text("Opening").foregroundStyle(.secondary)
            }
        }
        .frame(minWidth: 900, maxWidth: .infinity, minHeight: 640, maxHeight: .infinity)
        .task { await start() }
    }

    private func start() async {
        failed = false
        link = await Task.detached(priority: .userInitiated) { Self.startWebsite() }.value
        failed = link == nil
    }

    private nonisolated static func startWebsite() -> URL? {
        let home = NSHomeDirectory()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: home + "/Applications/Atlas Website.app/Contents/MacOS/AtlasWebsite")
        process.environment = ProcessInfo.processInfo.environment.merging(
            ["ATLAS_NO_BROWSER": "1", "PYTHONUNBUFFERED": "1"]) { _, new in new }
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return nil }
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { return nil }
        let log = home + "/Library/Application Support/Atlas/website/website.log"
        for _ in 0..<20 {
            if let text = try? String(contentsOfFile: log, encoding: .utf8),
               let found = text.range(of: "http://127\\.0\\.0\\.1:8765/\\?token=[A-Za-z0-9_-]+", options: [.regularExpression, .backwards]) {
                return URL(string: String(text[found]))
            }
            Thread.sleep(forTimeInterval: 0.5)
        }
        return nil
    }
}

/// A web view for this Mac's own website only: anything elsewhere (a link, Google's sign-in) opens in the browser.
struct AtlasWebView: NSViewRepresentable {
    let link: URL

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> WKWebView {
        let view = WKWebView()
        view.navigationDelegate = context.coordinator
        view.uiDelegate = context.coordinator
        view.load(URLRequest(url: link))
        return view
    }

    func updateNSView(_ view: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
        private func isOurs(_ url: URL?) -> Bool { url?.host == "127.0.0.1" && url?.port == 8765 }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if isOurs(action.request.url) { return decisionHandler(.allow) }
            if let url = action.request.url, ["http", "https", "mailto"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }

        func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                     decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
            let header = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
            decisionHandler(header.hasPrefix("attachment") ? .download : .allow)
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            download.delegate = self
        }

        func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                      completionHandler: @escaping (URL?) -> Void) {
            let panel = NSSavePanel()
            panel.nameFieldStringValue = suggestedFilename
            completionHandler(panel.runModal() == .OK ? panel.url : nil)
        }

        /// Choosing a file to attach or add.
        func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                     completionHandler: @escaping ([URL]?) -> Void) {
            let panel = NSOpenPanel()
            panel.allowsMultipleSelection = parameters.allowsMultipleSelection
            completionHandler(panel.runModal() == .OK ? panel.urls : nil)
        }

        /// A link that asks for a new window opens in the browser.
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
                     windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = action.request.url, !isOurs(url) { NSWorkspace.shared.open(url) }
            return nil
        }
    }
}
