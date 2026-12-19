import XCTest
@testable import AtlasKit

final class PaperworkQueueTests: XCTestCase {
    func testQuickResolutionDoesNotRewriteDeadlineOrPrivateNotes() throws {
        let row = OwnRecord(id: "letter", title: "Test", date: "2026-12-01", version: 7,
                            fields: ["status": "open", "due_on": "2026-12-11", "letter_notes": "Private text"])
        let payload = try XCTUnwrap(PaperworkQueue.togglePayload(row))
        XCTAssertEqual(payload["expected_version"] as? Int, 7)
        XCTAssertEqual(payload["fields"] as? [String: String], ["status": "resolved"])
        XCTAssertNil(payload["title"])
    }

    func testOpenConfirmedDeadlinesSortFirstWithoutGuessingDatesOrReopeningLetters() {
        func letter(_ id: String, status: String, due: String?) -> OwnRecord {
            var fields = ["status": status]
            fields["due_on"] = due
            return OwnRecord(id: id, title: id, date: "2026-12-01", version: 1, fields: fields)
        }
        let items = [
            letter("closed", status: "resolved", due: "2026-12-01"),
            letter("undated", status: "open", due: nil),
            letter("later", status: "open", due: "2026-12-31"),
            letter("bad", status: "open", due: "2026-02-31"),
            letter("sooner", status: "open", due: "2026-12-17"),
        ]
        XCTAssertEqual(PaperworkQueue.ordered(items).map(\.id), ["sooner", "later", "undated", "bad", "closed"])
    }
}

final class RecordsTests: XCTestCase {
    func testGroceryCheckmarkRetainsQuantityAndUsesTheCurrentRevision() {
        let row = OwnRecord(id: "g1", title: "Milk", date: "2026-12-14", version: 3,
                            fields: ["quantity": "2 cartons", "note": "unsweetened", "status": "needed"])
        var draft = RecordDraft(grocery: row)
        XCTAssertFalse(draft.bought)
        draft.bought = true
        let edit = draft.groceryEditPayload(for: row)
        XCTAssertEqual(edit?["expected_version"] as? Int, 3)
        XCTAssertEqual(edit?["fields"] as? [String: String], ["quantity": "2 cartons", "note": "unsweetened", "status": "bought"])
    }

    func testTripJournalChangesOnlyLocalStatusAndDatedVisitLists() {
        let row = OwnRecord(id: "trip-japan", title: "Japan", date: "2026-09-20", version: 5, fields: ["booking": "keep"])
        var journal = TripJournal(record: row)
        journal.status = .visited
        journal.places = " Tokyo \n\n Kyoto "
        journal.events = "Badminton"
        let edit = journal.editPayload(for: row)
        XCTAssertEqual(edit?["expected_version"] as? Int, 5)
        XCTAssertEqual(edit?["fields"] as? [String: String], [
            "journey_status": "visited", "visited_places": "Tokyo\nKyoto", "attended_events": "Badminton",
        ])
    }

    func testCopiedGroceryListOmitsBoughtItemsAndPrivateNotes() {
        let needed = OwnRecord(id: "g1", title: "Milk", date: "2026-12-14", version: 1,
                               fields: ["status": "needed", "quantity": "2 cartons", "note": "private"])
        let bought = OwnRecord(id: "g2", title: "Bread", date: "2026-12-14", version: 2, fields: ["status": "bought"])
        XCTAssertEqual(GroceryChecklist.copyable([needed, bought]), "• Milk (2 cartons)")
    }

    func testInventoryReferencesRoundTripWithoutAppearingInTheList() {
        let state = RecordsOutcome.from(["records": [["id": "i1", "title": "Monitor", "date": "2026-12-14",
            "version": 1, "fields": ["receipt_ref": "invoice.pdf", "serial_ref": "SER-904", "return_by": "2026-12-15"]]]])
        guard case .loaded(let rows) = state, let row = rows.first else { return XCTFail("expected inventory") }
        var draft = RecordDraft(inventory: row)
        XCTAssertFalse(draft.returned)
        XCTAssertEqual(draft.receiptReference, "invoice.pdf")
        XCTAssertFalse(row.detail(for: .inventory).contains("SER-904"))
        draft.returned = true
        let fields = draft.inventoryEditPayload(for: row)?["fields"] as? [String: String]
        XCTAssertEqual(fields?["ownership_status"], "returned")
        XCTAssertEqual(fields?["receipt_ref"], "invoice.pdf")
        XCTAssertEqual(fields?["serial_ref"], "SER-904")
    }

    func testInventoryRepairAndSaleKeepNotesOutOfListDetails() {
        let row = OwnRecord(id: "repair", title: "Monitor", date: "2026-12-14", version: 3,
                            fields: ["ownership_status": "owned", "repair_status": "in_progress",
                                     "repair_due": "2026-12-16", "repair_note": "Private reference"])
        var draft = RecordDraft(inventory: row)
        XCTAssertEqual(draft.repair.rawValue, "in_progress")
        XCTAssertTrue(row.detail(for: .inventory).contains("Follow up 2026-12-16"))
        XCTAssertFalse(row.detail(for: .inventory).contains("Private reference"))
        draft.ownership = .sold
        let fields = draft.inventoryEditPayload(for: row)?["fields"] as? [String: String]
        XCTAssertEqual(fields?["ownership_status"], "sold")
        XCTAssertEqual(fields?["repair_note"], "Private reference")
    }

    func testTheCoreListBecomesRowsAndAnEmptyListIsAnEmptyStateNotABlankPanel() {
        let state = RecordsOutcome.from(["records": [["id": "n1", "title": "Passport", "date": "2026-10-18T00:00:00+00:00", "version": 2, "fields": ["text": "Renew it."]]]])
        guard case .loaded(let rows) = state else { return XCTFail("expected rows") }
        XCTAssertEqual(rows.first?.detail(for: .notes), "Renew it.")
        XCTAssertEqual(rows.first?.version, 2)
        XCTAssertNotNil(RecordsOutcome.from(["records": []]).notice)
        guard case .unavailable = RecordsOutcome.from([:]) else { return XCTFail("expected unavailable") }
    }

    func testADraftSaysWhatIsWrongInPlainWordsAndOnlyAValidDraftHasAPayload() {
        var note = RecordDraft(domain: .notes)
        XCTAssertEqual(note.problem(), "Enter a title.")
        note.title = "Passport"
        XCTAssertEqual(note.problem(), "Write the note.")
        XCTAssertNil(note.createPayload(id: "x", now: Date()))
        note.text = "Renew it."
        XCTAssertNil(note.problem())
        let payload = note.createPayload(id: "notes-1", now: Date(timeIntervalSince1970: 0))!
        XCTAssertEqual(payload["id"] as? String, "notes-1")
        XCTAssertEqual((payload["fields"] as? [String: String])?["text"], "Renew it.")

        var event = RecordDraft(domain: .calendar)
        event.title = "Dentist"
        XCTAssertEqual(event.problem(), "Choose when it starts.")
        event.starts = Date(timeIntervalSince1970: 3600)
        event.ends = Date(timeIntervalSince1970: 0)
        XCTAssertEqual(event.problem(), "The end cannot be before the start.")
        event.ends = Date(timeIntervalSince1970: 7200)
        let fields = event.createPayload(id: "calendar-1", now: Date())!["fields"] as? [String: String]
        XCTAssertEqual(fields?["starts"], "1970-01-01T01:00:00Z")
        XCTAssertEqual(fields?["ends"], "1970-01-01T02:00:00Z")
        XCTAssertNil(fields?["location"])  // an empty optional field is not sent

        var person = RecordDraft(domain: .contacts)
        XCTAssertEqual(person.problem(), "Enter a name.")
        person.title = "Jansen"
        person.phone = "0612345678"
        XCTAssertEqual((person.createPayload(id: "contacts-1", now: Date())!["fields"] as? [String: String])?["phone"], "0612345678")
    }

    func testIdsAreAcceptedByTheCoreAndTheAreasKnowTheirActions() {
        let id = RecordIdentity.make(domain: .notes)
        XCTAssertTrue(id.hasPrefix("notes-"))
        XCTAssertNotNil(id.range(of: "^[A-Za-z0-9._-]{1,120}$", options: .regularExpression))
        for domain in OwnDomain.allCases {
            XCTAssertEqual(domain.createAction, domain.rawValue + ".create")
            XCTAssertEqual(OwnDomain(areaTitle: domain.title), domain)
            XCTAssertFalse(domain.emptyText.isEmpty)
            XCTAssertFalse(domain.symbol.isEmpty)
        }
        XCTAssertNil(OwnDomain(areaTitle: "Finance"))
    }
}

final class TravelTests: XCTestCase {
    func testATripNeedsAPlaceAndAStartAndBuildsTheCoresPayload() {
        var trip = RecordDraft(domain: .travel)
        XCTAssertEqual(trip.problem(), "Enter where you are going.")
        trip.title = "Lisbon"
        XCTAssertEqual(trip.problem(), "Choose when it starts.")
        let start = Date(timeIntervalSince1970: 1_800_000_000)
        trip.starts = start
        trip.ends = start.addingTimeInterval(-60)
        XCTAssertEqual(trip.problem(), "The end cannot be before the start.")
        trip.ends = start.addingTimeInterval(86_400)
        trip.booking = "ABC123"
        XCTAssertNil(trip.problem())
        let payload = trip.createPayload(id: "travel-1", now: start)
        let fields = payload?["fields"] as? [String: String]
        XCTAssertEqual(fields?["booking"], "ABC123")
        XCTAssertNotNil(fields?["starts"]); XCTAssertNotNil(fields?["ends"])
        XCTAssertNil(fields?["location"])  // a trip has a booking, not a calendar location
        XCTAssertEqual(payload?["title"] as? String, "Lisbon")
    }

    func testTravelIsAnAreaWithItsOwnActionsAndRowDetail() {
        XCTAssertEqual(OwnDomain(areaTitle: "Travel"), .travel)
        XCTAssertEqual(OwnDomain.travel.createAction, "travel.create")
        XCTAssertTrue(OwnDomain.travel.hasDates && OwnDomain.calendar.hasDates && !OwnDomain.notes.hasDates)
        let row = OwnRecord(id: "travel-1", title: "Lisbon", date: "2026-12-01", version: 1, fields: ["starts": "2026-12-01T09:00:00Z", "booking": "ABC123"])
        XCTAssertEqual(row.detail(for: .travel), "Planned · 2026-12-01T09:00:00Z · ABC123")
    }
}

extension RecordsTests {
    func testTripCheckmarksSendOnlyOneVersionedFieldAndDoNotInferBooking() {
        let old = OwnRecord(id: "trip-1", title: "Lisbon", date: "2026-12-29", version: 3, fields: ["booking": "REF"])
        XCTAssertTrue(TripPreparation.allCases.allSatisfy { !$0.isChecked(in: old) })
        let add = TripPreparation.route.editPayload(for: old)
        XCTAssertEqual(add["id"] as? String, "trip-1")
        XCTAssertEqual(add["expected_version"] as? Int, 3)
        XCTAssertEqual(add["fields"] as? [String: String], ["route_checked": "yes"])
        let reviewed = OwnRecord(id: old.id, title: old.title, date: old.date, version: 4, fields: ["route_checked": "yes"])
        XCTAssertEqual(TripPreparation.route.editPayload(for: reviewed)["fields"] as? [String: String], ["route_checked": "no"])
        XCTAssertFalse(TripPreparation.documents.isChecked(in: reviewed))
    }
}

extension RecordsTests {
    func testPackingListKeepsOrderAndAppliesOnlyToTheCurrentRecordVersion() {
        let row = OwnRecord(id: "t1", title: "Trip", date: "2026-12-14", version: 3,
                            fields: ["packing_checklist": "1\tNotebook\n0\tAdapter"])
        var items = TripPacking.items(in: row)
        XCTAssertEqual(items, [.init(name: "Notebook", packed: true), .init(name: "Adapter")])
        items[1].packed = true
        let payload = TripPacking.editPayload(items, for: row)
        XCTAssertEqual(payload?["expected_version"] as? Int, 3)
        XCTAssertEqual(payload?["fields"] as? [String: String], ["packing_checklist": "1\tNotebook\n1\tAdapter"])
        XCTAssertNil(TripPacking.editPayload([.init(name: "multiple\nlines")], for: row))
        XCTAssertNil(TripPacking.editPayload(Array(repeating: .init(name: "Item"), count: TripPacking.maxItems + 1), for: row))
    }
}

extension RecordsTests {
    func testApplicationTracksCompanyStageAndStopsFollowUpWhenClosed() throws {
        let row = OwnRecord(id: "j1", title: "Engineer", date: "2026-12-14", version: 8,
                            fields: ["application_stage": "interview", "employer": "Sample", "status": "open", "due_on": "2026-12-15"])
        XCTAssertTrue(row.detail(for: .projects).contains("Sample · Interview · Follow up"))
        XCTAssertTrue(ProjectReview.question(for: row).contains("Do not send, submit, or update anything"))
        var draft = RecordDraft(project: row)
        draft.applicationStage = .closed
        let wire = try XCTUnwrap(draft.projectEditPayload(for: row))
        let fields = try XCTUnwrap(wire["fields"] as? [String: String])
        XCTAssertEqual(wire["expected_version"] as? Int, 8)
        XCTAssertEqual(fields["application_stage"], "closed")
        XCTAssertEqual(fields["status"], "resolved")
        XCTAssertEqual(fields["employer"], "Sample")
        draft.employer = " "
        XCTAssertNil(draft.projectEditPayload(for: row))
    }
}

extension RecordsTests {
    func testReceiptLookupDraftIncludesOnlyReferenceAndLimitsScope() {
        let row = OwnRecord(id: "i1", title: "Not inserted", date: "2026-12-15", version: 1,
                            fields: ["receipt_ref": "  receipt-123.pdf\n", "serial_ref": "PRIVATE_SERIAL"])
        XCTAssertEqual(InventoryReceiptLookup.query(for: row), "receipt-123.pdf")
        XCTAssertEqual(InventoryReceiptLookup.sources(within: ["finance", "health", "mail", "notes", "documents"]), ["documents", "mail"])
    }
}

extension RecordsTests {
    func testSameWallClockTimeRetainsDistinctOffsetAndNamedZone() {
        let earlier = ScheduledTimeLabel.saved("2024-10-27T00:30:00Z", zone: "Europe/Amsterdam")
        let later = ScheduledTimeLabel.saved("2024-10-27T01:30:00Z", zone: "Europe/Amsterdam")
        XCTAssertEqual(earlier, "2024-10-27 02:30:00 +02:00 · Europe/Amsterdam")
        XCTAssertEqual(later, "2024-10-27 02:30:00 +01:00 · Europe/Amsterdam")
        XCTAssertEqual(ScheduledTimeLabel.saved("2024-10-27T01:30:00Z", zone: nil), "2024-10-27T01:30:00Z")
    }
}

extension RecordsTests {
    func testLegacyPackingSectionsRoundTripWithoutLosingPackedStatusOrGroup() throws {
        let wire = "1\tDocuments\tPassport\n0\tElectronics\tCharger\n1\tUncategorised older item"
        let list = try TripPacking.importPreview(["status": "ready", "item_count": 3, "packed_count": 2, "checklist": wire])
        XCTAssertEqual(list.map(\.section), ["Documents", "Electronics", ""])
        XCTAssertEqual(list.map(\.packed), [true, false, true])
        XCTAssertEqual(TripPacking.wire(list), wire)
        XCTAssertNil(TripPacking.decode("1\tUnknown group\tPassport"))
        XCTAssertThrowsError(try TripPacking.importPreview(["status": "ready", "item_count": 99, "packed_count": 2, "checklist": wire]))
    }
}

extension RecordsTests {
    func testNamedPhoneZonesRetainTheSameInstantAndDistinctAmsterdamsRepeatedHour() throws {
        let amsterdam = try XCTUnwrap(TimeZone(identifier: "Europe/Amsterdam"))
        let kolkata = try XCTUnwrap(TimeZone(identifier: "Asia/Kolkata"))
        let first = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-10-25T00:30:00Z"))
        let second = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-10-25T01:30:00Z"))
        var draft = RecordDraft(domain: .calendar)
        draft.title = "Local fixture"
        draft.starts = first
        draft.ends = second
        draft.startsZone = ScheduledTimeLabel.supportedZone(amsterdam)
        draft.endsZone = ScheduledTimeLabel.supportedZone(kolkata)
        let wire = try XCTUnwrap(draft.createPayload(id: "fixture", now: first))
        let fields = try XCTUnwrap(wire["fields"] as? [String: String])
        XCTAssertEqual(fields["starts"], "2026-10-25T00:30:00Z")
        XCTAssertEqual(fields["ends"], "2026-10-25T01:30:00Z")
        XCTAssertEqual(fields["starts_zone"], "Europe/Amsterdam")
        XCTAssertEqual(fields["ends_zone"], "Asia/Kolkata")
        XCTAssertTrue(try XCTUnwrap(ScheduledTimeLabel.preview(first, zone: amsterdam.identifier)).contains("02:30:00 +02:00"))
        XCTAssertTrue(try XCTUnwrap(ScheduledTimeLabel.preview(second, zone: amsterdam.identifier)).contains("02:30:00 +01:00"))
        XCTAssertTrue(try XCTUnwrap(ScheduledTimeLabel.preview(second, zone: kolkata.identifier)).contains("07:00:00 +05:30"))
    }

    func testSavedCivilDueDayIsLocalizedWithoutChangingDayOrInventingMissingDates() {
        let nl = Locale(identifier: "nl_NL")
        let india = Locale(identifier: "en_IN")
        let row = OwnRecord(id: "letter", title: "Synthetic", date: "2026-12-01", version: 1,
                            fields: ["due_on": "2026-12-03", "status": "open"])
        XCTAssertTrue(row.detail(for: .admin, locale: nl).contains("3 dec"))
        XCTAssertTrue(row.detail(for: .admin, locale: india).contains("3 Dec"))
        XCTAssertNil(RecordedCivilDay.display("2026-02-29", locale: india))
        XCTAssertNil(RecordedCivilDay.display("2026-12-03T00:00:00Z", locale: nl))
    }
}
