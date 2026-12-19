import Foundation

public struct XLivePreview: Decodable, Equatable, Sendable {
    public let account: String
    public let limit: Int
    public let ticket: String
    private let may_use_credits: Bool
    private let expires_in: Int

    public static func acceptsAccount(_ text: String) -> Bool {
        text.range(of: #"\A[1-9][0-9]{0,18}\z"#, options: .regularExpression) != nil
    }

    public static func acceptsBearer(_ text: String) -> Bool {
        text.range(of: #"\A[A-Za-z0-9._~+%=/\-]{20,1024}\z"#, options: .regularExpression) != nil
    }

    public static func parse(_ raw: [String: Any], account: String) -> Self? {
        guard let data = try? JSONSerialization.data(withJSONObject: raw),
              let value = try? JSONDecoder().decode(Self.self, from: data),
              value.may_use_credits, value.expires_in == 120, value.limit == 5,
              value.account == account, acceptsAccount(account),
              value.ticket.range(of: #"\A[a-f0-9]{48}\z"#, options: .regularExpression) != nil else { return nil }
        return value
    }
}

public struct XLiveResult: Decodable, Equatable, Sendable {
    public struct Post: Decodable, Equatable, Identifiable, Sendable {
        public let id: String
        public let published: String
        public let text: String
        public let shortened: Bool
    }

    public let posts: [Post]
    public let more: Bool
    private let account: String
    private let limit: Int
    private let trust: String
    private let authority: String

    public static func parse(_ raw: [String: Any], preview: XLivePreview) -> Self? {
        guard let data = try? JSONSerialization.data(withJSONObject: raw), data.count <= 16_000,
              let value = try? JSONDecoder().decode(Self.self, from: data),
              value.account == preview.account, value.limit == preview.limit, value.trust == "untrusted", value.authority == "none",
              value.posts.count <= preview.limit, Set(value.posts.map(\.id)).count == value.posts.count,
              value.posts.allSatisfy({ XLivePreview.acceptsAccount($0.id) && $0.text.unicodeScalars.count <= 360 }) else { return nil }
        return value
    }
}
