import AppKit
import AtlasKit
import AVKit
import Combine
import SwiftUI
import UniformTypeIdentifiers

struct PhotoTimelinePanel: View {
    let readPage: (String, String, Bool, String?) async throws -> PhotoTimeline
    let readPreview: (PhotoTimeline.Row, String, String, Bool, Bool, Bool) async throws -> NSImage?
    let describe: (PhotoTimeline.Row, String, String, Bool) async throws -> [IngredientPhoto.VisualTopic]?
    let readVideo: (PhotoTimeline.Row, String, String, Bool) async throws -> URL?
    let readOriginal: (PhotoTimeline.Row, String, String, Bool) async throws -> (original: LocalPhotoPreview.OriginalPhoto, grantID: String)?
    let checkExport: (PhotoTimeline.Row, String, String, Bool, String) async throws -> Bool
    let checkRow: (PhotoTimeline.Row, String, String, Bool) async throws -> Bool
    let scanArchive: (String, Bool, PhotoTopicQuery, Bool, @escaping @MainActor @Sendable (Int, Int) -> Void) async throws -> LocalPhotoPreview.ArchiveReport
    let clearIndex: () async -> Bool
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var textSize
    @State private var ticket = UUID()
    @State private var timeline: PhotoTimeline?
    @State private var pageCursor: String?
    @State private var message: String?
    @State private var busy = false
    @State private var month = ""
    @State private var kind = ""
    @State private var onlyFavourites = false
    @State private var describesPhoto = false
    @State private var exportWork: Task<Void, Never>?
    @State private var exportResult: String?
    @State private var exportingRow: PhotoTimeline.Row?
    @State private var visualSearch = ""
    @State private var visualBatch = 0
    @State private var visualResultPage = 0
    @State private var visualLease: Task<Void, Never>?
    @State private var visualExpiry: Task<Void, Never>?
    @State private var visualWork: Task<Void, Never>?
    @State private var visualGeneration = UUID()
    @State private var visualMatches: [VisualMatch] = []
    @State private var visualCoverage: String?
    @State private var archiveWitness: LocalPhotoPreview.ArchiveWitness?
    @State private var retainTopicIndex = false
    @State private var indexNotice: String?
    @State private var clearingIndex = false
    @State private var previewFromArchive = false

    @State private var selection: PhotoTimeline.Row?
    @State private var previewPageCursor: String?
    @State private var preview: NSImage?
    @State private var previewUnavailable = false
    @State private var previewTicket = UUID()
    @State private var fullSize = false
    @State private var unadjusted = false
    @State private var authorizationExpiry: Task<Void, Never>?
    @State private var actualPixels = false

    @State private var descriptionWork: Task<Void, Never>?
    @State private var topics: [IngredientPhoto.VisualTopic]?
    @State private var descriptionUnavailable = false

    @State private var videoWork: Task<Void, Never>?
    @State private var player: AVPlayer?
    @State private var playbackUnavailable = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.lg) {
                PageHeader(title: "Photos", subtitle: "Find photos by date and type, or explicitly check likely visual topics on this Mac.")
                HStack {
                    Button("Search photo details") { Task { await load() } }.disabled(busy)
                    Button("Describe one photo…") { describesPhoto = true }
                }
                filters.disabled(busy)
                Text("Atlas checks up to 5,000 recent matches. Pick a month to look further back or narrow a large result.")
                    .font(.caption)
                if let timeline, kind != "video" {
                    visualSearchPanel(timeline)
                }
                if let exportResult { StateNotice(text: exportResult, style: .info) }
                if exportWork != nil { ProgressView("Preparing one local original…") }
                if let message { StateNotice(text: message, style: .warning) }
                if busy { ProgressView("Reading photo details…") }
                if let timeline, timeline.total > 0 {
                    Text("Found \(timeline.total) matching items in the available snapshot. Your library may contain more.")
                    monthlyCounts(timeline)
                    showRows(timeline)
                    Text("Showing \(timeline.offset + 1)–\(timeline.offset + timeline.rows.count) of \(timeline.total).").font(.caption)
                    HStack {
                        if let previous = timeline.previous { Button("Previous photos") { Task { await load(cursor: previous) } } }
                        if let next = timeline.next { Button("Next photos") { Task { await load(cursor: next) } } }
                    }.disabled(busy)
                } else if timeline != nil {
                    StateNotice(text: "No metadata matches in this snapshot.")
                }
            }.padding(Space.xl).readingColumn()
        }
        .task { await load() }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { clearPreview(); clearVisualSearch() }
            if phase == .background { discard(); clearExport() }
            if phase == .active, timeline == nil { Task { await load() } }
        }
        .onDisappear { discard(); clearExport(); clearVisualSearch() }
        .confirmationDialog("Save an original photo?", isPresented: Binding(
            get: { exportingRow != nil }, set: { if !$0 { exportingRow = nil } }
        )) {
            if let row = exportingRow {
                Button("Choose where to save…") { exportOriginal(row) }
            }
        } message: {
            Text("The copy retains the original metadata, which may include location. Choose a private folder if you want to keep it on this Mac. Atlas won’t upload or change the original.")
        }
        .sheet(item: $selection, onDismiss: clearPreview) { row in
            VStack(alignment: .leading, spacing: Space.md) {
                Text(row.kind == "video" ? (player == nil ? "Video preview" : "Local video") : (unadjusted ? "Unedited preview" : fullSize ? "Full-size photo" : "Photo preview")).font(TextStyle.headline)
                if let player, let item = player.currentItem, LocalPhotoPreview.allowed, scenePhase == .active {
                    VideoPlayer(player: player)
                        .accessibilityLabel("Selected local video")
                        .onReceive(item.publisher(for: \.status).receive(on: RunLoop.main)) { status in
                            guard status == .failed, self.player?.currentItem === item else { return }
                            clearVideo()
                            playbackUnavailable = true
                        }
                } else if let preview, LocalPhotoPreview.allowed, scenePhase == .active {
                    if fullSize && actualPixels, let rep = preview.representations.first {
                        ScrollView([.horizontal, .vertical]) {
                            Image(nsImage: preview).resizable()
                                .frame(width: CGFloat(rep.pixelsWide), height: CGFloat(rep.pixelsHigh))
                                .accessibilityLabel("Selected photo at full detail")
                        }
                    } else {
                        Image(nsImage: preview).resizable().scaledToFit().accessibilityLabel("Selected Photos item")
                    }
                } else if previewUnavailable {
                    StateNotice(text: unadjusted
                        ? "The unedited version couldn’t be opened locally. Atlas won’t download it or substitute the edited version."
                        : fullSize
                        ? "Full-size view unavailable. Atlas opens only local photos up to 24 megapixels. You can try the smaller preview."
                        : "Preview unavailable. Atlas needs one exact local match. The item may have changed, be outside Photos access, or be stored only in iCloud.")
                } else {
                    ProgressView("Opening local preview…")
                }
                if scenePhase == .active && LocalPhotoPreview.allowed { descriptionView }
                if videoWork != nil { ProgressView("Opening the local video…") }
                if playbackUnavailable {
                    StateNotice(text: "This video couldn’t be opened locally. It may be stored in iCloud or use a format Atlas can’t open.")
                }
                HStack {
                    if row.kind == "video", LocalPhotoPreview.allowed {
                        Button(player == nil ? "Open local video" : "Close video") {
                            if player != nil { clearVideo() } else { openVideo(row) }
                        }.disabled(videoWork != nil || scenePhase != .active || (preview == nil && !previewUnavailable))
                    }
                    if row.kind == "photo", !unadjusted, preview != nil, LocalPhotoPreview.allowed {
                        Button("Describe this photo") { describeSelection(row) }.disabled(descriptionWork != nil)
                    }
                    if row.kind == "photo", preview != nil || previewUnavailable {
                        if !unadjusted { Button(fullSize ? "Smaller preview" : "Open full size") { changeSize() } }
                        Button(unadjusted ? "Show edited version" : "Show unedited version") { changeVersion() }
                    }
                    if fullSize, preview != nil { Toggle("Show pixel detail", isOn: $actualPixels) }
                    Button("Close preview") { clearPreview() }.keyboardShortcut(.cancelAction)
                }
            }
            .padding(Space.xl).frame(width: 520, height: 480)
            .task(id: previewTicket) { await openPreview(row) }
            .atlasForegroundPrivacy(always: true)
        }
        .sheet(isPresented: $describesPhoto) { VisualPhotoSheet().atlasForegroundPrivacy(always: true) }
    }

    private struct VisualMatch: Identifiable {
        let row: PhotoTimeline.Row
        let label: String
        let cursor: String?
        var id: String { row.id }
    }

    private func visualSearchPanel(_ timeline: PhotoTimeline) -> some View {
        let count = timeline.rows.filter { $0.kind == "photo" }.count
        let batches = (count + 11) / 12
        return DisclosureGroup("Find photos by likely topic") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Check this batch, scan the recent snapshot, or check every matching item visible to Atlas. There are no iCloud downloads. Topics are guesses, not photo facts.")
                    .font(.caption)
                TextField("Topic words, such as beach", text: $visualSearch)
                    .textFieldStyle(.roundedBorder)
                    .onChange(of: visualSearch) { _, _ in clearVisualSearch() }
                if batches > 1 {
                    Stepper("Batch " + String(visualBatch + 1) + " of " + String(batches), value: $visualBatch, in: 0...(batches - 1))
                        .disabled(visualWork != nil)
                        .onChange(of: visualBatch) { _, _ in clearVisualSearch() }
                }
                let buttons = textSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())
                buttons {
                    Button("Check these photos") { startVisualSearch(timeline) }
                        .disabled(visualWork != nil || count == 0 || PhotoTopicQuery(visualSearch) == nil || scenePhase != .active)
                    Button("Scan available snapshot") { startSnapshotSearch() }
                        .disabled(timeline.total == 0 || visualWork != nil || PhotoTopicQuery(visualSearch) == nil || scenePhase != .active)
                    Button("Scan all available local photos") { startArchiveSearch() }
                        .disabled(clearingIndex || visualWork != nil || PhotoTopicQuery(visualSearch) == nil || scenePhase != .active)
                        .accessibilityHint("Checks individual photos on this Mac without downloading anything. You can stop the scan.")
                    if visualWork != nil { Button("Stop", action: clearVisualSearch) }
                }
                Toggle("Keep encrypted topics for faster full scans", isOn: $retainTopicIndex)
                    .disabled(visualWork != nil || clearingIndex || !LocalPhotoPreview.allowsTopicPersistence)
                    .accessibilityHint("Off by default. Stores inferred topics under the current Photos permission, not photos or locations.")
                Button("Delete saved photo topics") { deleteTopicIndex() }.disabled(clearingIndex)
                if let indexNotice { StateNotice(text: indexNotice) }
                if visualWork != nil { ProgressView("Checking local photos…") }
                if let visualCoverage { Text(visualCoverage).font(.caption) }
                snapshotMatches
            }
        }
    }

    private var snapshotMatches: some View {
        let pages = (visualMatches.count + 49) / 50
        let matches = Array(visualMatches.dropFirst(visualResultPage * 50).prefix(50))
        return VStack(alignment: .leading, spacing: Space.sm) {
            if pages > 1 {
                Stepper("Matches page \(visualResultPage + 1) of \(pages)", value: $visualResultPage, in: 0...(pages - 1))
            }
            ForEach(Array(Set(matches.map(\.label))).sorted(), id: \.self) { label in
                VStack(alignment: .leading) {
                    Text("Possible topic: " + label).font(.headline)
                    ForEach(matches.filter { $0.label == label }) { match in
                        Button("Preview photo from " + match.row.day + "…") {
                            openRow(match.row, cursor: match.cursor, fromArchive: archiveWitness != nil)
                        }
                    }
                }
            }
        }
    }

    private typealias Filters = (month: String, kind: String, favourites: Bool)

    private func openRow(_ row: PhotoTimeline.Row, cursor: String?, fromArchive: Bool = false) {
        guard scenePhase == .active, LocalPhotoPreview.allowed else { return }
        clearPreview()
        previewPageCursor = cursor
        previewFromArchive = fromArchive
        selection = row
    }

    private func canScan(_ generation: UUID) -> Bool {
        !Task.isCancelled && generation == visualGeneration && scenePhase == .active && LocalPhotoPreview.allowed
    }

    private func startSnapshotSearch() {
        guard visualWork == nil, scenePhase == .active,
              let wanted = PhotoTopicQuery(visualSearch) else { return }
        clearVisualSearch()
        guard LocalPhotoPreview.allowed else {
            visualCoverage = "Allow local Photos access in Mac Settings to check pictures."
            return
        }
        let generation = visualGeneration
        let filters = (month.trimmingCharacters(in: .whitespacesAndNewlines), kind, onlyFavourites)
        visualWork = Task { @MainActor in
            defer {
                if generation == visualGeneration {
                    visualWork = nil
                    if scenePhase == .active, !LocalPhotoPreview.allowed { expireVisualResults() }
                }
            }
            do { try await scanSnapshot(generation, filters: filters, wanted: wanted) } catch {
                if generation == visualGeneration && !Task.isCancelled {
                    visualCoverage = "Scan stopped. The photo snapshot or access changed, or Atlas couldn’t read the next page. Search again to retry."
                }
            }
        }
    }

    private func startArchiveSearch() {
        guard visualWork == nil, scenePhase == .active, let wanted = PhotoTopicQuery(visualSearch), LocalPhotoPreview.allowed else { return }
        clearVisualSearch()
        let generation = visualGeneration
        let filters = (month.trimmingCharacters(in: .whitespacesAndNewlines), "photo", onlyFavourites)
        visualWork = Task { @MainActor in
            defer { if generation == visualGeneration { visualWork = nil } }
            do {
                let keeping = retainTopicIndex
                let report = try await scanArchive(filters.0, filters.2, wanted, keeping) { processed, total in
                    if canScan(generation) { visualCoverage = "Checking photo \(processed) of \(total) available to Atlas…" }
                }
                guard canScan(generation), report.witness.unchanged else { report.witness.stop(); return }
                archiveWitness = report.witness
                visualMatches = report.matches.map { VisualMatch(row: $0.row, label: $0.label, cursor: nil) }
                visualCoverage = "Checked \(report.checked) of \(report.total) photos visible to Atlas. \(report.matches.count) likely matches. Unavailable originals aren’t downloaded."
                if keeping, report.indexAvailable {
                    indexNotice = "Reused \(report.reused) unchanged topic records and saved \(report.indexed)."
                    if report.cacheSkipped > 0 { indexNotice = (indexNotice ?? "") + " Couldn’t keep topics for \(report.cacheSkipped) checked photos." }
                } else if keeping {
                    indexNotice = "The search ran without saving topics. The private index was unavailable."
                } else { indexNotice = nil }
                monitorArchiveResults(generation, filters: filters, witness: report.witness)
            } catch {
                if canScan(generation) { visualCoverage = "Scan stopped. Photo access or the library changed, or Atlas couldn’t finish locally." }
            }
        }
    }

    private func deleteTopicIndex() {
        clearVisualSearch()
        retainTopicIndex = false
        clearingIndex = true
        Task {
            let removed = await clearIndex()
            clearingIndex = false
            guard scenePhase == .active else { return }
            indexNotice = removed ? "The saved photo topics are gone. Your photos weren’t changed." : "Atlas couldn’t confirm the topic index was erased."
        }
    }

    private func monitorArchiveResults(_ generation: UUID, filters: Filters, witness: LocalPhotoPreview.ArchiveWitness) {
        renewVisualExpiry(generation)
        visualLease = Task { @MainActor in
            while canScan(generation), witness.unchanged {
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
                guard canScan(generation), witness.unchanged,
                      (try? await readPage(filters.month, filters.kind, filters.favourites, nil)) != nil,
                      canScan(generation), witness.unchanged else { break }
                renewVisualExpiry(generation)
            }
            if generation == visualGeneration { expireVisualResults() }
        }
    }

    private func scanSnapshot(_ generation: UUID, filters: Filters, wanted: PhotoTopicQuery) async throws {
        let first = try await readPage(filters.month, filters.kind, filters.favourites, nil)
        guard canScan(generation), first.offset == 0 else { return }
        var state = ScanState()
        var page = first
        var cursor: String?
        repeat {
            guard canScan(generation) else { return }
            await checkPage(page, cursor: cursor, generation: generation, filters: filters, wanted: wanted, state: &state)
            guard canScan(generation) else { return }
            cursor = page.next
            guard let cursor else { break }
            let next = try await readPage(filters.month, filters.kind, filters.favourites, cursor)
            guard next.offset == page.offset + page.rows.count, next.total == first.total else {
                throw AtlasError.core(code: "internal_error")
            }
            page = next
        } while true
        let latest = try await readPage(filters.month, filters.kind, filters.favourites, nil)
        guard canScan(generation) else { return }
        guard page.offset + page.rows.count == first.total, latest == first else {
            throw AtlasError.core(code: "source_denied")
        }
        visualMatches = state.matches
        visualCoverage = "Checked \(state.checked) of \(state.photos) photos in this snapshot. \(state.matches.count) likely matches. Unavailable photos weren’t checked; Photos may contain more."
        monitorVisualResults(generation, filters: filters, cursor: nil, expected: first)
    }

    private struct ScanState {
        var photos = 0
        var checked = 0
        var matches: [VisualMatch] = []
    }

    private func checkPage(_ page: PhotoTimeline, cursor: String?, generation: UUID, filters: Filters,
                           wanted: PhotoTopicQuery, state: inout ScanState) async {
        for row in page.rows where row.kind == "photo" {
            guard canScan(generation) else { return }
            state.photos += 1
            if let result = try? await describe(row, filters.month, filters.kind, filters.favourites) {
                guard canScan(generation) else { return }
                state.checked += 1
                if let first = result.first(where: { wanted.matches($0.id) }) {
                    state.matches.append(VisualMatch(row: row, label: first.id, cursor: cursor))
                }
            }
        }
        if canScan(generation) { visualCoverage = "Checking snapshot: \(state.photos) photos considered so far." }
    }

    private func monitorVisualResults(_ generation: UUID, filters: Filters, cursor: String?, expected: PhotoTimeline) {
        renewVisualExpiry(generation)
        visualLease = Task { @MainActor in
            while canScan(generation) {
                do { try await Task.sleep(for: .seconds(10)) } catch { return }
                guard canScan(generation) else { break }
                let latest = try? await readPage(filters.month, filters.kind, filters.favourites, cursor)
                guard canScan(generation) else { break }
                guard latest == expected else { break }
                renewVisualExpiry(generation)
            }
            if generation == visualGeneration { expireVisualResults() }
        }
    }

    private func renewVisualExpiry(_ generation: UUID) {
        visualExpiry?.cancel()
        visualExpiry = Task { @MainActor in
            do { try await Task.sleep(for: .seconds(15)) } catch { return }
            if !Task.isCancelled, generation == visualGeneration { expireVisualResults() }
        }
    }

    private func expireVisualResults() {
        clearVisualSearch()
        visualCoverage = "Results cleared because Atlas couldn’t recheck the same photo snapshot and access."
    }

    private func clearVisualSearch() {
        archiveWitness?.stop()
        archiveWitness = nil
        visualGeneration = UUID()
        visualWork?.cancel()
        visualWork = nil
        visualLease?.cancel()
        visualLease = nil
        visualExpiry?.cancel()
        visualExpiry = nil
        visualResultPage = 0
        visualMatches = []
        visualCoverage = nil
    }

    private func startVisualSearch(_ timeline: PhotoTimeline) {
        guard visualWork == nil, scenePhase == .active,
              let wanted = PhotoTopicQuery(visualSearch) else { return }
        clearVisualSearch()
        guard LocalPhotoPreview.allowed else {
            visualCoverage = "Allow local Photos access in Mac Settings to check pictures."
            return
        }
        let generation = visualGeneration
        let filters = (month.trimmingCharacters(in: .whitespacesAndNewlines), kind, onlyFavourites)
        let candidates = timeline.rows.filter { $0.kind == "photo" }
        let selection = Array(candidates.dropFirst(visualBatch * 12).prefix(12))
        let requestedPage = pageCursor
        guard !selection.isEmpty else { return }
        visualWork = Task { @MainActor in
            var matches: [VisualMatch] = []
            var analyzed = 0
            defer {
                if generation == visualGeneration {
                    visualWork = nil
                    if scenePhase == .active, !LocalPhotoPreview.allowed { expireVisualResults() }
                }
            }
            for row in selection {
                guard !Task.isCancelled, generation == visualGeneration, scenePhase == .active, LocalPhotoPreview.allowed else { return }
                if let result = try? await describe(row, filters.0, filters.1, filters.2) {
                    analyzed += 1
                    if let first = result.first(where: { wanted.matches($0.id) }) {
                        matches.append(VisualMatch(row: row, label: first.id, cursor: requestedPage))
                    }
                }
            }
            guard !Task.isCancelled, generation == visualGeneration, scenePhase == .active, LocalPhotoPreview.allowed,
                  let current = try? await readPage(filters.0, filters.1, filters.2, requestedPage),
                  generation == visualGeneration, scenePhase == .active, LocalPhotoPreview.allowed,
                  !Task.isCancelled, current == timeline, selection.allSatisfy(current.rows.contains) else { return }
            visualMatches = matches
            visualCoverage = "Checked \(analyzed) of \(selection.count) selected photos (\(candidates.count) displayed). \(matches.count) likely matches. Unavailable photos weren’t checked."
            monitorVisualResults(generation, filters: filters, cursor: requestedPage, expected: timeline)
        }
    }

    private func monthlyCounts(_ timeline: PhotoTimeline) -> some View {
        DisclosureGroup("Counts by UTC month (up to 36 months)") {
            ForEach(timeline.months) { group in
                LabeledContent(FinanceOutcome.monthTitle(group.id), value: "\(group.photos) photos · \(group.videos) videos")
            }
        }
    }

    private var filters: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            TextField("UTC month (YYYY-MM; optional)", text: $month)
                .textFieldStyle(.roundedBorder)
            Picker("Type", selection: $kind) {
                Text("Photos and videos").tag("")
                Text("Photos").tag("photo")
                Text("Videos").tag("video")
            }
            Toggle("Favourites only", isOn: $onlyFavourites)
        }
        .onChange(of: month) { _, _ in timeline = nil; clearVisualSearch() }
        .onChange(of: kind) { _, _ in timeline = nil; clearVisualSearch() }
        .onChange(of: onlyFavourites) { _, _ in timeline = nil; clearVisualSearch() }
    }

    private func showRows(_ timeline: PhotoTimeline) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Matching items on this page").font(TextStyle.headline)
            ForEach(timeline.rows) { row in
                LabeledContent(row.kind == "video" ? "Video" : "Photo") {
                    HStack {
                        Text([row.day + " UTC", row.size, row.favourite ? "Favourite" : nil]
                            .compactMap { $0 }.joined(separator: " · "))
                        Button("Preview…") { openRow(row, cursor: pageCursor) }
                            .accessibilityLabel("Preview \(row.kind) from \(row.day)")
                        if row.kind == "photo" {
                            Button("Save original…") { exportingRow = row }
                                .disabled(exportWork != nil)
                                .accessibilityLabel("Save original photo from " + row.day)
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder private var descriptionView: some View {
        if descriptionWork != nil { ProgressView("Looking for possible topics on this Mac…") }
        if let topics {
            Text("On-device guesses, not photo facts. Atlas does not save them.").font(.caption)
            if topics.isEmpty { Text("Atlas couldn’t suggest a visual topic.") }
            if !topics.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.xs) {
                        ForEach(topics) { topic in Text("Possible topic: " + topic.id) }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 100)
            }
        }
        if descriptionUnavailable { StateNotice(text: "The description is unavailable. Check Photos access or try again.") }
    }

    private func describeSelection(_ row: PhotoTimeline.Row) {
        guard row.kind == "photo", selection == row, scenePhase == .active, preview != nil,
              LocalPhotoPreview.allowed, descriptionWork == nil else { return }
        let current = previewTicket
        let query = (month.trimmingCharacters(in: .whitespacesAndNewlines), kind, onlyFavourites)
        topics = nil
        descriptionUnavailable = false
        descriptionWork = Task { @MainActor in
            let result = try? await describe(row, query.0, query.1, query.2)
            guard !Task.isCancelled, previewTicket == current, selection == row else { return }
            descriptionWork = nil
            guard scenePhase == .active, LocalPhotoPreview.allowed else { clearPreview(); return }
            topics = result
            descriptionUnavailable = result == nil
        }
    }

    private func clearExport() {
        exportWork?.cancel()
        exportWork = nil
        exportingRow = nil
        exportResult = nil
    }

    private func exportOriginal(_ row: PhotoTimeline.Row) {
        guard exportWork == nil, scenePhase == .active, row.kind == "photo", LocalPhotoPreview.allowed else { return }
        let query = (month.trimmingCharacters(in: .whitespacesAndNewlines), kind, onlyFavourites)
        exportResult = nil
        exportWork = Task { @MainActor in
            defer { if !Task.isCancelled { exportWork = nil } }
            guard let prepared = try? await readOriginal(row, query.0, query.1, query.2),
                  let type = UTType(prepared.original.typeIdentifier), let ext = type.preferredFilenameExtension else {
                if !Task.isCancelled { exportResult = "No available original. Atlas exports local still photos only, up to 48 megapixels and 64 MB." }
                return
            }
            guard !Task.isCancelled, scenePhase == .active else { return }
            let panel = NSSavePanel()
            panel.allowedContentTypes = [type]
            panel.nameFieldStringValue = "Atlas-photo-" + row.day + "." + ext
            let response = await withCheckedContinuation { continuation in
                panel.begin { value in continuation.resume(returning: value) }
            }
            guard response == .OK, let destination = panel.url, destination.isFileURL, !Task.isCancelled else { return }
            guard (try? await checkExport(row, query.0, query.1, query.2, prepared.grantID)) == true,
                  LocalPhotoPreview.allowed, scenePhase == .active, !Task.isCancelled else {
                if !Task.isCancelled { exportResult = "Atlas did not save this copy because access or the selected photo changed." }
                return
            }
            do {
                try prepared.original.data.write(to: destination, options: .withoutOverwriting)
                exportResult = "Original photo saved to the location you chose."
            } catch {
                exportResult = "Atlas couldn’t confirm the copy. If a file with that name already exists, choose another name."
            }
        }
    }

    private func clearDescription() {
        descriptionWork?.cancel()
        descriptionWork = nil
        topics = nil
        descriptionUnavailable = false
    }

    private func clearVideo() {
        videoWork?.cancel()
        videoWork = nil
        player?.pause()
        player?.replaceCurrentItem(with: nil)
        player = nil
        playbackUnavailable = false
    }

    private func openVideo(_ row: PhotoTimeline.Row) {
        guard row.kind == "video", selection == row, scenePhase == .active,
              LocalPhotoPreview.allowed, videoWork == nil else { return }
        let current = previewTicket
        let query = (month.trimmingCharacters(in: .whitespacesAndNewlines), kind, onlyFavourites)
        playbackUnavailable = false
        videoWork = Task { @MainActor in
            let url = try? await readVideo(row, query.0, query.1, query.2)
            guard !Task.isCancelled, previewTicket == current, selection == row else { return }
            guard scenePhase == .active, LocalPhotoPreview.allowed else { clearPreview(); return }
            guard let url, url.isFileURL else { videoWork = nil; playbackUnavailable = true; return }
            let asset = AVURLAsset(url: url, options: [
                AVURLAssetReferenceRestrictionsKey: NSNumber(value: AVAssetReferenceRestrictions.forbidAll.rawValue)
            ])
            player = AVPlayer(playerItem: AVPlayerItem(asset: asset))  // Attach paused; the owner starts playback.
            videoWork = nil
        }
    }

    private func clearPreview() {
        clearDescription()
        clearVideo()
        authorizationExpiry?.cancel()
        authorizationExpiry = nil
        previewTicket = UUID()
        selection = nil
        previewPageCursor = nil
        preview = nil
        previewUnavailable = false
        fullSize = false
        unadjusted = false
        actualPixels = false
    }

    private func changeSize() {
        guard !unadjusted else { return }
        fullSize.toggle()
        resetSelectedImage()
    }

    private func changeVersion() {
        unadjusted.toggle()
        fullSize = false
        resetSelectedImage()
    }

    private func resetSelectedImage() {
        clearDescription()
        authorizationExpiry?.cancel()
        authorizationExpiry = nil
        actualPixels = false
        preview = nil
        previewUnavailable = false
        previewTicket = UUID()
    }

    private func openPreview(_ row: PhotoTimeline.Row) async {
        let current = previewTicket
        guard selection == row, scenePhase == .active else { return }
        let month = self.month.trimmingCharacters(in: .whitespacesAndNewlines)
        let result = try? await readPreview(row, month, kind, onlyFavourites, fullSize, unadjusted)
        guard !Task.isCancelled, previewTicket == current, selection == row, scenePhase == .active else { return }
        preview = LocalPhotoPreview.allowed ? result : nil
        previewUnavailable = preview == nil
        refreshPreviewExpiry(ticket: current)
        await retainPreviewWhileAuthorized(row, ticket: current, month: month, kind: kind, favourites: onlyFavourites, cursor: previewPageCursor)
    }

    private func refreshPreviewExpiry(ticket current: UUID) {
        authorizationExpiry?.cancel()
        authorizationExpiry = Task { @MainActor in
            do { try await Task.sleep(for: .seconds(15)) } catch { return }
            guard !Task.isCancelled, previewTicket == current else { return }
            clearPreview()
            timeline = nil
            message = "Atlas couldn’t recheck photo access in time. Search again to reopen the item."
        }
    }

    private func retainPreviewWhileAuthorized(_ row: PhotoTimeline.Row, ticket: UUID, month: String, kind: String, favourites: Bool, cursor: String?) async {
        while !Task.isCancelled, previewTicket == ticket, selection == row, scenePhase == .active {
            do { try await Task.sleep(for: .seconds(10)) } catch { return }
            guard !Task.isCancelled, previewTicket == ticket, selection == row, scenePhase == .active else { return }
            guard LocalPhotoPreview.allowed else { clearPreview(); return }
            let verified: Bool
            if previewFromArchive {
                verified = (try? await checkRow(row, month, kind, favourites)) == true
            } else {
                let checked = try? await readPage(month, kind, favourites, cursor)
                verified = checked?.rows.contains(row) == true
            }
            guard !Task.isCancelled, previewTicket == ticket, selection == row, scenePhase == .active else { return }
            guard verified, LocalPhotoPreview.allowed else {
                clearPreview()
                timeline = nil
                message = "Photo access or this result changed. Search again to check what’s available."
                return
            }
            refreshPreviewExpiry(ticket: ticket)
        }
    }

    private func discard() {
        clearPreview()
        ticket = UUID()
        timeline = nil
        message = nil
        busy = false
    }

    private func load(cursor: String? = nil) async {
        guard !busy, scenePhase != .background else { return }
        let selectedMonth = month.trimmingCharacters(in: .whitespacesAndNewlines)
        guard selectedMonth.isEmpty || selectedMonth.range(of: #"^[0-9]{4}-(0[1-9]|1[0-2])$"#, options: .regularExpression) != nil else {
            message = "Enter a month as YYYY-MM, for example 2026-10."
            return
        }
        busy = true
        clearVisualSearch()
        visualBatch = 0
        selection = nil
        clearPreview()
        timeline = nil
        message = nil
        let query = (month, kind, onlyFavourites)
        let current = UUID()
        ticket = current
        defer { if ticket == current { busy = false } }
        do {
            let recent = try await readPage(selectedMonth, query.1, query.2, cursor)
            guard !Task.isCancelled, ticket == current, scenePhase != .background, query == (month, kind, onlyFavourites) else { return }
            pageCursor = cursor
            timeline = recent
            message = nil
        } catch {
            if !Task.isCancelled, ticket == current, scenePhase != .background { timeline = nil; message = cursor == nil ? "Atlas couldn’t read photo details. Check Photos access in Settings." : "Atlas couldn’t open that page. Run the search again for the current photos." }
        }
    }
}
