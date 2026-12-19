import Foundation

/// Local navigation only. Search input cannot run a provider action, open a website or bypass source access.
public enum PaletteChoice: Equatable, Identifiable {
    case go(Destination)
    case draftAsk(String)
    case draftLibrary(String)

    public var id: String {
        switch self {
        case .go(let destination): return "go-" + destination.restorationKey
        case .draftAsk: return "draft-ask"
        case .draftLibrary: return "draft-library"
        }
    }

    public var title: String {
        switch self {
        case .go(let destination): return "Open " + destination.title
        case .draftAsk: return "Draft in Ask Atlas"
        case .draftLibrary: return "Prepare a Library search"
        }
    }

    public var symbol: String {
        switch self {
        case .go(let destination): return destination.symbol
        case .draftAsk: return "bubble.left.and.text.bubble.right"
        case .draftLibrary: return "magnifyingglass"
        }
    }

    public var detail: String? {
        switch self {
        case .go: return nil
        case .draftAsk(let text), .draftLibrary(let text): return text
        }
    }
}

public enum CommandPalette {
    private static let synonyms: [Destination: String] = [
        .home: "dashboard overview",
        .explore: "interests sports cricket Olympics fixtures AI news newsfeed current affairs politics X posts",
        .ask: "chat voice conversation",
        .library: "documents mail files search citations",
        .activity: "undo receipts briefing notifications",
        .settings: "privacy access permissions storage backup devices",
    ]

    public static func choices(_ input: String, availability: Availability, canDraftAsk: Bool, canDraftLibrary: Bool) -> [PaletteChoice] {
        let cleaned = String(input.trimmingCharacters(in: .whitespacesAndNewlines).prefix(200))
        let words = cleaned.split(whereSeparator: \.isWhitespace)
        let destinations = Sidebar.destinations(availability)
        var choices: [PaletteChoice] = destinations.filter { item in
            let haystack = item.title + " " + (synonyms[item] ?? "")
            return words.allSatisfy { haystack.localizedCaseInsensitiveContains(String($0)) }
        }.map { .go($0) }
        if !cleaned.isEmpty, canDraftAsk { choices.append(.draftAsk(cleaned)) }
        if !cleaned.isEmpty, availability.library, canDraftLibrary { choices.append(.draftLibrary(cleaned)) }
        return choices
    }
}
