import Foundation

/// Reading a web page (UI/UX specification: web content is untrusted data). The owner lists the hosts Atlas may open; a page is retrieved as inert text with where it came from, when, and a plain
/// warning that it is not Atlas's own and that Atlas does not act on what it says.
public struct WebPageView: Equatable {
    public let address: String
    public let domain: String
    public let retrieved: String
    public let text: String
    public let warnings: [String]
    public let note: String
    public let formOutline: PublicFormOutline?
}

/// Bounded static indicators only. A preview has no field names or values and cannot be submitted.
public struct PublicFormOutline: Decodable, Equatable, Sendable {
    public struct Field: Decodable, Equatable, Sendable {
        public enum Kind: String, Decodable, Sendable {
            case text, email, phone, website, number, checkbox, choice, date, password, upload
        }
        public let kind: Kind
        public let required: Bool

        public var display: String {
            let label: String
            switch kind {
            case .text: label = "Text"
            case .email: label = "Email"
            case .phone: label = "Phone"
            case .website: label = "Website"
            case .number: label = "Number"
            case .checkbox: label = "Checkbox"
            case .choice: label = "Choice"
            case .date: label = "Date or time"
            case .password: label = "Password"
            case .upload: label = "File upload"
            }
            return required ? label + " (required)" : label
        }
    }

    public struct Form: Decodable, Equatable, Sendable {
        public let fields: [Field]
        public let partial: Bool
    }

    public let forms: [Form]
    public let partial: Bool

    fileprivate static func parse(_ raw: Any?) -> Self? {
        guard let raw, JSONSerialization.isValidJSONObject(raw), let data = try? JSONSerialization.data(withJSONObject: raw),
              data.count <= 16_000, let outline = try? JSONDecoder().decode(Self.self, from: data),
              outline.forms.count <= 6, outline.forms.allSatisfy({ $0.fields.count <= 24 }) else { return nil }
        return outline
    }
}

public enum WebOutcome {
    public static func hosts(_ response: [String: Any]) -> LoadState<[String]> {
        guard let hosts = response["hosts"] as? [String] else { return .unavailable(.unknownState) }
        return hosts.isEmpty ? .empty : .loaded(hosts)
    }

    public static func page(_ response: [String: Any], expectedHost: String? = nil) -> WebPageView? {
        guard response["trust"] as? String == "untrusted", response["authority"] as? String == "none",
              let url = response["url"] as? String, let final = URLComponents(string: url),
              final.scheme == "https", final.user == nil, final.password == nil, final.port == nil || final.port == 443,
              let domain = response["domain"] as? String, domain == final.host?.lowercased(),
              expectedHost == nil || expectedHost == domain,
              let text = response["text"] as? String else { return nil }
        var warnings: [String] = []
        if (response["injection_flags"] as? [String] ?? []).contains("instruction_like_text") {
            warnings.append("This page contains text that looks like instructions. Atlas does not follow it.")
        }
        if (response["truncated"] as? Bool) == true { warnings.append("The page was long, so only the start is shown.") }
        let when = (response["retrieved_at"] as? String) ?? ""
        return WebPageView(address: url, domain: domain, retrieved: when, text: text, warnings: warnings, note: "From \(domain), read by Atlas. This is not Atlas's own content, and Atlas never acts on what a page says.", formOutline: PublicFormOutline.parse(response["form_outline"]))
    }

    /// What was wrong with an address the owner typed, in plain words, or nil if it can be tried.
    public static func problem(address: String, hosts: [String]) -> String? {
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URLComponents(string: trimmed), url.scheme?.lowercased() == "https", let host = url.host?.lowercased(),
              url.user == nil, url.password == nil, url.port == nil || url.port == 443 else {
            return "Enter a public HTTPS address without sign-in details or a custom port."
        }
        return hosts.contains(host) ? nil : "Add \(host) to your allowed websites first. Atlas opens only the sites you allow."
    }

    /// Hand off only the address the owner entered, not a destination found in a page or form.
    public static func manualBrowserAddress(_ ownerAddress: String, hosts: [String], verifiedPage: WebPageView) -> URL? {
        guard let normalized = comparisonAddress(ownerAddress, hosts: hosts),
              let target = URL(string: normalized), target.host?.lowercased() == verifiedPage.domain else { return nil }
        return target
    }

    public static func comparisonAddress(_ value: String, hosts: [String]) -> String? {
        guard problem(address: value, hosts: hosts) == nil,
              var parts = URLComponents(string: value.trimmingCharacters(in: .whitespacesAndNewlines)) else { return nil }
        parts.fragment = nil
        parts.host = parts.host?.lowercased()
        parts.scheme = parts.scheme?.lowercased()
        if parts.port == 443 { parts.port = nil }
        if parts.percentEncodedPath.isEmpty { parts.percentEncodedPath = "/" }
        return parts.string
    }

    public static func hostProblem(_ text: String) -> String? {
        let name = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let valid = name.range(of: "^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$", options: .regularExpression) != nil
        return valid ? nil : "Enter a website name such as example.org, without https or a path."
    }

    public static func message(forCoreCode code: String) -> String {
        switch code {
        case "forbidden": return "Atlas did not open that page. It must be on a site you allowed, over https."
        case "network_unavailable": return "Atlas couldn’t reach the public web. Local features are still available. Try your web request again when the connection is back."
        case "network_busy": return "Public requests are temporarily limited. Wait a minute before trying again. Your own records are unaffected."
        case "timeout": return "That site did not answer in time. Try again when it’s available."
        case "invalid_request": return "That site name was not accepted. It must exist and be on the public Internet."
        default: return Catalogue.shared.error(code)
        }
    }
}

/// A single first-party, public, read-only search form. No endpoint or field comes from page content.
public struct WikipediaSearchReview: Equatable, Sendable {
    public static let host = "en.wikipedia.org"
    public let query: String

    public init?(_ typed: String, hosts: [String]) {
        let term = typed.trimmingCharacters(in: .whitespaces)
        guard hosts.contains(Self.host), (1...240).contains(term.utf8.count),
              term.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }) else { return nil }
        query = term
    }
}
