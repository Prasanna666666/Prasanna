import AtlasKit
import SwiftUI

enum SavedContextPreference {
    static let automaticKey = "atlas.memory.show-context-with-answers"
}

/// A one-question inspection, outside the question runner, model prompt and durable history.
struct QuestionMemoryPreview: View {
    let question: String
    let epoch: UUID
    let allowed: Bool
    let read: (String) async throws -> LoadState<[MemoryItem]>
    var answered = false
    var automatic = false
    @Environment(\.scenePhase) private var scenePhase
    @State private var suppressedQuestion: String?
    @State private var lookup: Lookup?
    @State private var confirmation: Confirmation?
    @State private var result: LoadState<[MemoryItem]> = .idle

    private struct Configuration: Equatable {
        let question: String
        let epoch: UUID
        let available: Bool
        let automatic: Bool
    }

    private var configuration: Configuration {
        .init(question: question, epoch: epoch, available: allowed && scenePhase == .active, automatic: answered && automatic)
    }

    private struct Lookup: Equatable {
        let id = UUID()
        let question: String
        let query: String
        let epoch: UUID
    }

    private struct Confirmation: Equatable {
        let id = UUID()
        let lookup: Lookup
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            HStack {
                Button(answered ? "Show saved context for this answer" : "Check saved context") { start() }
                    .disabled(!allowed || scenePhase != .active || (!answered && MemoryRecallIntent.selectedTopic(from: question) == nil))
                if lookup != nil {
                    Button(answered ? "Hide saved context" : "Clear preview") {
                        if answered { suppressedQuestion = question }
                        clear()
                    }
                }
            }
            if lookup != nil {
                Text(answered ? "Current saved facts. These statements aren’t part of the model’s answer." : "Preview only. These facts aren’t added to your question or used by the model.").font(.caption)
            }
            switch result {
            case .loaded(let rows), .partial(let rows, _):
                ForEach(rows.prefix(3), id: \.memoryId) { row in
                    VStack(alignment: .leading) {
                        if let topic = row.topic { Text(topic).font(.headline) }
                        Text(row.text)
                        Text(row.sourceLine + " · " + row.confidenceLine).font(.caption)
                    }
                }
                if rows.count > 3 { Text("Showing three matches. Use saved-fact lookup to see more.").font(.caption) }
                if case .partial(_, let notice) = result { Text(notice).font(.caption) }
            case .loading: ProgressView("Checking current saved facts…")
            case .empty: StateNotice(text: answered ? "No current named fact matches this question." : "No current named fact matches this question. Your draft is unchanged.")
            case .denied(let reason), .failed(let reason): StateNotice(text: reason, style: .warning)
            case .unavailable(let reason): StateNotice(text: reason.message, style: .warning)
            case .idle: EmptyView()
            }
        }
        .onChange(of: configuration, initial: true) { previous, current in
            clear()
            if previous.question != current.question { suppressedQuestion = nil }
            if current.available && current.automatic && suppressedQuestion != question { start() }
        }
        .onDisappear { clear() }
        .task(id: lookup?.id) { if let lookup { await check(lookup) } }
        .task(id: confirmation?.id) {
            guard let receipt = confirmation else { return }
            do { try await Task.sleep(for: .seconds(20)) } catch { return }
            guard isCurrent(receipt.lookup), confirmation == receipt else { return }
            deny("Saved context couldn’t be rechecked in time. Check again to review what’s current.")
        }
        .task(id: firstExpiry) {
            guard let expiry = firstExpiry, let requested = lookup else { return }
            while Date() < expiry {
                do { try await Task.sleep(for: .seconds(min(3600, max(0, expiry.timeIntervalSinceNow)))) } catch { return }
            }
            guard isCurrent(requested), firstExpiry == expiry else { return }
            deny("A displayed fact expired. Check again to review what’s current.")
        }
    }

    private var firstExpiry: Date? { shownFacts(result)?.compactMap(\.expiresAt).min() }

    private func start() {
        guard allowed, scenePhase == .active, let query = (answered ? Optional(question) : MemoryRecallIntent.selectedTopic(from: question)) else { return }
        confirmation = nil
        result = .loading
        lookup = Lookup(question: question, query: query, epoch: epoch)
    }

    private func clear() { lookup = nil; confirmation = nil; result = .idle }

    private func deny(_ reason: String) {
        lookup = nil
        confirmation = nil
        result = .denied(reason)
    }

    private func isCurrent(_ requested: Lookup) -> Bool {
        !Task.isCancelled && lookup == requested && allowed && scenePhase == .active &&
            requested.question == question && requested.epoch == epoch
    }

    private func check(_ requested: Lookup) async {
        let latest = await currentMatches(requested)
        guard isCurrent(requested) else { return }
        result = latest
        if shownFacts(latest) != nil { confirmation = Confirmation(lookup: requested) }
        while let expected = shownFacts(latest), isCurrent(requested) {
            do { try await Task.sleep(for: .seconds(15)) } catch { return }
            guard isCurrent(requested) else { return }
            let checked = await currentMatches(requested)
            guard isCurrent(requested) else { return }
            guard shownFacts(checked) == expected,
                  !expected.contains(where: { $0.expiresAt.map { $0 <= Date() } ?? false }) else {
                deny("Saved context changed or couldn’t be confirmed. Check again to review what’s current.")
                return
            }
            confirmation = Confirmation(lookup: requested)
        }
    }

    private func currentMatches(_ requested: Lookup) async -> LoadState<[MemoryItem]> {
        do {
            let listing = try await read(requested.query)
            switch listing {
            case .loaded(let rows):
                let named = rows.filter { $0.topic != nil }
                return named.isEmpty ? .empty : .loaded(named)
            case .partial(let rows, _):
                let named = rows.filter { $0.topic != nil }
                return .partial(named, note: "The lookup was capped, so other saved matches may exist.")
            default: return listing
            }
        } catch { return .failed(MemoryOutcome.errorMessage(error)) }
    }

    private func shownFacts(_ value: LoadState<[MemoryItem]>) -> [MemoryItem]? {
        switch value {
        case .loaded(let rows), .partial(let rows, _): return rows.isEmpty ? nil : Array(rows.prefix(3))
        default: return nil
        }
    }
}
