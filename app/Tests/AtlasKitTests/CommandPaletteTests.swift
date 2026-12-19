import XCTest
@testable import AtlasKit

final class CommandPaletteTests: XCTestCase {
    func testPaletteRespectsAvailableAreasAndExistingDrafts() {
        let offline = Availability(library: false, lifeAreas: ["Travel"])
        XCTAssertEqual(CommandPalette.choices("finance", availability: offline, canDraftAsk: false, canDraftLibrary: true), [])
        XCTAssertEqual(CommandPalette.choices("trav", availability: offline, canDraftAsk: false, canDraftLibrary: false), [.go(.lifeArea("Travel"))])
        XCTAssertEqual(CommandPalette.choices("  invoices  ", availability: offline, canDraftAsk: true, canDraftLibrary: true), [.draftAsk("invoices")])
        XCTAssertEqual(CommandPalette.choices("invoice", availability: Availability(library: true), canDraftAsk: false, canDraftLibrary: true), [.draftLibrary("invoice")])
    }
}
