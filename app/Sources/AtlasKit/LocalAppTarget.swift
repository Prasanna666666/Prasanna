import Foundation

/// A fixed Mac app target. Neither a webpage nor a task result can provide a URL, executable, or launch arguments.
public enum LocalAppTarget: String, CaseIterable, Identifiable, Sendable {
    case finder, calendar, notes

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .finder: return "Finder"
        case .calendar: return "Calendar"
        case .notes: return "Notes"
        }
    }

    public var bundleIdentifier: String {
        switch self {
        case .finder: return "com.apple.finder"
        case .calendar: return "com.apple.iCal"
        case .notes: return "com.apple.Notes"
        }
    }

    public var expectedPath: String {
        switch self {
        case .finder: return "/System/Library/CoreServices/Finder.app"
        case .calendar: return "/System/Applications/Calendar.app"
        case .notes: return "/System/Applications/Notes.app"
        }
    }

    /// The caller resolves actual disk symlinks before calling this predicate.
    public func matchesSystemApp(location: URL, identifier: String?) -> Bool {
        location.isFileURL && location.host.map { $0.isEmpty || $0 == "localhost" } != false
            && location.standardizedFileURL.path == expectedPath && identifier == bundleIdentifier
            && location.query == nil && location.fragment == nil
    }
}
