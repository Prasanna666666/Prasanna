import AtlasKit
import SwiftUI

struct PublicResearchPanel: View {
    let taskID: String
    let research: (String, String) async throws -> PublicResearch
    let availability: () async -> PublicResearchAvailability
    var travel = false
    var shopping = false
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var draft = ""
    @State private var availabilityState: PublicResearchAvailability?
    @State private var availabilityCheck = UUID()
    @State private var request: UUID?
    @State private var inFlight = false
    @State private var result: PublicResearch?
    @State private var pinned: PublicResearch?
    @State private var learningGoal = ""
    @State private var learningMinutes = 30
    @State private var openQuestion = ""
    @State private var topic: TravelResearchTopic = .routes
    @State private var productTopic: ShoppingResearchTopic = .total
    @State private var notice: String?
    @State private var webUnavailable = false

    var body: some View {
        DisclosureGroup(panelTitle, isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Enter a separate public search, without names or details from your records. Only the search you type here goes to the provider. Atlas doesn’t read your records to check this query. Your local answer stays separate.")
                    .font(TextStyle.caption)
                switch availabilityState {
                case .some(.ready):
                    if travel {
                        Picker("Research topic", selection: $topic) {
                            ForEach(TravelResearchTopic.allCases) { Text($0.title).tag($0) }
                        }
                        Text(topic.prompt).font(.caption)
                    } else if shopping {
                        Picker("Compare by", selection: $productTopic) {
                            ForEach(ShoppingResearchTopic.allCases) { Text($0.title).tag($0) }
                        }
                        Text(productTopic.check).font(.caption)
                    }
                    TextField("Public search terms", text: $draft).textFieldStyle(.roundedBorder)
                    if !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && PublicResearch.query(draft) == nil {
                        StateNotice(text: "Use a single line of up to 256 characters for public search. Your draft hasn’t been shortened or sent.", style: .warning)
                    }
                    if webUnavailable {
                        Button("Retry public search") { submit() }
                            .disabled(scenePhase != .active || inFlight || PublicResearch.query(draft) == nil)
                    } else {
                        Button("Search the public web") { submit() }
                            .disabled(scenePhase != .active || inFlight || PublicResearch.query(draft) == nil)
                    }
                case .some(.off):
                    StateNotice(text: "Public web search is turned off. Your local answer is unchanged.", style: .info)
                case .some(.notSetUp):
                    StateNotice(text: "This Mac has no public search provider. Your local answer is unchanged.", style: .info)
                case .some(.unknown):
                    StateNotice(text: "Atlas couldn’t check whether public web search is set up.", style: .warning)
                    Button("Check setup again") { availabilityCheck = UUID() }
                        .disabled(scenePhase != .active || inFlight)
                case .none:
                    StateNotice(text: "Checking public search setup.", style: .loading)
                }
                if request != nil { StateNotice(text: "Searching the public web.", style: .loading) }
                if let notice { StateNotice(text: notice, style: .warning) }
                if availabilityState == .ready { comparison }
                if travel {
                    Text("Public results don’t check your individual eligibility, live availability, or the total you’ll pay. Use a current provider quote to review a booking separately. No saved trip details are sent.")
                        .font(.caption)
                } else if shopping {
                    Text("Search results aren’t verified prices or terms. Use your two-quote comparison for the amounts you’ve checked and the exact provider quote before buying. Your inventory stays separate.")
                        .font(.caption)
                } else { learningOutline }
            }.padding(.top, Space.sm)
        }
        .task(id: availabilityCheck) {
            guard expanded, scenePhase == .active else { return }
            availabilityState = nil
            let current = availabilityCheck
            let state = await availability()
            guard !Task.isCancelled, availabilityCheck == current, expanded, scenePhase == .active else { return }
            availabilityState = state
            if state != .ready { reset(); pinned = nil }
        }
        .onChange(of: draft) { _, _ in reset() }
        .onChange(of: topic) { _, _ in reset(); pinned = nil; draft = "" }
        .onChange(of: productTopic) { _, _ in reset(); pinned = nil; draft = "" }
        .onChange(of: expanded) { _, open in
            availabilityCheck = UUID()
            if !open { clearComparison(); draft = ""; availabilityState = nil }
        }
        .onChange(of: scenePhase) { _, phase in
            availabilityCheck = UUID()
            if phase != .active { clearComparison(); draft = ""; availabilityState = nil }
        }
        .onChange(of: taskID) { _, _ in clearComparison(); draft = ""; availabilityCheck = UUID() }
        .onDisappear { clearComparison(); draft = "" }
    }

    private var panelTitle: String {
        if travel { return "Research a trip using public sources" }
        if shopping { return "Research products and ownership costs" }
        return "Look up a public source"
    }

    @ViewBuilder private var comparison: some View {
        if let pinned {
            Text("Pinned public source").font(.headline)
            source(pinned)
            Button("Remove pinned source") { self.pinned = nil }
            if let result, pinned.matchesPage(result) {
                Text("This is the same page. Enter another public search to compare two pages.").font(.caption)
            } else if let result {
                Divider()
                Text("Second public source").font(.headline)
                source(result)
                Text("Atlas hasn’t verified these claims or established that these sources are independent.").font(.caption)
            } else {
                Text("Enter another public search to compare results. The pinned page stays in this panel only.").font(.caption)
            }
        } else if let result {
            source(result)
            Button("Pin for comparison") { pinned = result }
        }
    }

    private var learningOutline: some View {
        DisclosureGroup("Make a short study plan") {
            VStack(alignment: .leading, spacing: Space.sm) {
                TextField("What do you want to understand?", text: $learningGoal)
                    .textFieldStyle(.roundedBorder)
                if !learningGoal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
                    StudyOutline(goal: learningGoal, minutes: learningMinutes) == nil {
                    StateNotice(text: "Use a single line of up to 160 characters for the study goal. Your draft is unchanged.", style: .warning)
                }
                Picker("Time available", selection: $learningMinutes) {
                    ForEach([15, 30, 60], id: \.self) { minutes in
                        Text("\(minutes) minutes").tag(minutes)
                    }
                }
                if let plan = StudyOutline(goal: learningGoal, minutes: learningMinutes) {
                    Text("Goal: \(plan.goal)").font(.headline)
                    LabeledContent("Define what you need to answer", value: "\(plan.frameMinutes) min")
                    LabeledContent("Read and compare evidence", value: "\(plan.readMinutes) min")
                    LabeledContent("Explain it from memory; note one open question", value: "\(plan.recallMinutes) min")
                    studySources(plan.goal)
                    TextField("Open question for the next study session (optional)", text: $openQuestion)
                        .textFieldStyle(.roundedBorder)

                }
                Text("This outline stays here. Your goal is not sent to search or saved.").font(.caption)
            }
        }
    }

    @ViewBuilder private func studySources(_ goal: String) -> some View {
        if availabilityState == .ready {
            let pages = [pinned, result].compactMap { $0 }
            if !pages.isEmpty {
                let brief = StudyBrief(goal: goal, pages: pages)
                Text("Evidence to compare").font(.headline)
                Text("Atlas matched words from your goal. These are literal excerpts, not proof or an independent comparison. Open the sources to check who published them and whether they’re primary evidence.")
                    .font(.caption)
                ForEach(brief.evidence) { item in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Link(item.domain, destination: item.url)
                        Text(item.excerpt).textSelection(.enabled)
                        Text("Retrieved " + item.retrievedAt.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                        if let date = item.reportedPublication {
                            Text("Reported publication: " + date.formatted(date: .abbreviated, time: .omitted)).font(.caption)
                        }
                        if item.limited { Text("The provider returned only part of this page.").font(.caption) }
                    }
                }
                if brief.excludedCount > 0 {
                    Text("Not included: \(brief.excludedCount) duplicate, flagged or non-matching page(s).").font(.caption)
                }
                if brief.sameSite || brief.sameWording {
                    StateNotice(text: "These excerpts share a site or wording. Don’t count them as independent evidence.", style: .warning)
                }
                if brief.evidence.count >= 2 {
                    Text("Check what both sources actually support, where they differ, and what neither addresses.").font(.caption)
                } else {
                    Text("There aren’t two relevant excerpts to compare yet.").font(.caption)
                }
            }
        }
    }

    private func clearComparison() {
        reset()
        pinned = nil
        learningGoal = ""
        learningMinutes = 30
        openQuestion = ""
    }

    private func source(_ source: PublicResearch) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Public web source · Unverified").font(TextStyle.secondary)
            Link(source.domain, destination: source.url)
            Text("Retrieved \(source.retrievedAt.formatted(date: .abbreviated, time: .shortened)). This is when Atlas fetched it, not when it was published or last updated.")
                .font(TextStyle.caption)
            if let published = source.reportedPublication {
                Text("The page reports that it was published \(published.formatted(date: .abbreviated, time: .shortened)).")
                    .font(TextStyle.caption)
            } else {
                Text("The page did not provide a usable publication date.").font(TextStyle.caption)
            }
            if source.limited { Text("Only part of this source is shown.").font(TextStyle.caption) }
            if source.instructionLike {
                StateNotice(text: "This page contains instruction-like text. Atlas did not follow it.", style: .warning)
            }
            Text(source.text.isEmpty ? "The provider did not return readable text." : source.text)
                .textSelection(.enabled)
        }
    }

    private func reset() {
        request = nil
        result = nil
        notice = nil
        webUnavailable = false
    }

    private func submit() {
        guard expanded, scenePhase == .active, availabilityState == .ready, !inFlight, let query = PublicResearch.query(draft) else { return }
        reset()
        let id = UUID()
        request = id
        inFlight = true
        Task {
            defer {
                inFlight = false
                if request == id { request = nil }
            }
            do {
                let page = try await research(taskID, query)
                guard request == id, expanded, scenePhase == .active else { return }
                result = page
            } catch {
                guard request == id, expanded, scenePhase == .active else { return }
                switch error {
                case AtlasError.core(code: "network_unavailable"):
                    webUnavailable = true
                    notice = "The public web is unavailable. You can still use Atlas locally. To send this separate query again, choose Retry public search."
                case AtlasError.core(code: "network_busy"):
                    notice = "Public requests are temporarily limited. Wait a minute before trying again. Your local answer is unchanged."
                case AtlasError.core(code: "forbidden"):
                    pinned = nil
                    notice = "This search was blocked or web access is off. Try a public query without personal details or identifiers. Your local answer is unchanged."
                    availabilityCheck = UUID()  // Refresh status only; never resubmit a separate query on our own.
                default:
                    notice = "Atlas couldn’t load a public source. Your local answer is unchanged."
                }
            }
        }
    }
}
