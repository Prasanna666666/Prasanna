import Foundation

/// The owner's conversation history (UC-031, UC-008, UC-012): past questions come from the Core's durable task store, so they survive a restart of the app and of
/// the Core. The owner lists them, searches them by question text, pins, archives and deletes them; delete removes the conversation from the Core for good.
/// An answer that cites a source the owner turned off stays withheld: the Core reports it as withheld, and an opened answer that the Core withheld is never shown.

/// Whether a past question's answer can be read now, as the Core reports it.
public enum HistoryAnswer: String {
    case ready, withheld, pending
    case noAnswer = "none"  // the task ended without an answer (not named `none`, which would read as an absent optional)

    /// Fails safe: a value this app does not know is treated as withheld, never as readable.
    public static func from(_ value: String?) -> HistoryAnswer { value.flatMap(HistoryAnswer.init(rawValue:)) ?? .withheld }
}

public struct HistoryEntry: Identifiable, Equatable {
    public let id: String  // the Core's task id
    public let question: String
    public let createdAt: String
    public let state: String
    public var pinned: Bool
    public var archived: Bool
    public let answer: HistoryAnswer
    public let sourceScope: Set<String>?

    public init(id: String, question: String, createdAt: String, state: String, pinned: Bool, archived: Bool, answer: HistoryAnswer, sourceScope: Set<String>? = nil) {
        self.id = id; self.question = question; self.createdAt = createdAt; self.state = state; self.pinned = pinned; self.archived = archived; self.answer = answer; self.sourceScope = sourceScope
    }

    /// The task's state in plain words, never its code.
    public var stateLine: String { TaskPhase.from(coreState: state).label }

    /// What to say instead of an answer; nil when the answer can be opened.
    public var answerNotice: String? {
        switch answer {
        case .ready: return nil
        case .withheld: return Withdrawal.removedNotice
        case .noAnswer:
            let phase = TaskPhase.from(coreState: state)
            if phase == .cancelled || phase == .expired, let end = TaskEnding.ended(phase, reason: nil) {
                return [end.detail, end.nextStep].compactMap { $0 }.joined(separator: " ")
            }
            return "This question ended without an answer."
        case .pending: return "Atlas is still working on this question."
        }
    }

    /// The changes the owner can make to this entry, in the order the screen shows them. Delete is offered only once the question has ended (the Core refuses it before).
    public var changes: [HistoryChange] {
        var out: [HistoryChange] = [pinned ? .unpin : .pin, archived ? .unarchive : .archive]
        if answer != .pending { out.append(.delete) }
        return out
    }
}

/// Which conversations a listing shows.
public enum HistoryScope: String, CaseIterable {
    case active, archived, all

    public var title: String {
        switch self {
        case .active: return "Current"
        case .archived: return "Archived"
        case .all: return "All"
        }
    }

    func shows(_ entry: HistoryEntry) -> Bool {
        switch self {
        case .active: return !entry.archived
        case .archived: return entry.archived
        case .all: return true
        }
    }
}

public enum HistoryChange: String, CaseIterable {
    case pin, unpin, archive, unarchive, delete

    public var label: String {
        switch self {
        case .pin: return "Pin"
        case .unpin: return "Unpin"
        case .archive: return "Archive"
        case .unarchive: return "Move back"
        case .delete: return "Delete"
        }
    }
}

public struct HistoryPage: Equatable {
    public var entries: [HistoryEntry]
    public let more: Bool
    public init(entries: [HistoryEntry], more: Bool) { self.entries = entries; self.more = more }

    public var moreNote: String? { more ? "Only the most recent conversations are listed. Search to find an older one." : nil }
}

public enum HistoryOutcome {
    public static let maxQueryLength = 200

    /// The search words as the Core accepts them: one line without control characters, at most 200 characters.
    public static func query(_ text: String) -> String {
        let line = text.unicodeScalars.map { CharacterSet.controlCharacters.contains($0) ? " " : String($0) }.joined()
        return String(line.trimmingCharacters(in: .whitespaces).prefix(maxQueryLength))
    }

    /// The Core's listing as a state the screen can always show. A row without an id or a question is dropped; an empty listing is `.empty`.
    public static func from(_ response: [String: Any]) -> LoadState<HistoryPage> {
        guard let items = response["items"] as? [[String: Any]] else { return .unavailable(.unknownState) }
        let entries: [HistoryEntry] = items.compactMap { item in
            guard let id = item["task_id"] as? String, !id.isEmpty, let question = item["question"] as? String else { return nil }
            return HistoryEntry(
                id: id, question: question, createdAt: item["created_at"] as? String ?? "", state: item["state"] as? String ?? "",
                pinned: item["pinned"] as? Bool ?? false, archived: item["archived"] as? Bool ?? false, answer: HistoryAnswer.from(item["answer"] as? String),
                sourceScope: (item["source_scope"] as? [String]).map { Set($0) }
            )
        }
        let page = HistoryPage(entries: entries, more: response["more"] as? Bool ?? false)
        return entries.isEmpty ? .empty : .loaded(page)
    }

    /// The listing after the Core confirmed a change: a deleted entry is gone, an entry that no longer belongs to the scope leaves it, and pinned entries come first
    /// (the Core's newest-first order is kept within each group). A result for another entry, or one that does not confirm anything, changes nothing.
    public static func applying(_ result: [String: Any], to page: HistoryPage, scope: HistoryScope) -> HistoryPage {
        guard let id = result["task_id"] as? String, let index = page.entries.firstIndex(where: { $0.id == id }) else { return page }
        var entries = page.entries
        if result["deleted"] as? Bool == true {
            entries.remove(at: index)
            return HistoryPage(entries: entries, more: page.more)
        }
        guard let pinned = result["pinned"] as? Bool, let archived = result["archived"] as? Bool else { return page }
        entries[index].pinned = pinned
        entries[index].archived = archived
        let shown = entries.filter { scope.shows($0) }
        let ordered = shown.sorted { a, b in
            if a.pinned != b.pinned { return a.pinned }
            return a.createdAt != b.createdAt ? a.createdAt > b.createdAt : a.id > b.id  // the Core's order: pinned, then newest, then id
        }
        return HistoryPage(entries: ordered, more: page.more)
    }
}

/// What opening a past question shows: its answer, or why there is none.
public enum HistoryOpened {
    case answer(AnswerView)
    case notice(String)
}

/// The Core calls the history needs. `CoreClient` is the real one; the tests use a scripted one.
public protocol HistoryClient: AnyObject {
    func conversations(query: String, scope: String) throws -> [String: Any]
    func changeConversation(_ taskID: String, change: String) throws -> [String: Any]
    func answer(_ taskID: String) throws -> [String: Any]
}

extension CoreClient: HistoryClient {}

@MainActor
public enum HistoryRunner {
    /// Load (or search) the owner's history.
    public static func load(client: HistoryClient, query: String, scope: HistoryScope) async -> LoadState<HistoryPage> {
        let words = HistoryOutcome.query(query)
        do {
            let response = try await Task.detached { try client.conversations(query: words, scope: scope.rawValue) }.value
            return HistoryOutcome.from(response)
        } catch {
            return .failed((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }

    /// Ask the Core to make one change, and return the listing as the Core confirmed it. Nothing is removed or moved before the Core confirms.
    public static func change(client: HistoryClient, entry: HistoryEntry, change: HistoryChange, page: HistoryPage, scope: HistoryScope) async throws -> HistoryPage {
        let id = entry.id, what = change.rawValue
        let result = try await Task.detached { try client.changeConversation(id, change: what) }.value
        return HistoryOutcome.applying(result, to: page, scope: scope)
    }

    /// Delete only when the Core confirms it removed the requested conversation.
    public static func delete(client: HistoryClient, entry: HistoryEntry) async throws {
        let id = entry.id
        let result = try await Task.detached { try client.changeConversation(id, change: HistoryChange.delete.rawValue) }.value
        guard result["task_id"] as? String == id, result["change"] as? String == HistoryChange.delete.rawValue, result["deleted"] as? Bool == true else {
            throw AtlasError.core(code: "internal_error")
        }
    }

    /// Open a past question. Only an answer the Core reports as ready is fetched; an answer the Core withheld (a source it used was turned off) is never shown, even
    /// if the listing was read before the source was turned off.
    public static func open(client: HistoryClient, entry: HistoryEntry) async -> HistoryOpened {
        if let notice = entry.answerNotice { return .notice(notice) }
        let id = entry.id
        do {
            let raw = try await Task.detached { try client.answer(id) }.value
            if (raw["limitations"] as? [String] ?? []).contains("answer_withheld") { return .notice(Withdrawal.removedNotice) }
            return .answer(AnswerView(raw))
        } catch {
            return .notice((error as? AtlasError)?.message ?? Catalogue.shared.error("internal_error"))
        }
    }
}

/// Home uses the same durable conversations as Ask and never restores a stale in-memory activity row.
public enum HomeContinuity {
    public static let visibleCount = 3

    public static func entries(_ page: HistoryPage, permitted: Set<String>) -> [HistoryEntry] {
        let eligible = page.entries.compactMap { entry -> (HistoryEntry, Date)? in
            guard !entry.archived, entry.answer == .ready || entry.answer == .pending,
                  let originalScope = entry.sourceScope, originalScope.isSubset(of: permitted),
                  let date = SourceAccessHistory.date(entry.createdAt) else { return nil }
            return (entry, date)
        }
        let newest = eligible.sorted { left, right in
            left.1 == right.1 ? left.0.id < right.0.id : left.1 > right.1
        }
        var seen = Set<String>()
        return newest.compactMap { seen.insert($0.0.id).inserted ? $0.0 : nil }.prefix(visibleCount).map { $0 }
    }
}
