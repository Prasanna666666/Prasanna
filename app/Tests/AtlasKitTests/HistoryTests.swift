import XCTest
@testable import AtlasKit

/// UC-031 / UC-008 / UC-012 at the app level: the history comes from the Core (so it survives a restart), search sends one clean line, a change is applied only
/// once the Core confirms it, delete removes the entry, and an answer the Core withheld is never shown. Synthetic data only.
@MainActor
final class HistoryTests: XCTestCase {
    final class ScriptedCore: HistoryClient {
        var listing: [String: Any] = ["items": [], "more": false]
        var answerValue: [String: Any] = ["answer": "Synthetic answer", "citations": [], "limitations": []]
        var changeError: Error?
        var changeReply: [String: Any]?
        var queries: [(String, String)] = []
        var changes: [(String, String)] = []
        var answersFetched = 0

        func conversations(query: String, scope: String) throws -> [String: Any] { queries.append((query, scope)); return listing }
        func changeConversation(_ taskID: String, change: String) throws -> [String: Any] {
            changes.append((taskID, change))
            if let changeError { throw changeError }
            if let changeReply { return changeReply }
            switch change {
            case "delete": return ["task_id": taskID, "change": change, "pinned": false, "archived": false, "deleted": true]
            case "pin": return ["task_id": taskID, "change": change, "pinned": true, "archived": false, "deleted": false]
            case "archive": return ["task_id": taskID, "change": change, "pinned": false, "archived": true, "deleted": false]
            default: return ["task_id": taskID, "change": change, "pinned": false, "archived": false, "deleted": false]
            }
        }
        func answer(_ taskID: String) throws -> [String: Any] { answersFetched += 1; return answerValue }
    }

    private func item(_ id: String, _ question: String, at: String, answer: String = "ready", pinned: Bool = false, archived: Bool = false) -> [String: Any] {
        ["task_id": id, "question": question, "state": "completed", "created_at": at, "pinned": pinned, "archived": archived, "answer": answer]
    }

    private func page(_ core: ScriptedCore) async -> HistoryPage? {
        guard case .loaded(let page) = await HistoryRunner.load(client: core, query: "", scope: .active) else { return nil }
        return page
    }

    func testTheHistoryIsReadFromTheCoreSoPastQuestionsSurviveARestart() async {
        let core = ScriptedCore()
        core.listing = ["items": [item("task-0002", "Synthetic newer", at: "2026-11-28T10:00:00+00:00"), item("task-0001", "Synthetic older", at: "2026-11-27T10:00:00+00:00")], "more": false]
        let fresh = await page(core)  // a new app model after a relaunch: nothing is kept in memory, the Core's store is the history
        XCTAssertEqual(fresh?.entries.map { $0.question }, ["Synthetic newer", "Synthetic older"])
        XCTAssertEqual(fresh?.entries.first?.stateLine, TaskPhase.completed.label)
        XCTAssertEqual(core.queries.first?.1, "active")
    }

    func testDeletionRequiresConfirmationForTheRequestedQuestion() async throws {
        let core = ScriptedCore()
        let entry = HistoryEntry(id: "task-0001", question: "Synthetic question", createdAt: "t", state: "completed", pinned: false, archived: false, answer: .ready)
        try await HistoryRunner.delete(client: core, entry: entry)
        XCTAssertEqual(core.changes.last?.0, entry.id)
        XCTAssertEqual(core.changes.last?.1, "delete")

        let unconfirmed: [[String: Any]] = [
            ["task_id": "task-0002", "change": "delete", "deleted": true],
            ["task_id": entry.id, "change": "delete", "deleted": false],
        ]
        for response in unconfirmed {
            core.changeReply = response
            do {
                try await HistoryRunner.delete(client: core, entry: entry)
                XCTFail("An unconfirmed deletion must leave local copies alone")
            } catch AtlasError.core(let code) {
                XCTAssertEqual(code, "internal_error")
            }
        }
    }

    func testSearchSendsOneCleanLineOfAtMostTwoHundredCharacters() async {
        let core = ScriptedCore()
        _ = await HistoryRunner.load(client: core, query: "  invoice\ntotal\t" + String(repeating: "x", count: 300), scope: .all)
        let (sent, scope) = core.queries[0]
        XCTAssertFalse(sent.contains("\n") || sent.contains("\t"))
        XCTAssertEqual(sent.count, 200)
        XCTAssertTrue(sent.hasPrefix("invoice total"))
        XCTAssertEqual(scope, "all")
    }

    func testAnEmptyListingAMalformedRowAndAnUnknownShapeAreSafeStates() {
        guard case .empty = HistoryOutcome.from(["items": [], "more": false]) else { return XCTFail("expected empty") }
        guard case .unavailable(let reason) = HistoryOutcome.from(["something": 1]) else { return XCTFail("expected unavailable") }
        XCTAssertEqual(reason, .unknownState)
        guard case .loaded(let page) = HistoryOutcome.from(["items": [["question": "no id"], item("task-0001", "ok", at: "t")], "more": true]) else { return XCTFail() }
        XCTAssertEqual(page.entries.map { $0.id }, ["task-0001"])
        XCTAssertNotNil(page.moreNote)
    }

    func testAnUnknownAnswerValueIsTreatedAsWithheldNeverAsReadable() {
        guard case .loaded(let page) = HistoryOutcome.from(["items": [item("task-0001", "q", at: "t", answer: "something_new")], "more": false]) else { return XCTFail() }
        XCTAssertEqual(page.entries[0].answer, .withheld)
        XCTAssertEqual(page.entries[0].answerNotice, Withdrawal.removedNotice)
    }

    func testPinMovesAnEntryFirstOnlyAfterTheCoreConfirms() async throws {
        let core = ScriptedCore()
        core.listing = ["items": [item("task-0002", "newer", at: "2026-11-28"), item("task-0001", "older", at: "2026-11-27")], "more": false]
        let before = await page(core)!
        let after = try await HistoryRunner.change(client: core, entry: before.entries[1], change: .pin, page: before, scope: .active)
        XCTAssertEqual(after.entries.map { $0.id }, ["task-0001", "task-0002"])
        XCTAssertTrue(after.entries[0].pinned)
        XCTAssertEqual(core.changes.first?.1, "pin")
    }

    func testAFailedChangeLeavesTheListingAsItWas() async {
        let core = ScriptedCore()
        core.listing = ["items": [item("task-0001", "q", at: "t")], "more": false]
        core.changeError = AtlasError.core(code: "conflict")
        let before = await page(core)!
        do {
            _ = try await HistoryRunner.change(client: core, entry: before.entries[0], change: .delete, page: before, scope: .active)
            XCTFail("expected the Core's refusal")
        } catch {}
        XCTAssertEqual(before.entries.count, 1)
    }

    func testArchiveRemovesTheEntryFromTheCurrentViewAndDeleteRemovesItEverywhere() async throws {
        let core = ScriptedCore()
        core.listing = ["items": [item("task-0002", "b", at: "2"), item("task-0001", "a", at: "1")], "more": false]
        let before = await page(core)!
        let archived = try await HistoryRunner.change(client: core, entry: before.entries[0], change: .archive, page: before, scope: .active)
        XCTAssertEqual(archived.entries.map { $0.id }, ["task-0001"])
        let kept = try await HistoryRunner.change(client: core, entry: before.entries[0], change: .archive, page: before, scope: .all)
        XCTAssertEqual(kept.entries.first(where: { $0.id == "task-0002" })?.archived, true)
        let deleted = try await HistoryRunner.change(client: core, entry: before.entries[1], change: .delete, page: before, scope: .all)
        XCTAssertEqual(deleted.entries.map { $0.id }, ["task-0002"])
        XCTAssertEqual(core.changes.map { $0.1 }, ["archive", "archive", "delete"])
    }

    func testDeleteIsNotOfferedWhileAQuestionIsStillRunning() {
        let running = HistoryEntry(id: "task-0001", question: "q", createdAt: "t", state: "running", pinned: false, archived: false, answer: .pending)
        XCTAssertEqual(running.changes, [.pin, .archive])
        let done = HistoryEntry(id: "task-0002", question: "q", createdAt: "t", state: "completed", pinned: true, archived: true, answer: .ready)
        XCTAssertEqual(done.changes, [.unpin, .unarchive, .delete])
    }

    func testAWithheldAnswerIsNeverFetchedOrShown() async {
        let core = ScriptedCore()
        let withheld = HistoryEntry(id: "task-0001", question: "q", createdAt: "t", state: "completed", pinned: false, archived: false, answer: .withheld)
        guard case .notice(let text) = await HistoryRunner.open(client: core, entry: withheld) else { return XCTFail("expected a notice") }
        XCTAssertEqual(text, Withdrawal.removedNotice)
        XCTAssertEqual(core.answersFetched, 0)
    }

    func testAnAnswerTheCoreWithheldAfterTheListingWasReadIsNotShown() async {
        let core = ScriptedCore()
        core.answerValue = ["answer": "Withheld text", "citations": [], "limitations": ["answer_withheld"]]
        let listedReady = HistoryEntry(id: "task-0001", question: "q", createdAt: "t", state: "completed", pinned: false, archived: false, answer: .ready)
        guard case .notice(let text) = await HistoryRunner.open(client: core, entry: listedReady) else { return XCTFail("expected a notice") }
        XCTAssertEqual(text, Withdrawal.removedNotice)
    }

    func testAReadyAnswerOpensWithItsText() async {
        let core = ScriptedCore()
        let ready = HistoryEntry(id: "task-0001", question: "q", createdAt: "t", state: "completed", pinned: false, archived: false, answer: .ready)
        guard case .answer(let view) = await HistoryRunner.open(client: core, entry: ready) else { return XCTFail("expected the answer") }
        XCTAssertEqual(view.text, "Synthetic answer")
        let ended = HistoryEntry(id: "task-0002", question: "q", createdAt: "t", state: "cancelled", pinned: false, archived: false, answer: .noAnswer)
        guard case .notice = await HistoryRunner.open(client: core, entry: ended) else { return XCTFail("expected a notice") }
        XCTAssertEqual(core.answersFetched, 1)
    }
}

final class HomeContinuityTests: XCTestCase {
    func testDurableHomeRowsUseNewestAllowedActiveConversationsNotPinnedOrder() {
        func row(_ id: String, _ stamp: String, _ access: Set<String>?, _ answer: HistoryAnswer = .ready,
                 archived: Bool = false) -> HistoryEntry {
            HistoryEntry(id: id, question: id, createdAt: stamp, state: "completed", pinned: id == "old",
                         archived: archived, answer: answer, sourceScope: access)
        }
        let date = "2026-12-18T15:00:00Z"
        let page = HistoryPage(entries: [
            row("old", "2026-12-17T15:00:00Z", []),
            row("archived", date, [], archived: true),
            row("denied", date, ["health"]),
            row("withheld", date, [], .withheld),
            row("unknown", date, nil),
            row("bad date", "yesterday", []),
            row("b", date, ["documents"], .pending),
            row("a", date, []),
            row("a", date, []),
            row("c", date, ["documents"]),
        ], more: true)
        XCTAssertEqual(HomeContinuity.entries(page, permitted: ["documents"]).map(\.id), ["a", "b", "c"])
        XCTAssertEqual(HomeContinuity.entries(page, permitted: []).map(\.id), ["a", "old"])
    }
}
