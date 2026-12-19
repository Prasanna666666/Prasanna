import CoreGraphics
import XCTest

/// Runs the system's own accessibility audit (contrast, hit-region size, Dynamic Type, labels, clipped text) over the phone app's screens and keeps a screenshot of each as an attachment of the test result.
/// It starts the app in a state with no pairing, which is the first thing a person sees.
final class AccessibilityAuditTests: XCTestCase {
    override func setUpWithError() throws { continueAfterFailure = false }

    private func keep(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    private func audit(_ app: XCUIApplication, excluding: XCUIAccessibilityAuditType = []) throws {
        try app.performAccessibilityAudit(for: XCUIAccessibilityAuditType.all.subtracting(excluding)) { issue in
            let element = issue.element.map { "\($0.elementType.rawValue) '\($0.label)' \($0.identifier)" } ?? "no element"
            let line = "AUDIT ISSUE: \(issue.auditType) | \(issue.compactDescription) | \(issue.detailedDescription) | \(element)"
            print(line)  // shows in the CI log, so a finding names the element it is about
            self.add(XCTAttachment(string: line))
            // The one exemption is separately measured by testThePairButtonReallyGrowsWithTheTextSize.
            // Never waive contrast findings based on unrelated light or dark pixels in a screenshot.
            return issue.auditType == .dynamicType && (issue.element?.label ?? "") == "Pair"
        }
    }

    /// The behaviour the audit's Dynamic Type check is meant to establish, measured directly: the main action is taller at the largest text size than at the default.
    func testThePairButtonReallyGrowsWithTheTextSize() throws {
        func height(_ arguments: [String]) -> CGFloat {
            let app = XCUIApplication()
            app.launchArguments += arguments
            app.launch()
            defer { app.terminate() }
            _ = app.staticTexts["Pair with your Mac"].waitForExistence(timeout: 10)
            for _ in 0..<6 where !app.buttons["Pair"].exists { app.swipeUp() }
            return app.buttons["Pair"].frame.height
        }
        let normal = height([])
        let largest = height(["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"])
        XCTAssertGreaterThan(normal, 0)
        XCTAssertGreaterThan(largest, normal, "the main action must grow with the text size (normal \(normal), largest \(largest))")
    }

    /// With a code typed.
    func testThePairingScreenWithACodeTypedPassesTheFullAccessibilityAudit() throws {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.staticTexts["Pair with your Mac"].waitForExistence(timeout: 10), "the first screen explains how to pair")
        let field = app.textFields.firstMatch.exists ? app.textFields.firstMatch : app.textViews.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText("atlas")
        keep(app, "pairing-screen-code-typed")
        try audit(app)
    }

    /// As first shown, with nothing typed. The Pair button is never disabled (it says what is missing instead), so every audit applies.
    func testThePairingScreenAsFirstShownPassesTheFullAccessibilityAudit() throws {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.staticTexts["Pair with your Mac"].waitForExistence(timeout: 10))
        // Let the first screen finish laying out (the Pair button) before the audit measures it; the audit times out on a screen still settling.
        XCTAssertTrue(app.buttons["Pair"].waitForExistence(timeout: 10) && app.buttons["Pair"].isHittable, "the main action is laid out before the audit")
        keep(app, "pairing-screen")
        try audit(app)
    }

    func testAnEmptyPairingAttemptPresentsRecoveryOnTheSameScreen() throws {
        let app = XCUIApplication()
        app.launch()
        defer { app.terminate() }
        XCTAssertTrue(app.staticTexts["Pair with your Mac"].waitForExistence(timeout: 10))
        let pair = app.buttons["Pair"]
        XCTAssertTrue(pair.exists)
        pair.tap()
        let message = app.staticTexts["Paste or scan the pairing code your Mac shows first."]
        XCTAssertTrue(message.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Pair with your Mac"].exists)
        XCTAssertFalse(app.tabBars.firstMatch.exists)
    }

    func testThePairingScreenStillWorksAtTheLargestTextSize() throws {
        let app = XCUIApplication()
        app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        app.launch()
        XCTAssertTrue(app.staticTexts["Pair with your Mac"].waitForExistence(timeout: 10))
        for _ in 0..<6 where !app.buttons["Pair"].exists { app.swipeUp() }  // a long form scrolls; the action must be reachable by scrolling
        XCTAssertTrue(app.buttons["Pair"].exists, "the main action is reachable at the largest text size")
        keep(app, "pairing-screen-largest-text")
    }

}

extension AccessibilityAuditTests {
    func testRealAskEvidenceAndDraftControlsRemainReachableAtTheLargestTextSizeWithoutPairing() throws {
        let app = XCUIApplication()
        app.launchEnvironment["ATLAS_INTERNAL_ACCESSIBILITY_FIXTURE"] = "1"
        app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        app.launch()
        defer { app.terminate() }
        XCTAssertTrue(app.navigationBars["Ask"].waitForExistence(timeout: 10))
        let citation = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@", "Page 2")).firstMatch
        for _ in 0..<6 where !citation.isHittable { app.swipeUp() }
        XCTAssertTrue(citation.isHittable)
        citation.tap()
        let done = app.buttons["Done"]
        XCTAssertTrue(done.waitForExistence(timeout: 10), "The evidence sheet has an accessible close action.")
        XCTAssertTrue(app.staticTexts["Documents · Page 2"].exists)
        done.tap()
        XCTAssertTrue(citation.waitForExistence(timeout: 10), "Closing the sheet restores the same question and citation.")
        let send = app.buttons["send-question"]
        XCTAssertTrue(send.exists)
        XCTAssertFalse(send.isEnabled, "An empty draft cannot be sent by keyboard or touch.")
        keep(app, "paired-ask-largest-text-synthetic")
    }
}

extension AccessibilityAuditTests {
    func testCalendarReviewNamesTheFrozenZoneAtLargeTextInBothSupportedRegions() throws {
        for zone in ["Europe/Amsterdam", "Asia/Kolkata"] {
            let app = XCUIApplication()
            app.launchEnvironment["ATLAS_INTERNAL_ACCESSIBILITY_FIXTURE"] = "1"
            app.launchEnvironment["ATLAS_INTERNAL_REGION_FIXTURE"] = zone
            app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
            app.launch()
            XCTAssertTrue(app.navigationBars["Add to Calendar"].waitForExistence(timeout: 10))
            let local = app.descendants(matching: .any)["atlas-record-saved-start"].firstMatch
            for _ in 0..<4 where !local.isHittable { app.swipeUp() }
            XCTAssertTrue(local.exists && local.label.contains(zone), "The review names the frozen date zone even when text is large.")
            XCTAssertFalse(app.buttons["Add"].isEnabled, "An empty draft cannot be sent.")
            keep(app, "regional-offline-calendar-" + zone.replacingOccurrences(of: "/", with: "-"))
            app.terminate()
        }
    }
}
