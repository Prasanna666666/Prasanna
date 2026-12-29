import AtlasMacClient
import XCTest

final class SharedSettingsTests: XCTestCase {
    func testPreferenceKeysRemainCompatibleWithExistingInstallations() {
        XCTAssertEqual(AtlasPreferences.appearanceKey, "atlas.settings.appearance")
        XCTAssertEqual(AtlasPreferences.textSizeKey, "atlas.settings.textSize")
        XCTAssertEqual(AtlasPreferences.startScreenKey, "atlas.settings.startScreen")
        XCTAssertEqual(AtlasPreferences.weatherLineKey, "atlas.settings.weatherLine")
        XCTAssertEqual(AtlasPreferences.insightSourcesOffKey, "atlas.settings.insightSourcesOff")
        XCTAssertEqual(AtlasPreferences.notifyAllKey, "atlas.settings.notify.all")
        XCTAssertEqual(AtlasPreferences.Notice.approvals.key, "atlas.settings.notify.approvals")
        XCTAssertEqual(AtlasPreferences.Notice.bills.key, "atlas.settings.notify.bills")
        XCTAssertEqual(AtlasPreferences.Notice.trips.key, "atlas.settings.notify.trips")
        XCTAssertEqual(AtlasPreferences.Notice.health.key, "atlas.settings.notify.health")
    }

    func testSharedDesignMetricsAreSingleNativeValues() {
        XCTAssertEqual(AtlasDesignMetrics.columnWidth, 720)
        XCTAssertEqual(AtlasDesignMetrics.spacing, 36)
        XCTAssertEqual(AtlasDesignMetrics.displaySize, 34)
        XCTAssertEqual(AtlasDesignMetrics.largeTextScale, 1.2)
        XCTAssertEqual(AtlasDesignMetrics.compactRowPadding, 8)
        XCTAssertEqual(AtlasDesignMetrics.comfortableRowPadding, 14)
    }
}
