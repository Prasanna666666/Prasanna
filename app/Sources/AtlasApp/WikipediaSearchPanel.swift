import AtlasKit
import SwiftUI

struct WikipediaSearchPanel: View {
    let hosts: [String]
    let permissionsBusy: Bool
    let read: (WikipediaSearchReview, UUID) async throws -> WebPageView
    let cancel: (UUID) async -> Void
    @Environment(\.scenePhase) private var phase
    @State private var displayed = false
    @State private var query = ""
    @State private var approval: WikipediaSearchReview?
    @State private var reviewing = false
    @State private var result: WebPageView?
    @State private var failure: String?
    @State private var ticket = UUID()
    @State private var work: Task<Void, Never>?

    var body: some View {
        DisclosureGroup("Search English Wikipedia", isExpanded: $displayed) {
            Text("Searches English Wikipedia using only words you type here. Don’t include private information. No account, uploaded file, or saved Atlas record is sent.")
                .font(.caption)
            if hosts.contains(WikipediaSearchReview.host) {
                TextField("Public search words", text: $query).textFieldStyle(.roundedBorder)
                Button("Review search…") {
                    approval = WikipediaSearchReview(query, hosts: hosts)
                    reviewing = approval != nil
                }.disabled(work != nil || phase != .active || permissionsBusy || WikipediaSearchReview(query, hosts: hosts) == nil)
                .confirmationDialog("Send this search to Wikipedia?", isPresented: $reviewing,
                                    titleVisibility: .visible, presenting: approval) { exact in
                    Button("Send public search") { start(exact) }
                    Button("Cancel", role: .cancel) { approval = nil }
                } message: { exact in Text(verbatim: exact.query) }
            } else {
                Text("Allow en.wikipedia.org above before searching.").font(.caption)
            }
            if work != nil {
                ProgressView("Reading the public results…")
                Button("Stop showing results", action: stop)
                    .accessibilityHint("Discards the result, but cannot recall a request already sent.")
            }
            if let failure { StateNotice(text: failure, style: .warning) }
            if let result, phase == .active {
                Text(result.note).font(.caption)
                if !result.retrieved.isEmpty { Text("Retrieved " + result.retrieved).font(.caption) }
                ForEach(result.warnings, id: \.self) { StateNotice(text: $0, style: .warning) }
                ScrollView {
                    Text(verbatim: result.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 220)
            }
        }
        .onChange(of: query) { _, _ in stop() }
        .onChange(of: hosts) { _, _ in stop() }
        .onChange(of: permissionsBusy) { _, busy in if busy { stop() } }
        .onChange(of: displayed) { _, open in if !open { stop(); query = "" } }
        .onChange(of: phase) { _, state in if state != .active { stop(); query = "" } }
        .onDisappear { stop(); query = "" }
    }

    private func start(_ exact: WikipediaSearchReview) {
        guard phase == .active, displayed, !permissionsBusy, work == nil, approval == exact,
              WikipediaSearchReview(query, hosts: hosts) == exact else { return }
        stop()
        let current = ticket
        work = Task { @MainActor in
            defer { if ticket == current { work = nil } }
            guard !Task.isCancelled, ticket == current, phase == .active, displayed else { return }
            do {
                let page = try await read(exact, current)
                guard !Task.isCancelled, ticket == current, phase == .active, displayed,
                      page.domain == WikipediaSearchReview.host else { return }
                result = page
            } catch {
                guard !Task.isCancelled, ticket == current, phase == .active, displayed else { return }
                if case .core(let code)? = error as? AtlasError { failure = WebOutcome.message(forCoreCode: code) }
                else { failure = "Atlas couldn’t read the search results." }
            }
        }
    }

    private func stop() {
        let retiring = ticket
        if work != nil { Task { await cancel(retiring) } }
        ticket = UUID()
        work?.cancel()
        work = nil
        approval = nil
        reviewing = false
        result = nil
        failure = nil
    }
}
