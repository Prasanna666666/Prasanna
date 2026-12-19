import Foundation

public struct StatementReconciliation: Decodable, Sendable {
    public struct Match: Decodable, Sendable {
        public let statementID: String
        public let ledgerID: String

        enum CodingKeys: String, CodingKey { case statementID = "statement_id", ledgerID = "ledger_id" }
    }

    public struct Ambiguous: Decodable, Sendable {
        public let statementIDs: [String]
        public let ledgerIDs: [String]

        enum CodingKeys: String, CodingKey { case statementIDs = "statement_ids", ledgerIDs = "ledger_ids" }
    }

    public let matched: [Match]
    public let onlyStatement: [String]
    public let onlyLedger: [String]
    public let ambiguous: [Ambiguous]

    enum CodingKeys: String, CodingKey { case matched, onlyStatement = "only_statement", onlyLedger = "only_ledger", ambiguous }
}
