import Foundation

/// One navigation model (UI/UX specification section 3): Home, Ask Atlas, Explore and Library. Life areas open contextually. A destination is shown only when its surface is available.
public enum Destination: Hashable, Sendable {
    case home, ask, explore, library, lifeArea(String), activity, settings

    public var title: String {
        switch self {
        case .home: return "Home"
        case .ask: return "Ask Atlas"
        case .explore: return "Explore"
        case .library: return "Library"
        case .lifeArea(let name): return name
        case .activity: return "Activity"
        case .settings: return "Settings"
        }
    }

    /// SF Symbols names; every sidebar row also carries its text label, so an icon never stands alone.
    public var symbol: String {
        switch self {
        case .home: return "house"
        case .ask: return "bubble.left.and.text.bubble.right"
        case .explore: return "sparkle.magnifyingglass"
        case .library: return "books.vertical"
        case .lifeArea: return "square.grid.2x2"
        case .activity: return "clock.arrow.circlepath"
        case .settings: return "gearshape"
        }
    }

    /// A stable string for restoring the selection after a relaunch.
    public var restorationKey: String {
        switch self {
        case .home: return "home"
        case .ask: return "ask"
        case .explore: return "explore"
        case .library: return "library"
        case .lifeArea(let name): return "life:" + name
        case .activity: return "activity"
        case .settings: return "settings"
        }
    }

    public init?(restorationKey key: String) {
        switch key {
        case "home": self = .home
        case "ask": self = .ask
        case "explore": self = .explore
        case "library": self = .library
        case "activity": self = .activity
        case "settings": self = .settings
        default:
            guard key.hasPrefix("life:"), key.count > 5 else { return nil }
            self = .lifeArea(String(key.dropFirst(5)))
        }
    }
}

public enum NavigationLayout: Equatable {
    case compact, medium, wide

    public static func forWidth(_ width: Double) -> NavigationLayout {
        if width < Tokens.Size.compactBreakpoint { return .compact }
        return width < Tokens.Size.mediumBreakpoint ? .medium : .wide
    }

    /// At wide sizes the evidence inspector may take a trailing column; at medium and compact sizes it folds away into a sheet before body text is compressed.
    public var inspectorIsTrailingColumn: Bool { self == .wide }
    public var sidebarIsCompact: Bool { self == .compact }
}

/// What the app can really show today. A domain appears only when its product surface is available (progressive disclosure); nothing is listed as if it worked when it does not.
public struct Availability: Equatable {
    public var library = false
    public var lifeAreas: [String] = []
    public init(library: Bool = false, lifeAreas: [String] = []) { self.library = library; self.lifeAreas = lifeAreas }
}

public enum Sidebar {
    /// The outer workspace. One contextual area may appear here while open.
    public static func workspace(_ availability: Availability, selection: Destination? = nil) -> [Destination] {
        var list: [Destination] = [.home, .ask, .explore]
        if availability.library { list.append(.library) }
        if case .lifeArea(let name)? = selection, availability.lifeAreas.contains(name) { list.append(.lifeArea(name)) }
        return list
    }

    /// The workspace and secondary utilities are reachable by keyboard without adding daily navigation entries.
    public static func primary(_ availability: Availability) -> [Destination] {
        workspace(availability) + [.activity, .settings]
    }

    /// The Go menu and search can still discover every available contextual area.
    public static func destinations(_ availability: Availability) -> [Destination] {
        primary(availability) + availability.lifeAreas.sorted().map { Destination.lifeArea($0) }
    }

    /// The destination to show after a restart: the remembered one if it is still available, otherwise Home.
    public static func restored(_ key: String?, in availability: Availability) -> Destination {
        guard let key, let remembered = Destination(restorationKey: key), destinations(availability).contains(remembered) else { return .home }
        return remembered
    }

    /// Command-1 ... Command-6 select the first six destinations in order, so the shortcuts stay predictable as areas come and go.
    public static func destination(forShortcut number: Int, in availability: Availability) -> Destination? {
        let list = primary(availability)
        return (1...list.count).contains(number) ? list[number - 1] : nil
    }

    public static func shortcut(for destination: Destination, in availability: Availability) -> Int? {
        guard let index = primary(availability).firstIndex(of: destination), index < 6 else { return nil }
        return index + 1
    }
}

/// Only fixed navigation IDs are saved; never a search, title from a user's record, or source permission.
public enum ContextSpace: String, CaseIterable {
    case interests, household, investments, fitness, travel, projects

    public var title: String {
        switch self {
        case .interests: return "Interests"
        case .household: return "Home and energy"
        case .investments: return "Money and investments"
        case .fitness: return "Health and fitness"
        case .travel: return "Travel"
        case .projects: return "Work and projects"
        }
    }

    public var symbol: String {
        switch self {
        case .interests: return "sparkle.magnifyingglass"
        case .household: return "house"
        case .investments: return "chart.line.uptrend.xyaxis"
        case .fitness: return "heart.text.square"
        case .travel: return OwnDomain.travel.symbol
        case .projects: return OwnDomain.projects.symbol
        }
    }

    public var detail: String {
        switch self {
        case .interests: return "Sports, Test cricket and AI news"
        case .household: return "Household records, groceries, heating and energy"
        case .investments: return "Review money and investment records"
        case .fitness: return "Review your health and fitness plans"
        case .travel: return "Review trips and packing lists"
        case .projects: return "Review projects and job follow-ups"
        }
    }

    public var destination: Destination? {
        switch self {
        case .interests: return .explore
        case .household: return nil  // built-in owner panel, not a permission grant
        case .investments: return .lifeArea(SourceNames.title("finance"))
        case .fitness: return .lifeArea(SourceNames.title("health"))
        case .travel: return .lifeArea(OwnDomain.travel.title)
        case .projects: return .lifeArea(OwnDomain.projects.title)
        }
    }

    /// These prompts are fixed app text, not restored drafts or claims about a user's records.
    public var askPrompt: String? {
        switch self {
        case .investments: return "What changed recently in my money and investment records, and what should I review?"
        case .fitness: return "What have I recorded about my training and nutrition lately?"
        case .travel: return "What is coming up in my travel plans, and which details are still missing?"
        case .projects: return "Which of my open work projects need a next step?"
        case .interests, .household: return nil  // supported by their own tools, not by an implicit Ask connector
        }
    }

    public var askSource: String? {
        switch self {
        case .investments: return "finance"
        case .fitness: return "health"
        case .travel: return OwnDomain.travel.rawValue
        case .projects: return OwnDomain.projects.rawValue
        case .interests, .household: return nil
        }
    }

    public static func forAnswer(scope: Set<String>, current: Set<String>, availability: Availability) -> Self? {
        guard scope.count == 1, let source = scope.first, current.contains(source) else { return nil }
        return allCases.first { $0.askSource == source && $0.destination != nil && $0.isAvailable(in: availability) }
    }

    public static func resume(_ stored: String, in availability: Availability) -> Self? {
        guard let space = Self(rawValue: stored), space.isAvailable(in: availability) else { return nil }
        return space
    }

    public func isAvailable(in availability: Availability) -> Bool {
        guard let destination else { return true }
        return Sidebar.destinations(availability).contains(destination)
    }
}

public enum SpacePins {
    public static func read(_ stored: String) -> [ContextSpace] {
        let ids = Set(stored.split(separator: ",").compactMap { ContextSpace(rawValue: String($0)) })
        return ContextSpace.allCases.filter { ids.contains($0) }
    }

    public static func available(_ stored: String, in availability: Availability) -> [ContextSpace] {
        read(stored).filter { $0.isAvailable(in: availability) }
    }

    public static func toggle(_ space: ContextSpace, in stored: String) -> String {
        let current = read(stored)
        return ContextSpace.allCases.filter { member in
            member == space ? !current.contains(member) : current.contains(member)
        }.map(\.rawValue).joined(separator: ",")
    }
}
