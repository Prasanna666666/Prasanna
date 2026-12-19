import AtlasKit
import SwiftUI

/// A deliberate, sequential two-page workflow. It never follows links or interprets page text as instructions.
struct WebPageComparePanel: View {
    let hosts: [String]
    let permissionsBusy: Bool
    let read: (String) async throws -> WebPageView
    @Environment(\.scenePhase) private var phase
    @State private var displayed = false
    @State private var first = ""
    @State private var second = ""
    @State private var pages: [WebPageView] = []
    @State private var message: String?
    @State private var work: Task<Void, Never>?
    @State private var ticket = UUID()

    var body: some View {
        DisclosureGroup("Compare two public pages", isExpanded: $displayed) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Atlas requests the two allowed addresses you enter, one at a time, and follows redirects only on the same site. It does not check whether the claims are true.")
                    .font(.caption)
                TextField("First HTTPS page address", text: $first)
                TextField("Second HTTPS page address", text: $second)
                if !first.isEmpty, let problem = WebOutcome.problem(address: first, hosts: hosts) { Text(problem).font(.caption) }
                if !second.isEmpty, let problem = WebOutcome.problem(address: second, hosts: hosts) { Text(problem).font(.caption) }
                if let one = canonical(first), let two = canonical(second), one == two {
                    Text("Choose two different pages. A different fragment does not make a new page.").font(.caption)
                }
                AdaptiveControlRow {
                    Button("Read both pages", action: start).disabled(work != nil || candidates == nil || phase != .active || permissionsBusy)
                    if work != nil {
                        Button("Stop comparison") { stop(keepEvidence: true) }
                            .accessibilityHint("Stops opening more pages and discards any reply still pending.")
                    }
                }
                if work != nil { ProgressView(pages.isEmpty ? "Reading the first page…" : "Reading the second page…") }
                if let message { StateNotice(text: message) }
                if pages.count == 2, pages[0].domain == pages[1].domain || pages[0].text == pages[1].text {
                    StateNotice(text: "These pages share a site or the same wording. Don’t count them as independent evidence.", style: .warning)
                }
                ForEach(Array(pages.enumerated()), id: \.offset) { index, page in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Text(index == 0 ? "First public page" : "Second public page")
                            .font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                        Text(page.note).font(.caption)
                        if !page.retrieved.isEmpty { Text("Retrieved " + page.retrieved).font(.caption) }
                        ForEach(page.warnings, id: \.self) { StateNotice(text: $0, style: .warning) }
                        ScrollView { Text(verbatim: page.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                            .frame(maxHeight: 180)
                    }
                }
            }.padding(.top, Space.sm)
        }
        .onChange(of: first) { _, _ in stop() }
        .onChange(of: second) { _, _ in stop() }
        .onChange(of: displayed) { _, open in if !open { stop() } }
        .onChange(of: hosts) { _, _ in stop() }
        .onChange(of: permissionsBusy) { _, state in if state { stop() } }
        .onChange(of: phase) { _, state in if state != .active { stop() } }
        .onDisappear { stop() }
    }

    private func canonical(_ value: String) -> String? {
        WebOutcome.comparisonAddress(value, hosts: hosts)
    }

    private var candidates: (String, String)? {
        guard let one = canonical(first), let two = canonical(second), one != two else { return nil }
        return (one, two)
    }

    private func start() {
        guard let (one, two) = candidates, work == nil, !permissionsBusy, phase == .active, displayed else { return }
        stop()
        let current = ticket
        work = Task { @MainActor in
            defer { if ticket == current { work = nil } }
            for address in [one, two] {
                guard ticket == current, !Task.isCancelled, phase == .active, displayed else { return }
                do {
                    let result = try await read(address)
                    guard ticket == current, !Task.isCancelled, phase == .active, displayed else { return }
                    pages.append(result)
                } catch {
                    guard ticket == current, !Task.isCancelled, phase == .active, displayed else { return }
                    let next = pages.isEmpty ? "The first page could not be read. The second page was not opened."
                        : "The second page could not be read. The first page is still shown."
                    if case .core(let code)? = error as? AtlasError { message = next + " " + WebOutcome.message(forCoreCode: code) }
                    else { message = next }
                    return
                }
            }
        }
    }

    private func stop(keepEvidence: Bool = false) {
        ticket = UUID()
        work?.cancel()
        work = nil
        if keepEvidence { message = "Comparison stopped. Any request already sent cannot be recalled." }
        else { pages = []; message = nil }
    }
}
