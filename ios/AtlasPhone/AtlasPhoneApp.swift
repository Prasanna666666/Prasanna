import AtlasKit
import Foundation
import SwiftUI
import UIKit

@main
@MainActor
struct AtlasPhoneApp: App {
    @StateObject private var model: PhoneModel
    @StateObject private var arrivalReminder = PhoneArrivalReminder()
    @Environment(\.scenePhase) private var scenePhase

    #if DEBUG
    private static let accessibilityFixture = ProcessInfo.processInfo.environment["ATLAS_INTERNAL_ACCESSIBILITY_FIXTURE"] == "1"
    #endif

    init() {
        #if DEBUG
        _model = StateObject(wrappedValue: Self.accessibilityFixture ? PhoneModel.accessibilityTestFixture() : PhoneModel())
        #else
        _model = StateObject(wrappedValue: PhoneModel())
        #endif
    }

    var body: some Scene {
        WindowGroup {
            #if DEBUG
            if Self.accessibilityFixture, let identifier = ProcessInfo.processInfo.environment["ATLAS_INTERNAL_REGION_FIXTURE"],
               let zone = TimeZone(identifier: identifier), ["Europe/Amsterdam", "Asia/Kolkata"].contains(identifier) {
                AddView(model: model, domain: .calendar, timeZone: zone, close: {})
            } else if Self.accessibilityFixture {
                AskView(model: model)
            } else {
                protectedPhone
            }
            #else
            protectedPhone
            #endif
        }
    }

    private var protectedPhone: some View {
        PhoneRoot(model: model)
                .environmentObject(arrivalReminder)
                .onChange(of: model.isPaired) { Task { await arrivalReminder.setPaired(model.isPaired) } }
                .task(id: scenePhase) {
                    if scenePhase == .active {
                        await model.refreshProtectedData()
                        await arrivalReminder.setPaired(model.isPaired)
                    }
                }
                .onReceive(NotificationCenter.default.publisher(for: UIApplication.protectedDataDidBecomeAvailableNotification)) { _ in
                    Task { await model.refreshProtectedData() }
                }
                .accessibilityHidden(scenePhase != .active)
                .allowsHitTesting(scenePhase == .active)
                .overlay {
                    if scenePhase != .active { Color(uiColor: .systemBackground).ignoresSafeArea().accessibilityHidden(true) }
                }
                .task(id: scenePhase) { await model.showAnswersWhileActive(scenePhase == .active) }
    }
}
