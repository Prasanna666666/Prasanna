import AtlasKit
import SwiftUI

/// A single, calm discovery entrance. No connector or public query runs just because this screen opens.
struct ExploreView: View {
    private enum Topic: String, CaseIterable, Identifiable {
        case sport, cricket, ai, currentAffairs, xPosts
        var id: String { rawValue }

        var title: String {
            switch self {
            case .sport: return "Sports and events"
            case .cricket: return "Test cricket"
            case .ai: return "AI news"
            case .currentAffairs: return "Current affairs"
            case .xPosts: return "X posts"
            }
        }

        var summary: String {
            switch self {
            case .sport: return "Look up fixtures or review a schedule you already have."
            case .cricket: return "Ask about records, scorecards and historical results."
            case .ai: return "Read the local briefing or choose a public feed."
            case .currentAffairs: return "Compare selected reporting and public statements."
            case .xPosts: return "Review one selected file of your own archived posts."
            }
        }

        var symbol: String {
            switch self {
            case .sport: return "sportscourt"
            case .cricket: return "chart.bar.xaxis"
            case .ai: return "newspaper"
            case .currentAffairs: return "globe"
            case .xPosts: return "text.bubble"
            }
        }
    }

    @ObservedObject var model: AppModel
    @Environment(\.scenePhase) private var phase
    @State private var selected: Topic?
    @State private var showsMeteredX = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.xl) {
                PageHeader(title: "Explore", subtitle: "Follow a subject without cluttering your Home.")
                ForEach(Topic.allCases) { topic in
                    VStack(alignment: .leading, spacing: Space.xs) {
                        Button {
                            guard phase == .active, model.canNavigateWorkspace else { return }
                            selected = topic
                        } label: {
                            Label(topic.title, systemImage: topic.symbol)
                                .frame(minHeight: Metrics.minimumHit, alignment: .leading)
                        }
                        .accessibilityHint(topic.summary)
                        Text(topic.summary).font(TextStyle.caption)
                        if topic == .xPosts {
                            Button("Manual X API read…") {
                                guard phase == .active, model.canNavigateWorkspace else { return }
                                showsMeteredX = true
                            }.buttonStyle(.borderless)
                        }
                    }
                }
            }
            .padding(Space.xl).readingColumn()
        }
        .sheet(item: $selected) { topic in
            topicView(topic).atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $showsMeteredX) { MeteredXPanel(model: model).atlasForegroundPrivacy(always: true) }
        .onChange(of: phase) { _, value in if value == .background { selected = nil; showsMeteredX = false } }
    }

    @ViewBuilder private func topicView(_ topic: Topic) -> some View {
        switch topic {
        case .sport:
            SportsExploreSheet(model: model)
        case .cricket:
            CricketInterestsView(statistics: model.testCricketStats, lookup: model.historicalCricket, importArchive: model.importCricketArchive)
        case .xPosts:
            XArchivePanel()
        case .ai, .currentAffairs:
            NewsInterestsView(desk: topic == .ai ? .ai : .currentAffairs,
                              read: model.readNews, readFile: model.previewNewsFile(from:), readPublicFeed: model.readPublicNewsFeed(_:),
                              research: { _, query in try await model.explorePublicSearch(query) },
                              researchAvailability: model.exploreResearchAvailability)
                .id(topic)
        }
    }
}

private struct SportsExploreSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack {
            ScrollView {
                VStack(alignment: .leading, spacing: Space.lg) {
                    SportsCentrePanel(search: model.searchSportsCentre(_:), searchSnapshot: model.searchSportsSnapshot(_:from:))
                        .id(model.sportsConnectionEpoch)
                    DisclosureGroup("Preview a saved fixtures file") {
                        SportsSchedulePanel(read: model.previewSportsSchedule(from:))
                    }
                }.padding(Space.lg)
            }
            Button("Done") { dismiss() }.keyboardShortcut(.cancelAction).padding(.bottom, Space.md)
        }
        .frame(minWidth: 450, minHeight: 420)
    }
}
