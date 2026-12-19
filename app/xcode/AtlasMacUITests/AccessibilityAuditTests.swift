import AppKit
import XCTest

/// The system's accessibility audit over the Mac app's first screen, with a screenshot kept in the test result. The app starts its real Core from the Python named by `ATLAS_CI_PYTHON` (a development override;
/// the packaged app uses the Python inside it), so what is audited is the screen a new owner actually sees.
final class AccessibilityAuditTests: XCTestCase {
    override func setUpWithError() throws { continueAfterFailure = false }

    /// What the flagged element actually rendered: the lightest and darkest pixels in its own screenshot, and their WCAG contrast ratio. The
    /// log carries it, so a contrast finding can be diagnosed from evidence rather than from the source colours.
    static func measuredContrast(_ image: NSImage) -> String {
        guard let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil), let data = cg.dataProvider?.data, let bytes = CFDataGetBytePtr(data) else { return "no pixels" }
        let bpp = cg.bitsPerPixel / 8, row = cg.bytesPerRow
        func lum(_ c: Double) -> Double { let v = c / 255; return v <= 0.03928 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
        var lo = (l: 2.0, rgb: "?"), hi = (l: -1.0, rgb: "?"), counts: [String: Int] = [:]
        for y in stride(from: 0, to: cg.height, by: 2) {
            for x in stride(from: 0, to: cg.width, by: 2) {
                let o = y * row + x * bpp
                let (r, g, b) = (Double(bytes[o + 2]), Double(bytes[o + 1]), Double(bytes[o]))  // BGRA assumed (the macOS screenshot layout); a swapped order shifts luminance slightly but not the ratio's order of magnitude
                let l = 0.2126 * lum(r) + 0.7152 * lum(g) + 0.0722 * lum(b)
                let hex = String(format: "#%02X%02X%02X", Int(r), Int(g), Int(b))
                counts[hex, default: 0] += 1
                if l < lo.l { lo = (l, hex) }
                if l > hi.l { hi = (l, hex) }
            }
        }
        let ratio = (hi.l + 0.05) / (lo.l + 0.05)
        let common = counts.sorted { $0.value > $1.value }.prefix(4).map { "\($0.key)×\($0.value)" }.joined(separator: " ")
        return String(format: "darkest %@, lightest %@, ratio %.2f:1; most common %@ (size %dx%d, %d bpp)", lo.rgb, hi.rgb, ratio, common, cg.width, cg.height, cg.bitsPerPixel)
    }

    private func keep(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.windows.firstMatch.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    func testTheFirstScreenAPersonSeesPassesTheAccessibilityAudit() throws { try audit(appearance: "Light") }

    /// MAC-08 diagnosis (architect review 6094872675, option iii): the same paragraph alone in a minimal window, in the same hosted job,
    /// with the window, element and app state recorded. It records the audit's findings without gating on them; the gate stays above.
    func testDiagnosticTheFlaggedParagraphInAMinimalWindow() throws {
        for variant in ["plain", "primary", "fixed", "container", "theme", "all", "intro"] {
            for appearance in ["Light", "Dark"] { try probe(variant: variant, appearance: appearance) }
        }
    }

    private func probe(variant: String, appearance: String) throws {
        do {
            let app = XCUIApplication()
            app.launchEnvironment["ATLAS_UI_TEST_PROBE"] = "1"
            app.launchEnvironment["ATLAS_UI_TEST_PROBE_VARIANT"] = variant
            app.launchEnvironment["ATLAS_UI_TEST_APPEARANCE"] = appearance
            let stateFile = NSTemporaryDirectory() + "atlas-probe-state-\(appearance).txt"
            try? FileManager.default.removeItem(atPath: stateFile)
            app.launchEnvironment["ATLAS_UI_TEST_STATE_FILE"] = stateFile
            app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"  // the same controlled window state as the gated audit
            app.launch()
            app.activate()
            let paragraph = app.staticTexts["Atlas answers from your own documents and mail, on this Mac. Nothing leaves your computer."]
            XCTAssertTrue(paragraph.waitForExistence(timeout: 30), "the probe window shows the paragraph")
            print("PROBE KEY [\(appearance)]: \(Self.waitForKey(stateFile))")  // audited only once the app reports this window key and visible
            states(app, paragraph, "PROBE [\(appearance)]", stateFile)
            var flagged: [String] = []
            try app.performAccessibilityAudit { issue in
                let line = "PROBE AUDIT ISSUE [\(appearance)]: \(issue.auditType) | \(issue.compactDescription) | \(issue.element?.debugDescription ?? "no element")"
                print(line)
                flagged.append(line)
                if issue.auditType == .contrast, let e = issue.element { print("PROBE CONTRAST PIXELS [\(appearance)]: \(Self.measuredContrast(e.screenshot().image))") }
                return true  // diagnostic: recorded, never gating
            }
            let paragraphFlagged = flagged.contains { $0.contains("Contrast") }
            print("PROBE RESULT [\(variant) \(appearance)]: paragraph \(paragraphFlagged ? "flagged" : "not flagged"); \(flagged.count) finding(s)")
            states(app, paragraph, "PROBE AFTER AUDIT [\(appearance)]", stateFile)
            app.terminate()
        }
    }

    /// Waits (up to 10 s) until the app's latest recorded state has its window key and unoccluded; returns whether it got there.
    static func waitForKey(_ stateFile: String) -> Bool {
        let deadline = Date().addingTimeInterval(10)
        repeat {
            let line = lastState(stateFile)
            if line.contains("key=true") && line.contains("visibleOcclusion=true") { return true }
            Thread.sleep(forTimeInterval: 0.2)
        } while Date() < deadline
        return false
    }

    /// MAC-08 diagnosis (architect review 6095905696, option i): the real first-run screen in Dark with the system window background as the only
    /// change, in the same controlled key, visible state. Records the audit's findings without gating; the gate stays the two audits above.
    func testDiagnosticTheRealDarkFirstRunScreenOnTheSystemBackground() throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        let stateFile = NSTemporaryDirectory() + "atlas-sysbg-state.txt"
        try? FileManager.default.removeItem(atPath: stateFile)
        app.launchEnvironment["ATLAS_UI_TEST_APPEARANCE"] = "Dark"
        app.launchEnvironment["ATLAS_UI_TEST_STATE_FILE"] = stateFile
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"
        app.launchEnvironment["ATLAS_UI_TEST_SYSTEM_BACKGROUND"] = "1"
        app.launch()
        app.activate()
        guard app.staticTexts["Welcome to Atlas"].waitForExistence(timeout: 60) else {
            print("SYSBG: the first-run screen did not appear (an earlier run's owner may exist); nothing to compare")
            return
        }
        let paragraph = app.staticTexts["Atlas answers from your own documents and mail, on this Mac. Nothing leaves your computer."]
        print("SYSBG KEY: \(Self.waitForKey(stateFile)) | \(Self.lastState(stateFile))")
        var flagged: [String] = []
        try app.performAccessibilityAudit { issue in
            let line = "SYSBG AUDIT ISSUE [Dark]: \(issue.auditType) | \(issue.compactDescription) | \(issue.element?.debugDescription ?? "no element")"
            print(line)
            flagged.append(line)
            if issue.auditType == .contrast, let e = issue.element { print("SYSBG CONTRAST PIXELS [Dark]: \(Self.measuredContrast(e.screenshot().image))") }
            return true  // diagnostic: recorded, never gating
        }
        let paragraphFlagged = flagged.contains { $0.contains("Contrast") && $0.contains("Atlas answers from") }
        print("SYSBG RESULT [Dark]: paragraph \(paragraphFlagged ? "flagged" : "not flagged"); \(flagged.count) finding(s); paragraph exists=\(paragraph.exists)")
        app.terminate()
    }

    /// The app's latest recorded state line (appearance, active, key, main, occlusion), or why there is none.
    static func lastState(_ stateFile: String) -> String {
        guard let text = try? String(contentsOfFile: stateFile, encoding: .utf8) else { return "no state recorded" }
        return text.split(separator: "\n").last.map(String.init) ?? "empty"
    }

    /// What XCUITest and the app itself report about activation and enablement, for the window, the root group and one element.
    private func states(_ app: XCUIApplication, _ element: XCUIElement, _ tag: String, _ stateFile: String) {
        let window = app.windows.firstMatch
        let root = window.groups.firstMatch
        print("\(tag) XCUI: appState=\(app.state.rawValue) window.enabled=\(window.isEnabled) window.hittable=\(window.isHittable) root.enabled=\(root.exists ? "\(root.isEnabled)" : "none") element.enabled=\(element.exists ? "\(element.isEnabled)" : "none") element.hittable=\(element.exists ? "\(element.isHittable)" : "none")")
        print("\(tag) APP: \((try? String(contentsOfFile: stateFile, encoding: .utf8)) ?? "no state recorded")")
    }

    /// The same audit in Dark appearance, so a contrast finding can be attributed to one appearance or both (architect review: check both).
    func testTheFirstScreenPassesTheAccessibilityAuditInDarkAppearance() throws { try audit(appearance: "Dark") }

    func testWorkspaceKeyboardCommandsReachAskAndFocusTheUnsentDraft() throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"
        app.launch()
        app.activate()
        defer { app.terminate() }
        XCTAssertTrue(app.windows.firstMatch.waitForExistence(timeout: 30))

        let navigation = app.descendants(matching: .any)["atlas-workspace-navigation"].firstMatch
        let firstRun = app.buttons["Continue without enabling anything"]
        if firstRun.waitForExistence(timeout: 45) { firstRun.click() }
        XCTAssertTrue(navigation.waitForExistence(timeout: 45), "The ready workspace is needed to exercise actual commands")

        app.typeKey("2", modifierFlags: .command)
        let field = app.textViews["atlas-mac-question-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        app.typeKey("1", modifierFlags: .command)
        XCTAssertTrue(app.staticTexts["Home"].firstMatch.waitForExistence(timeout: 15))
        app.typeKey("l", modifierFlags: [.command, .shift])
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        let draft = "synthetic keyboard draft"
        app.typeText(draft)
        XCTAssertTrue((field.value as? String)?.contains(draft) == true, "The command must focus the editor without sending the draft")
        let secondLine = "second draft line"
        app.typeKey(XCUIKeyboardKey.return.rawValue, modifierFlags: .shift)
        app.typeText(secondLine)
        XCTAssertTrue((field.value as? String)?.contains(draft + "\n" + secondLine) == true, "Shift-Return inserts a new line; it never sends")
        app.typeKey(XCUIKeyboardKey.return.rawValue, modifierFlags: .option)
        XCTAssertTrue((field.value as? String)?.contains(draft) == true, "A modified Return keeps the unsent draft")
        XCTAssertFalse(app.buttons["Stop"].exists)
    }

    func testSwitchingAwayHidesMacWorkspaceFromAccessibilityAndRestoresTheUnsentDraft() throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"
        app.launch()
        app.activate()
        defer { app.terminate() }
        XCTAssertTrue(app.windows.firstMatch.waitForExistence(timeout: 30))
        let firstRun = app.buttons["Continue without enabling anything"]
        if firstRun.waitForExistence(timeout: 45) { firstRun.click() }
        app.typeKey("l", modifierFlags: [.command, .shift])
        let field = app.textViews["atlas-mac-question-field"]
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        let draft = "unsent synthetic privacy fixture"
        app.typeText(draft)
        XCTAssertTrue((field.value as? String)?.contains(draft) == true)

        let finder = XCUIApplication(bundleIdentifier: "com.apple.finder")
        finder.activate()
        let covered = NSPredicate { _, _ in !field.exists }
        expectation(for: covered, evaluatedWith: nil)
        waitForExpectations(timeout: 10)

        app.activate()
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        XCTAssertTrue((field.value as? String)?.contains(draft) == true)
        XCTAssertFalse(app.buttons["Stop"].exists)
    }

    func testExploreOpensOneWorkspaceWithoutAddingTopicsToTheSidebar() throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"
        app.launch()
        app.activate()
        defer { app.terminate() }
        XCTAssertTrue(app.windows.firstMatch.waitForExistence(timeout: 30))
        let firstRun = app.buttons["Continue without enabling anything"]
        if firstRun.waitForExistence(timeout: 40) { firstRun.click() }
        let nav = app.descendants(matching: .any)["atlas-workspace-navigation"].firstMatch
        XCTAssertTrue(nav.waitForExistence(timeout: 40))
        app.typeKey("3", modifierFlags: .command)
        XCTAssertTrue(app.buttons["Test cricket"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["Sports and events"].exists && app.buttons["AI news"].exists)
        XCTAssertFalse(nav.staticTexts["Test cricket"].exists)
        app.buttons["Test cricket"].click()
        XCTAssertTrue(app.buttons["Done"].waitForExistence(timeout: 15))
        app.buttons["Done"].click()
        let currentAffairs = app.buttons["Current affairs"]
        expectation(for: NSPredicate { _, _ in !app.buttons["Done"].exists && currentAffairs.exists && currentAffairs.isHittable }, evaluatedWith: nil)
        waitForExpectations(timeout: 15)
        XCTAssertFalse(nav.staticTexts["Current affairs"].exists)
        currentAffairs.click()
        XCTAssertTrue(app.buttons["Done"].waitForExistence(timeout: 15))
        let subtitle = app.staticTexts["atlas-news-desk-subtitle"]
        expectation(for: NSPredicate { _, _ in
            guard subtitle.exists else { return false }
            return [subtitle.label, subtitle.value as? String ?? ""].contains { $0.contains("Compare sources you choose") }
        }, evaluatedWith: nil)
        waitForExpectations(timeout: 15)

    }

    func testReopeningAtlasWaitsForLocalAreasBeforeRestoringCalendar() throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"
        app.launch()
        app.activate()
        defer { app.terminate() }
        XCTAssertTrue(app.windows.firstMatch.waitForExistence(timeout: 30))
        let firstRun = app.buttons["Continue without enabling anything"]
        if firstRun.waitForExistence(timeout: 45) { firstRun.click() }
        let nav = app.descendants(matching: .any)["atlas-workspace-navigation"].firstMatch
        XCTAssertTrue(nav.waitForExistence(timeout: 45))
        let go = app.menuBars.menuBarItems["Go"]
        XCTAssertTrue(go.waitForExistence(timeout: 30))
        go.click()
        let calendar = go.menuItems["Calendar"]
        XCTAssertTrue(calendar.waitForExistence(timeout: 30))
        calendar.click()
        let recordAction = app.buttons["atlas-add-record"]
        XCTAssertTrue(recordAction.waitForExistence(timeout: 15))
        app.terminate()
        app.launch()
        app.activate()
        XCTAssertTrue(app.buttons["atlas-add-record"].waitForExistence(timeout: 45), "The available saved area returns after discovery.")
        XCTAssertTrue(app.staticTexts["Calendar"].firstMatch.exists)
    }

    func testGroceryActionsHaveSeparateRecordSpecificAccessibilityTargets() throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"
        // A fresh user has this shortcut pinned; make the fixture independent of saved pin state.
        app.launchArguments += ["-atlas-home-space-pins", "interests,household"]
        app.launch()
        app.activate()
        defer { app.terminate() }
        XCTAssertTrue(app.windows.firstMatch.waitForExistence(timeout: 30))

        let firstRun = app.buttons["Continue without enabling anything"]
        if firstRun.exists { firstRun.click() }
        app.typeKey("1", modifierFlags: .command)
        let browse = app.descendants(matching: .any)["Browse or pin Spaces"].firstMatch
        if !browse.waitForExistence(timeout: 12), firstRun.waitForExistence(timeout: 30) { firstRun.click() }
        XCTAssertTrue(browse.waitForExistence(timeout: 30))
        // Home can launch before signed local-area discovery completes. The real Go menu
        // exposes Groceries only after that discovery, without navigating to it.
        let go = app.menuBars.menuBarItems["Go"]
        guard go.waitForExistence(timeout: 30) else {
            XCTFail("The Go menu did not become available.")
            return
        }
        go.click()
        let localGroceriesReady = go.menuItems["Groceries"].waitForExistence(timeout: 60)
        app.typeKey(XCUIKeyboardKey.escape.rawValue, modifierFlags: [])
        guard localGroceriesReady else {
            XCTFail("Signed local-area discovery did not expose Groceries in Go.")
            return
        }
        app.activate()
        guard browse.waitForExistence(timeout: 15) else {
            XCTFail("Home was not available after dismissing Go.")
            return
        }
        let home = app.buttons["atlas-pinned-space-household"]
        let householdReady = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            home.exists && home.isEnabled && home.isHittable
        }, object: nil)
        guard XCTWaiter.wait(for: [householdReady], timeout: 15) == .completed else {
            XCTFail("The pinned Home and energy shortcut must be reachable (exists: \(home.exists), enabled: \(home.exists && home.isEnabled), hittable: \(home.exists && home.isHittable)).")
            return
        }
        home.click()
        let panel = app.staticTexts["atlas-household-panel-summary"]
        guard panel.waitForExistence(timeout: 15) else {
            let heating = app.buttons["Edit my private heating plan…"].exists
            XCTFail("The Home and energy sheet header was not found (heating action: \(heating), Home browse: \(browse.exists), first run: \(firstRun.exists)).")
            return
        }
        let groceries = app.buttons["atlas-household-groceries"]
        // Local groceries do not depend on the separate live device status request.
        let ready = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            groceries.exists && groceries.isEnabled && groceries.isHittable
        }, object: nil)
        guard XCTWaiter.wait(for: [ready], timeout: 30) == .completed else {
            XCTFail("The local grocery shortcut must be reachable (exists: \(groceries.exists), enabled: \(groceries.exists && groceries.isEnabled), hittable: \(groceries.exists && groceries.isHittable)).")
            return
        }
        groceries.click()

        let addRecord = app.buttons["atlas-add-record"]
        XCTAssertTrue(addRecord.waitForExistence(timeout: 15))
        app.typeKey("n", modifierFlags: .command)
        let field = app.textFields["atlas-record-title"]
        XCTAssertTrue(field.waitForExistence(timeout: 15))
        let record = "Atlas test apples " + String(UUID().uuidString.prefix(8))
        field.click()
        field.typeText(record)
        let confirm = app.buttons["atlas-confirm-add-record"]
        XCTAssertTrue(confirm.isEnabled)
        confirm.click()

        let bought = app.buttons["Mark bought: \(record)"]
        XCTAssertTrue(bought.waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["Edit \(record)"].isEnabled)
        let remove = app.buttons["Remove \(record)"]
        XCTAssertTrue(remove.isEnabled)
        bought.click()
        XCTAssertTrue(app.buttons["Need again: \(record)"].waitForExistence(timeout: 15))
        remove.click()
        XCTAssertTrue(app.buttons["Undo"].waitForExistence(timeout: 15))
    }

    func testRealApprovalControlsStayReachableAndEscapeNeverMakesADecision() throws {
        let app = XCUIApplication()
        app.launchEnvironment["ATLAS_UI_TEST_PROBE"] = "1"
        app.launchEnvironment["ATLAS_UI_TEST_PROBE_VARIANT"] = "approval"
        app.launch()
        app.activate()
        defer { app.terminate() }
        let open = app.buttons["Review synthetic approval"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        open.click()
        let approve = app.buttons["Approve"]
        XCTAssertTrue(approve.waitForExistence(timeout: 10))
        XCTAssertTrue(approve.isHittable && app.buttons["Decline"].isHittable)
        XCTAssertTrue(app.buttons["Close preview"].isHittable)
        app.typeKey(XCUIKeyboardKey.escape.rawValue, modifierFlags: [])
        let unchanged = app.staticTexts["No decision taken"]
        let closedWithoutDecision = NSPredicate { _, _ in !approve.exists && unchanged.isHittable }
        expectation(for: closedWithoutDecision, evaluatedWith: nil)
        waitForExpectations(timeout: 10)
        let expired = app.buttons["Review expired synthetic approval"]
        XCTAssertTrue(expired.isHittable)
        expired.click()
        let exactProvider = app.descendants(matching: .any).matching(NSPredicate(
            format: "identifier BEGINSWITH %@ AND label CONTAINS[c] %@", "atlas-approval-detail-", "Synthetic Example Rail"
        )).firstMatch
        XCTAssertTrue(exactProvider.waitForExistence(timeout: 10), "The exact provider remains accessible after expiry.")
        XCTAssertTrue(app.buttons["Close"].isHittable)
        XCTAssertFalse(approve.exists)
    }

    private func audit(appearance: String) throws {
        let app = XCUIApplication()
        if let python = ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] { app.launchEnvironment["ATLAS_CI_PYTHON"] = python }
        app.launchEnvironment["ATLAS_UI_TEST_APPEARANCE"] = appearance  // a test-scoped seam: the app sets NSApp.appearance from it (the launch argument was ignored)
        let stateFile = NSTemporaryDirectory() + "atlas-audit-state-\(appearance).txt"
        try? FileManager.default.removeItem(atPath: stateFile)
        app.launchEnvironment["ATLAS_UI_TEST_STATE_FILE"] = stateFile
        app.launchEnvironment["ATLAS_UI_TEST_KEY_WINDOW"] = "1"  // audited as a key, front window (the hosted runner left it main but not key)
        print("AUDIT APPEARANCE requested: \(appearance)")
        app.launch()
        app.activate()  // audited as the active, key window, so an inactive-window rendering is not what is measured
        let window = app.windows.firstMatch
        XCTAssertTrue(window.waitForExistence(timeout: 30), "the app shows a window")
        let welcome = app.staticTexts["Welcome to Atlas"]
        let navigation = app.descendants(matching: .any)["atlas-workspace-navigation"].firstMatch
        let home = app.buttons["atlas-home-ask"]
        expectation(for: NSPredicate { _, _ in welcome.exists || navigation.exists }, evaluatedWith: nil)
        waitForExpectations(timeout: 60)
        let isFirstRun = welcome.exists
        if !isFirstRun && navigation.exists { app.typeKey("1", modifierFlags: .command) }
        let isHome = !isFirstRun && home.waitForExistence(timeout: 30)
        XCTAssertTrue(isFirstRun || isHome, "the app reaches a stable, expected first-run or Home screen")
        if isHome {
            let subtitle = app.staticTexts["atlas-home-source-summary"]
            XCTAssertTrue(subtitle.waitForExistence(timeout: 10), "Home exposes its source summary to the accessibility tree.")
            XCTAssertTrue([subtitle.label, subtitle.value as? String ?? ""].contains { !$0.isEmpty }, "Home announces the source summary.")
        }
        if isFirstRun {  // the app reports its effective appearance on the first-run screen: the audit runs only in the one requested
            let effective = app.descendants(matching: .any)["get-started-\(appearance.lowercased())"]
            XCTAssertTrue(effective.waitForExistence(timeout: 10), "the app renders in the requested \(appearance) appearance")
            print("AUDIT APPEARANCE effective: \(effective.exists ? appearance : "not \(appearance)")")
        }
        let labels = app.staticTexts.allElementsBoundByIndex.map { $0.label }
        print("SCREEN TEXTS: \(labels)")
        add(XCTAttachment(string: "Screen texts: \(labels)"))
        print("TREE: \(app.debugDescription)")  // the accessibility tree in the CI log, to name any element a finding is about
        keep(app, "first-screen-\(appearance)")
        let paragraph = app.staticTexts["Atlas answers from your own documents and mail, on this Mac. Nothing leaves your computer."]
        states(app, paragraph, "AUDIT STATE [\(appearance)]", stateFile)
        let recorded = (try? String(contentsOfFile: stateFile, encoding: .utf8)) ?? ""
        print("AUDIT WINDOW KEY [\(appearance)]: \(recorded.split(separator: "\n").last.map { $0.contains("key=true") } ?? false)")  // recorded, not asserted: the gate stays the audit
        print("AUDIT KEY [\(appearance)]: \(Self.waitForKey(stateFile))")
        print("AUDIT STARTS [\(appearance)]: \(Self.lastState(stateFile))")  // the app's own state immediately before the audit
        try app.performAccessibilityAudit { issue in
            print("AT FINDING [\(appearance)] APP: \(Self.lastState(stateFile)) | XCUI window.enabled=\(app.windows.firstMatch.isEnabled)")
            let element = issue.element.map { "\($0.elementType.rawValue) '\($0.label)' \($0.identifier)" } ?? "no element"
            let line = "AUDIT ISSUE [\(appearance)]: \(issue.auditType) | \(issue.compactDescription) | \(issue.detailedDescription) | \(element) | \(issue.element?.debugDescription ?? "")"
            print(line)  // shows in the CI log, so a finding names the element it is about
            self.add(XCTAttachment(string: line))
            // A capture taken at the moment of the finding (not before the audit), so the reviewer sees what the audit measured.
            let atFinding = XCTAttachment(screenshot: app.windows.firstMatch.screenshot())
            atFinding.name = "at-audit-\(appearance)-\(issue.auditType.rawValue)"
            atFinding.lifetime = .keepAlways
            self.add(atFinding)
            if issue.auditType == .contrast, let e = issue.element { print("CONTRAST PIXELS [\(appearance)]: \(Self.measuredContrast(e.screenshot().image))") }
            // Set aside only the window's own structural root: an unlabelled group that fills the whole window and holds the content. SwiftUI gives an app no way to label it; every other element still must pass.
            let window = app.windows.firstMatch.frame
            if let e = issue.element { print("EXEMPTION CHECK: type=\(issue.auditType == .sufficientElementDescription) group=\(e.elementType == .group) emptyLabel=\(e.label.isEmpty) width=\(e.frame.width) window=\(window.width)") }

            // The system's own window controls (the red, yellow and green buttons) contain tiny groups that macOS itself reports as parent/child mismatches. They are not Atlas's: set aside only a group no larger than
            // 20 points that sits inside the title bar (the top 40 points of the window).
            if issue.auditType == .parentChild, let e = issue.element, e.elementType == .group, e.frame.width <= 20, e.frame.height <= 20, e.frame.minY - window.minY <= 40 { return true }
            // The Touch Bar is the system's, not the app's (it appears in the tree of any app on this machine).
            if let e = issue.element, e.elementType == .touchBar { return true }
            if issue.auditType == .sufficientElementDescription, let e = issue.element, e.elementType == .group, e.label.isEmpty, abs(e.frame.width - window.width) < 1 { return true }
            return false
        }
    }

}
