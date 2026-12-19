import Foundation

/// Decide only whether to offer a handoff to the local Cricket panel. Never handles a question by itself.
public enum CricketQueryOffer {
    public static func draft(_ text: String) -> String? {
        let cleaned = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...200).contains(cleaned.unicodeScalars.count),
              !cleaned.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { return nil }
        let query = " " + cleaned.lowercased().replacingOccurrences(of: "’", with: "'") + " "
        let category = query.contains(" men's test") || query.contains(" women's test")
        let detail = [" win ", " lose ", " draw ", " beat ", " score ", " wickets ", " batting ", " against ", " last "].contains { query.contains($0) }
        let official = query.contains("when did ") && query.contains(" last beat ") && query.contains(" in a test")
        return (category && detail) || official ? cleaned : nil
    }
}
