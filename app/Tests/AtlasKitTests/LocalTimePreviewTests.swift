import Foundation
import XCTest
@testable import AtlasKit

final class LocalTimePreviewTests: XCTestCase {
    func testAnAmbiguousMinutePreservesBothOffsetsAndDistinctInstants() throws {
        let data = Data(#"""
        {"local_minute":"2024-10-27T02:30","time_zone":"Europe/Amsterdam","state":"ambiguous","choices":[
          {"utc":"2024-10-27T00:30:00+00:00","offset_seconds":7200},
          {"utc":"2024-10-27T01:30:00+00:00","offset_seconds":3600}
        ]}
        """#.utf8)
        let result = try JSONDecoder().decode(LocalTimePreview.self, from: data)
        XCTAssertEqual(result.choices.map(\.offsetLabel), ["UTC+02:00", "UTC+01:00"])
        let first = try XCTUnwrap(result.choices.first?.instant)
        let second = try XCTUnwrap(result.choices.last?.instant)
        XCTAssertEqual(second.timeIntervalSince(first), 3600)
        for domain in [OwnDomain.calendar, .travel] {
            var draft = RecordDraft(domain: domain)
            draft.title = "An event through the time change"
            draft.starts = first
            draft.ends = second
            let fields = draft.createPayload(id: "fold", now: first)?["fields"] as? [String: String]
            XCTAssertEqual(fields?["starts"], "2024-10-27T00:30:00Z")
            XCTAssertEqual(fields?["ends"], "2024-10-27T01:30:00Z")
            draft.starts = second
            draft.ends = first
            XCTAssertEqual(draft.problem(), "The end cannot be before the start.")
            XCTAssertNil(draft.createPayload(id: "fold", now: first))
        }
    }
}
