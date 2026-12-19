import AtlasKit
import SwiftUI
import UniformTypeIdentifiers

enum NewsDesk: String, Hashable {
    case ai, currentAffairs

    var title: String { self == .ai ? "AI news" : "Current affairs" }
    var subtitle: String {
        switch self {
        case .ai: "A local editorial briefing, not a live feed."
        case .currentAffairs: "Compare sources you choose. Atlas does not decide which view is reliable."
        }
    }

    func preference(_ suffix: String) -> String {
        (self == .ai ? "atlas.news." : "atlas.current-affairs.") + suffix
    }
}

struct NewsInterestsView: View {
    let desk: NewsDesk
    let read: () async -> NewsBriefing?
    let readFile: (URL) async throws -> NewsFilePreview
    let readPublicFeed: (String) async throws -> NewsFilePreview
    let research: (String, String) async throws -> PublicResearch
    let researchAvailability: () async -> PublicResearchAvailability
    @Environment(\.dismiss) private var dismiss
    @AppStorage("atlas.news.developer-tools") private var developerTools = true
    @AppStorage("atlas.news.models") private var models = true
    @State private var response: NewsBriefing?
    @State private var loading = true

    var body: some View {
        VStack(alignment: .trailing, spacing: Space.sm) {
            ScrollView {
                VStack(alignment: .leading, spacing: Space.lg) {
                    PageHeader(title: desk.title, subtitle: desk.subtitle, subtitleAccessibilityID: "atlas-news-desk-subtitle")
                    if desk == .ai { briefing }
                    else {
                        Text("Choose reporting and original statements on the same topic. The order follows your filters and publisher dates, not a reliability or political score.")
                            .font(TextStyle.caption)
                    }
                    NewsFilePanel(desk: desk, read: readFile, readPublic: readPublicFeed)
                    PublicResearchPanel(taskID: desk.rawValue + "-follow-up", research: research, availability: researchAvailability)
                }.padding(.trailing, Space.xs)
            }
            Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
        }
        .padding(Space.xl)
        .frame(minWidth: 450, maxWidth: 560, minHeight: 360, idealHeight: 520, maxHeight: 650)
        .task(id: desk) {
            guard desk == .ai else { return }
            let current = await read()
            guard !Task.isCancelled else { return }
            response = current
            loading = false
        }
    }

    @ViewBuilder private var briefing: some View {
            HStack {
                Toggle("Developer tools", isOn: $developerTools)
                Toggle("Models", isOn: $models)
            }
            if loading {
                ProgressView("Opening the local briefing…")
            } else if let response {
                Text("Catalogue through \(response.catalogueThrough)").font(TextStyle.caption)
                let stories = response.stories.filter { ($0.topic == "models" && models) || ($0.topic == "developer-tools" && developerTools) }
                if stories.isEmpty {
                    StateNotice(text: "There are no recent stories in the topics you follow in this catalogue.")
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: Space.lg) {
                            ForEach(stories) { story in
                                VStack(alignment: .leading, spacing: Space.xs) {
                                    Text(story.title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                                    Text(story.published).font(TextStyle.caption)
                                    Text(story.changed)
                                    Text("Why it matters: \(story.matters)")
                                    ForEach(story.sources, id: \.url) { source in
                                        Link("\(source.publisher): \(source.displayRole)", destination: source.url)
                                    }
                                }
                            }
                        }
                    }.frame(maxHeight: 360)
                }
            } else {
                StateNotice(text: "Atlas couldn’t open the local news catalogue.", style: .warning)
            }
    }
}

private struct NewsFilePanel: View {
    let read: (URL) async throws -> NewsFilePreview
    let readPublic: (String) async throws -> NewsFilePreview
    @Environment(\.scenePhase) private var scenePhase
    @State private var choosing = false
    @State private var expanded = false
    @State private var request: UUID?
    @State private var previews: [NewsFilePreview] = []
    @State private var publicAddress = ""
    @State private var keyword = ""
    @State private var priorityTopics = ""
    @State private var mutedTopics = ""
    @State private var daily = true
    @AppStorage private var rememberedTopics: String
    @AppStorage private var rememberedMute: String
    @State private var notice: String?

    init(desk: NewsDesk, read: @escaping (URL) async throws -> NewsFilePreview,
         readPublic: @escaping (String) async throws -> NewsFilePreview) {
        self.read = read
        self.readPublic = readPublic
        _rememberedTopics = AppStorage(wrappedValue: "", desk.preference("follow-terms"))
        _rememberedMute = AppStorage(wrappedValue: "", desk.preference("mute-terms"))
    }

    var body: some View {
        DisclosureGroup("Compare RSS or Atom feeds", isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Choose up to four UTF-8 feed files, 24 KB each. This local preview keeps nothing after you leave and does not contact the sites. Headlines are not verified.")
                    .font(TextStyle.caption)
                HStack {
                    Button("Add feed file…") { notice = nil; choosing = true }
                        .disabled(request != nil || previews.count >= LocalHeadlineDesk.maxFeeds)
                    Button("Clear preview") { clear() }.disabled(previews.isEmpty && request == nil)
                }
                Text("Or enter a public HTTPS feed whose site you’ve allowed in Web. Requests run only when you press Read; Atlas won’t follow article links or use saved login details.")
                    .font(.caption)
                TextField("Public feed address", text: $publicAddress).textFieldStyle(.roundedBorder)
                Button("Read public feed") { fetchPublic() }
                    .disabled(scenePhase != .active || request != nil || previews.count >= LocalHeadlineDesk.maxFeeds || publicFeed == nil)
                if request != nil { ProgressView("Reading one feed…") }
                if let notice { StateNotice(text: notice, style: .warning) }
                if !previews.isEmpty {
                    ForEach(Array(previews.enumerated()), id: \.offset) { entry in
                        let index = entry.offset
                        HStack {
                            Text("Feed \(index + 1): \(entry.element.headlines.count) headlines").font(.caption)
                            Spacer()
                            Button("Remove feed \(index + 1)") {
                                guard previews.indices.contains(index), previews[index] == entry.element else { return }
                                previews.remove(at: index)
                            }.disabled(request != nil)
                        }
                    }
                    TextField("Filter headlines by keyword", text: $keyword)
                    TextField("Follow topics (comma-separated)", text: $priorityTopics)
                    TextField("Mute topics in the daily briefing", text: $mutedTopics)
                    let validTopics = LocalHeadlineDesk.topicTerms(priorityTopics) != nil && LocalHeadlineDesk.topicTerms(mutedTopics) != nil
                    if !validTopics {
                        StateNotice(text: "Use up to eight distinct topics per field, 2–40 characters each and 300 total. The draft stays exactly as entered. No filters have been applied or saved from this draft.", style: .warning)
                    }
                    Toggle("Concise daily briefing (last 24 hours)", isOn: $daily)
                    HStack {
                        Button("Remember topic filters on this Mac") {
                            guard LocalHeadlineDesk.topicTerms(priorityTopics) != nil, LocalHeadlineDesk.topicTerms(mutedTopics) != nil else { return }
                            rememberedTopics = priorityTopics
                            rememberedMute = mutedTopics
                        }.disabled(!validTopics)
                        if !rememberedTopics.isEmpty || !rememberedMute.isEmpty {
                            Button("Forget saved filters") {
                                rememberedTopics = ""; rememberedMute = ""; priorityTopics = ""; mutedTopics = ""
                            }
                        }
                    }
                    if validTopics { filteredHeadlines }
                }
            }
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.xml, .data]) { selection in
            if case .success(let url) = selection { Task { await load(url) } }
        }
        .onChange(of: expanded) { _, open in
            if open { priorityTopics = rememberedTopics; mutedTopics = rememberedMute }
            else { clear() }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .background { clear() }
            if phase == .active, expanded && previews.isEmpty {
                priorityTopics = rememberedTopics; mutedTopics = rememberedMute
            }
        }
        .onDisappear { clear() }
    }

    private var filteredHeadlines: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            let rows = LocalHeadlineDesk.prioritised(from: previews, matching: keyword, topics: priorityTopics)
            Text("Matching words move headlines up. This isn’t a check of importance or reliability.").font(.caption)
            Text("\(rows.count) distinct displayed headlines from \(previews.count) selected feeds. Each feed contributes up to 25 headlines with a recent reported publication or update date.")
                .font(TextStyle.caption)
            let admitted = previews.reduce(0) { $0 + $1.accepted }
            let entries = previews.reduce(0) { $0 + $1.entryCount }
            let bounded = previews.reduce(0) { $0 + $1.headlines.count }
            if admitted != entries || bounded != admitted {
                Text("Atlas checked all \(entries) entries. \(admitted) passed its checks. The \(bounded) most recent eligible items are available for this preview before your filters.")
                    .font(.caption)
            }
            if rows.isEmpty { Text("No matching headlines in this preview.").font(.caption) }
            ScrollView {
                if daily {
                    let groups = LocalHeadlineDesk.dailyGroups(rows, muted: mutedTopics, now: Date())
                    if groups.isEmpty { Text("No non-muted matches with a reported date in the last 24 hours.").font(.caption) }
                    ForEach(LocalHeadlineDesk.byTopic(groups)) { section in
                        Text(section.id).font(.headline).accessibilityAddTraits(.isHeader)
                        ForEach(section.groups) { group in
                            headline(group.heading)
                            if !group.linked.isEmpty {
                                DisclosureGroup("Other links with the same headline wording") {
                                    ForEach(group.linked, id: \.headline.sourceUrl) { item in headline(item) }
                                }
                            }
                        }
                    }
                    Text("Shows up to 12 groups by followed-topic matches and date. Shared wording does not establish independent evidence.").font(.caption)
                } else {
                    ForEach(rows, id: \.headline.sourceUrl) { match in headline(match) }
                }
            }.frame(maxHeight: 230)
        }
    }

    private func headline(_ match: LocalHeadlineDesk.PriorityHeadline) -> some View {
        let row = match.headline
        return VStack(alignment: .leading, spacing: Space.xs) {
            Text(row.title).font(TextStyle.headline)
            if !match.matchedTopics.isEmpty {
                let topics = match.matchedTopics.joined(separator: ", ")
                let basis = row.reportedDateKind == .updated || row.reportedUpdatedAt != nil ? "A publisher-reported update" : "A dated publisher report"
                Text("Why it’s here: " + basis + " matched " + topics + ".").font(.caption)
            }
            Text(row.dateLabel).font(TextStyle.caption)
            Text(row.publisherCategory?.label ?? "Publisher did not classify this item").font(.caption)
            if let update = row.reportedUpdatedAt {
                Text("Publisher also reports an update on " + String(update.prefix(10)) + ".").font(.caption)
            }
            Text("Shown in selected feeds: " + match.fileNumbers.map { String($0) }.joined(separator: ", "))
                .font(.caption)
            if match.fileNumbers.count > 1 {
                Text("A repeated link is not independent confirmation.").font(.caption)
            }
            DisclosureGroup("What the publisher says and where to check") {
                if let excerpt = row.publisherExcerpt {
                    Text("Publisher excerpt (unverified):").font(.caption)
                    Text(excerpt).textSelection(.enabled)
                }
                Link("Open article in your browser", destination: row.sourceUrl)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var publicFeed: String? {
        let address = publicAddress.trimmingCharacters(in: .whitespacesAndNewlines)
        guard address.count <= 500, let parsed = URLComponents(string: address), parsed.scheme == "https",
              let host = parsed.host, !host.isEmpty, parsed.user == nil, parsed.password == nil,
              parsed.query == nil, parsed.fragment == nil, parsed.port == nil || parsed.port == 443
        else { return nil }
        return address
    }

    private func fetchPublic() {
        guard let address = publicFeed, expanded, scenePhase == .active, request == nil,
              previews.count < LocalHeadlineDesk.maxFeeds else { return }
        let current = UUID()
        request = current
        notice = nil
        Task {
            defer { if request == current { request = nil } }
            do {
                let preview = try await readPublic(address)
                guard request == current, expanded, scenePhase == .active, publicFeed == address else { return }
                if previews.contains(preview) { notice = "This feed preview is already shown." }
                else { previews.append(preview) }
                publicAddress = ""
            } catch {
                if request == current, scenePhase == .active { notice = "Atlas couldn’t read that public feed. Check its allowed site and RSS or Atom address." }
            }
        }
    }

    private func clear() {
        publicAddress = ""
        request = nil
        choosing = false
        previews = []
        keyword = ""
        priorityTopics = ""; mutedTopics = ""; daily = true
        notice = nil
    }

    private func load(_ url: URL) async {
        guard scenePhase == .active, expanded, request == nil, previews.count < LocalHeadlineDesk.maxFeeds else { return }
        let ticket = UUID()
        request = ticket
        defer { if request == ticket { request = nil } }
        do {
            let preview = try await read(url)
            guard request == ticket, !Task.isCancelled, scenePhase == .active else { return }
            if previews.contains(preview) { notice = "This feed preview is already shown." }
            else { previews.append(preview) }
        } catch {
            if request == ticket, scenePhase == .active {
                notice = "Atlas couldn’t read this file. Use a valid UTF-8 RSS or Atom file no larger than 24 KB."
            }
        }
    }
}
