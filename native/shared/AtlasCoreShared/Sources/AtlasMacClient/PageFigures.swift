import Foundation

/// Reads the figures the Core wrote as text, only to size a bar or set a type size. The text the owner reads is always the Core's own.
public enum PageFigures {
    /// The first number in a Core text ("EUR 2,068.34" is 2068.34, "8.6 on 2026-12-28" is 8.6). Nil when there is none.
    public static func number(_ text: String) -> Double? {
        var digits = ""
        for character in text {
            if character.isNumber && character.isASCII {
                digits.append(character)
            } else if character == "." && !digits.isEmpty && !digits.contains(".") {
                digits.append(character)
            } else if character == "," && !digits.isEmpty {
                continue
            } else if !digits.isEmpty {
                break
            }
        }
        return Double(digits)
    }

    /// "2026-12" is "Dec"; "2026-12-26" is "26 Dec". Any other label is left as it is.
    public static func shortDate(_ label: String) -> String {
        let parts = label.split(separator: "-")
        guard parts.count == 2 || parts.count == 3, parts[0].count == 4, Int(parts[0]) != nil,
              let month = Int(parts[1]), (1...12).contains(month) else { return label }
        let name = months[month - 1]
        guard parts.count == 3 else { return name }
        guard let day = Int(parts[2]) else { return label }
        return "\(day) \(name)"
    }

    /// Any "2026-12" or "2026-12-28" inside a sentence written the short way.
    public static func plainDates(_ text: String) -> String {
        text.split(separator: " ", omittingEmptySubsequences: false).map { shortDate(String($0)) }.joined(separator: " ")
    }

    /// A file name as a title: without its extension.
    public static func fileTitle(_ name: String) -> String {
        guard let dot = name.lastIndex(of: "."), name.distance(from: dot, to: name.endIndex) <= 6, dot != name.startIndex else { return name }
        return String(name[..<dot])
    }

    /// The file type of a name, in capitals. Empty when it has none.
    public static func fileType(_ name: String) -> String {
        guard let dot = name.lastIndex(of: "."), name.distance(from: dot, to: name.endIndex) <= 6, dot != name.startIndex else { return "" }
        return String(name[name.index(after: dot)...]).uppercased()
    }

    /// "resting heart rate (bpm)" is the name "Resting heart rate" and the unit "bpm".
    public static func measure(_ label: String) -> (name: String, unit: String) {
        guard let open = label.lastIndex(of: "("), label.hasSuffix(")") else { return (sentence(label), "") }
        let unit = String(label[label.index(after: open)...].dropLast())
        return (sentence(label[..<open].trimmingCharacters(in: .whitespaces)), unit)
    }

    /// "8.6 on 2026-12-28" is the value "8.6" and the day "28 Dec".
    public static func reading(_ value: String) -> (value: String, day: String) {
        guard let range = value.range(of: " on ") else { return (value, "") }
        return (String(value[..<range.lowerBound]), shortDate(String(value[range.upperBound...])))
    }

    private static func sentence(_ text: String) -> String { text.prefix(1).uppercased() + text.dropFirst() }
    private static let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
}

/// What one question has done so far (GET /v1/tasks/{id}/work, API 1.1), from the Core's own checkpoint.
public struct TaskWork: Decodable, Sendable {
    public struct Step: Decodable, Sendable, Equatable {
        public let kind: String
        public let done: Bool
        public let sourceType: String?
        public let query: String?
        public let title: String?
        public let found: Int?

        public init(kind: String, done: Bool, sourceType: String? = nil, query: String? = nil, title: String? = nil, found: Int? = nil) {
            self.kind = kind; self.done = done; self.sourceType = sourceType; self.query = query; self.title = title; self.found = found
        }

        /// The step in plain words, for the opened trail.
        public var words: String {
            let source = (sourceType ?? "your records").replacingOccurrences(of: "_", with: " ")
            switch kind {
            case "search":
                let asked = query.map { " for “\($0)”" } ?? ""
                if done { return "Searched \(source)\(asked)" + (found.map { " · \($0) found" } ?? "") }
                return "Searching \(source)\(asked)"
            case "read": return (done ? "Read " : "Reading ") + (title ?? source)
            case "think": return (done ? "Worked out what " : "Working out what ") + source + " says"
            case "write": return done ? "Wrote the answer" : "Writing"
            case "check": return done ? "Checked it against what was read" : "Checking"
            default: return ""
            }
        }
    }
    public let steps: [Step]

    /// The one line shown while the task runs: exactly what is happening now.
    public var now: String {
        let doing = steps.filter { !$0.done }
        let searches = doing.filter { $0.kind == "search" }
        if searches.count > 1 {
            let names = searches.map { ($0.sourceType ?? "").replacingOccurrences(of: "_", with: " ") }.filter { !$0.isEmpty }
            let shown = names.count > 3 ? names.prefix(2).joined(separator: ", ") + " and \(names.count - 2) more" : names.joined(separator: ", ")
            return "Searching \(shown)" + (searches[0].query.map { " for “\($0)”" } ?? "")
        }
        return doing.first?.words ?? "Thinking"
    }

    /// The closed line above a finished answer.
    public var summary: String {
        let read = steps.filter { $0.kind == "read" }
        if read.isEmpty { return "How this was answered" }
        return "Read \(read.count) item\(read.count == 1 ? "" : "s")"
    }
}
