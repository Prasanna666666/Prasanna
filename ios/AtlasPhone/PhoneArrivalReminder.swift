import AtlasKit
import CoreLocation
import SwiftUI
import UserNotifications

/// iOS owns the one-shot notification. Atlas does not keep a copy of the location or send it to the Mac.
@MainActor
final class PhoneArrivalReminder: NSObject, ObservableObject, CLLocationManagerDelegate, UNUserNotificationCenterDelegate {
    private nonisolated static let identifier = "atlas.owner.arrival-reminder"
    private let manager = CLLocationManager()
    private let center = UNUserNotificationCenter.current()
    private var revision = UUID()
    private var refreshID = UUID()
    private var pairingKnown = false
    private var enabledForPairedPhone = false
    @Published private(set) var hasLocationPermission = false
    @Published private(set) var hasNotificationPermission = false
    @Published private(set) var available = false
    @Published private(set) var scheduledRegion: CLCircularRegion?
    var scheduled: Bool { scheduledRegion != nil }
    @Published private(set) var saving = false
    @Published private(set) var message: String?

    override init() {
        super.init()
        manager.delegate = self
        center.delegate = self
    }

    private var permitsLocation: Bool {
        manager.authorizationStatus == .authorizedWhenInUse || manager.authorizationStatus == .authorizedAlways
    }

    func setPaired(_ paired: Bool) async {
        pairingKnown = true
        enabledForPairedPhone = paired
        if !paired { remove() }
        await refresh()
    }

    func requestLocation() {
        guard enabledForPairedPhone, manager.authorizationStatus == .notDetermined else {
            message = "You can change Location permission in iPhone Settings."
            return
        }
        manager.requestWhenInUseAuthorization()
    }

    func requestNotifications() async {
        guard enabledForPairedPhone else { return }
        _ = try? await center.requestAuthorization(options: [.alert])
        await refresh()
        if !hasNotificationPermission { message = "You can change notification permission in iPhone Settings." }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        Task { @MainActor [weak self] in
            guard let self, self.pairingKnown else { return }
            if !self.permitsLocation { self.remove() }
            await self.refresh()
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        guard notification.request.identifier == Self.identifier else { return [] }
        return await presentArrival()
    }

    private func presentArrival() -> UNNotificationPresentationOptions {
        guard pairingKnown, enabledForPairedPhone, permitsLocation else { return [] }
        refreshID = UUID() // Discard any read that still showed this one-shot request as pending.
        scheduledRegion = nil
        message = "Arrival reminder delivered."
        return [.banner, .list]
    }

    func refresh() async {
        guard pairingKnown else { return }
        let ticket = revision, read = UUID()
        refreshID = read
        let settings = await center.notificationSettings()
        let requests = await center.pendingNotificationRequests()
        guard revision == ticket, refreshID == read else { return }
        available = CLLocationManager.isMonitoringAvailable(for: CLCircularRegion.self)
        hasLocationPermission = permitsLocation
        hasNotificationPermission = settings.authorizationStatus == .authorized && settings.alertSetting == .enabled
        if !enabledForPairedPhone || !available || !hasLocationPermission || !hasNotificationPermission {
            remove()
        } else {
            let trigger = requests.first { $0.identifier == Self.identifier }?.trigger as? UNLocationNotificationTrigger
            scheduledRegion = trigger?.region as? CLCircularRegion
        }
    }

    func remove() {
        revision = UUID()
        center.removePendingNotificationRequests(withIdentifiers: [Self.identifier])
        center.removeDeliveredNotifications(withIdentifiers: [Self.identifier])
        scheduledRegion = nil
        message = nil
    }

    func arm(_ input: ArrivalRegion) async -> Bool {
        guard enabledForPairedPhone, !saving, !scheduled else { return false }
        let ticket = UUID()
        revision = ticket
        saving = true
        message = nil
        defer { saving = false }
        let settings = await center.notificationSettings()
        guard revision == ticket, enabledForPairedPhone, !Task.isCancelled,
              permitsLocation, CLLocationManager.isMonitoringAvailable(for: CLCircularRegion.self),
              settings.authorizationStatus == .authorized, settings.alertSetting == .enabled else { return false }
        let region = CLCircularRegion(center: CLLocationCoordinate2D(latitude: input.latitude, longitude: input.longitude),
                                      radius: input.radius, identifier: Self.identifier)
        region.notifyOnEntry = true
        region.notifyOnExit = false
        let note = UNMutableNotificationContent()
        note.title = "Atlas arrival reminder"
        note.body = "Open Atlas when you’re ready."
        let trigger = UNLocationNotificationTrigger(region: region, repeats: false)
        do {
            try await center.add(UNNotificationRequest(identifier: Self.identifier, content: note, trigger: trigger))
            guard revision == ticket, enabledForPairedPhone, !Task.isCancelled, permitsLocation else { remove(); return false }
            await refresh()
            return revision == ticket && scheduled
        } catch {
            if revision == ticket { message = "iPhone couldn’t enable the arrival reminder. Check permissions and try again." }
            return false
        }
    }
}

struct PhoneArrivalReminderSection: View {
    @EnvironmentObject private var reminder: PhoneArrivalReminder
    @Environment(\.scenePhase) private var scenePhase
    @State private var latitude = ""
    @State private var longitude = ""
    @State private var radius = "300"
    private var region: ArrivalRegion? { ArrivalRegion(latitude: latitude, longitude: longitude, radius: radius) }

    var body: some View {
        Section("Arrival reminder") {
            Text("Off until enabled. iPhone watches one area for your next arrival. This can use some battery, but Atlas does not track your route or send your location to your Mac.")
                .font(.footnote)
            if let region = reminder.scheduledRegion {
                Text("One arrival reminder is enabled.")
                LabeledContent("Centre", value: "\(region.center.latitude.formatted(.number.precision(.fractionLength(0...7)))), \(region.center.longitude.formatted(.number.precision(.fractionLength(0...7))))")
                LabeledContent("Radius", value: "\(Int(region.radius)) m")
                Button("Turn off arrival reminder", role: .destructive) { reminder.remove() }
            } else if reminder.saving {
                ProgressView("Enabling your reminder…")
                Button("Cancel") { reminder.remove() }
            } else if !reminder.available {
                Text("Location reminders aren’t available on this device.")
            } else {
                if !reminder.hasLocationPermission {
                    Button("Allow location while using Atlas") { reminder.requestLocation() }
                }
                if !reminder.hasNotificationPermission {
                    Button("Allow notification alerts") { Task { await reminder.requestNotifications() } }
                }
                TextField("Latitude (−90 to 90)", text: $latitude).keyboardType(.numbersAndPunctuation)
                TextField("Longitude (−180 to 180)", text: $longitude).keyboardType(.numbersAndPunctuation)
                TextField("Radius in metres (150 to 1500)", text: $radius).keyboardType(.numberPad)
                Button("Enable one arrival reminder") {
                    guard let region else { return }
                    clearDraft()
                    Task { await reminder.arm(region) }
                }.disabled(region == nil || !reminder.hasLocationPermission || !reminder.hasNotificationPermission)
            }
            if let message = reminder.message { Text(message).font(.footnote) }
        }
        .onDisappear { clearDraft() }
        .onChange(of: scenePhase) { _, phase in if phase == .background { clearDraft() } }
    }

    private func clearDraft() {
        latitude = ""
        longitude = ""
        radius = "300"
    }
}
