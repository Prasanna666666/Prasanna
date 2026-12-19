import Foundation

/// Counts from a selected offline export, not a plan to import or a claim that every row is supported.
public struct LegacyInventory: Decodable, Equatable, Sendable {
    public enum Kind: String, Decodable, Equatable, Sendable {
        case finance, library, images, aperture

        public var title: String {
            switch self {
            case .finance: return "Finance"
            case .library: return "Library"
            case .images: return "Images"
            case .aperture: return "Aperture"
            }
        }
    }

    public let kind: Kind
    public let knownTables: [String: Int]
    public let mappedTables: [String]
    public let otherTableCount: Int
    public let databaseDigest: String?
    fileprivate let migrationPerformed: Bool

    enum CodingKeys: String, CodingKey {
        case kind = "legacy_kind"
        case knownTables = "known_tables"
        case mappedTables = "tables_with_partial_or_full_mapping"
        case otherTableCount = "other_table_count"
        case databaseDigest = "database_sha256"
        case migrationPerformed = "migration_performed"
    }

    fileprivate var valid: Bool {
        !migrationPerformed && otherTableCount >= 0 && !knownTables.isEmpty
            && knownTables.allSatisfy { name, count in
                count >= 0 && name.range(of: #"\A[a-z_]{1,64}\z"#, options: .regularExpression) != nil
            }
            && Set(mappedTables).count == mappedTables.count
            && mappedTables.allSatisfy { knownTables[$0] != nil }
    }
}

public struct LegacyFinancePreview: Decodable, Equatable, Sendable {
    public let mappedRows: Int
    public let unmappableRows: Int
    public let sourceOnlyRows: Int
    public let mappingReconciled: Bool
    private let migrationPerformed: Bool
    public let databaseDigest: String

    enum CodingKeys: String, CodingKey {
        case mappedRows = "mapped_rows"
        case unmappableRows = "unmappable_rows"
        case sourceOnlyRows = "source_only_rows"
        case mappingReconciled = "mapping_reconciled"
        case migrationPerformed = "migration_performed"
        case databaseDigest = "database_sha256"
    }

    public static func parse(status: Int32, data: Data, expecting digest: String?) -> Self? {
        guard status == 0, (1...2048).contains(data.count), let digest,
              digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil,
              let preview = try? JSONDecoder().decode(Self.self, from: data),
              preview.databaseDigest == digest, !preview.migrationPerformed,
              preview.mappedRows >= 0, preview.unmappableRows >= 0, preview.sourceOnlyRows >= 0,
              !preview.mappingReconciled || preview.unmappableRows == 0 else { return nil }
        return preview
    }

    public func confirmsImport(status: Int32, data: Data) -> Bool {
        guard mappingReconciled, mappedRows > 0, status == 0, (1...2048).contains(data.count),
              let line = String(data: data, encoding: .utf8), line.hasSuffix("\n"),
              !line.dropLast().contains("\n") else { return false }
        let expected = "import-finance: ok \(mappedRows) records"
        return line == expected + "\n" || line.hasPrefix(expected + "; ")
    }
}

public enum LegacyFinanceImportOutcome: Equatable, Sendable {
    case verified(Int), changedExport, wrongSecret, openDatabase, setupRequired, restoreInProgress, unavailable

    public static func parse(status: Int32, data: Data, preview: LegacyFinancePreview) -> Self {
        if preview.confirmsImport(status: status, data: data) { return .verified(preview.mappedRows) }
        guard status == 1, (1...2048).contains(data.count),
              let line = String(data: data, encoding: .utf8), line.hasSuffix("\n"),
              !line.dropLast().contains("\n"),
              let prefix = ["import-finance: refused ", "import-finance-vault: refused "].first(where: { line.hasPrefix($0) })
        else { return .unavailable }
        switch line.dropFirst(prefix.count).dropLast() {
        case "original_changed": return .changedExport
        case "wrong_key", "vault_authentication_failed": return .wrongSecret
        case "source_has_pending_journal": return .openDatabase
        case "not_owner", "finance_store_unavailable": return .setupRequired
        case "restore_in_progress", "busy": return .restoreInProgress
        default: return .unavailable
        }
    }

    public var message: String {
        switch self {
        case .verified(let count): return "Atlas verified \(count) reviewed records in Finance. The original wasn’t changed."
        case .changedExport: return "The selected export changed after review. Check it again before importing."
        case .wrongSecret: return "Atlas couldn’t unlock the export. Check the old key or the vault recovery phrase and review it again."
        case .openDatabase: return "The old database may still be open. Close the old app and make a fresh offline export."
        case .setupRequired: return "Atlas couldn’t open this installation’s encrypted Finance store. Check that setup is complete before trying again."
        case .restoreInProgress: return "Atlas couldn’t access the Finance store while another operation was using it. Try again after that finishes."
        case .unavailable: return "Atlas couldn’t confirm the import. Recheck the export before trying again."
        }
    }
}

public enum LegacyInventoryOutcome: Equatable, Sendable {
    case inspected(LegacyInventory)
    case wrongKey, pendingJournal, unrecognized, unavailable

    public static func parse(status: Int32, data: Data) -> Self {
        guard !data.isEmpty, data.count <= 16_384 else { return .unavailable }
        if status == 0, let inventory = try? JSONDecoder().decode(LegacyInventory.self, from: data), inventory.valid {
            return .inspected(inventory)
        }
        guard status == 1 else { return .unavailable }
        switch String(decoding: data, as: UTF8.self).trimmingCharacters(in: .newlines) {
        case "inspect-legacy-migration: refused wrong_key": return .wrongKey
        case "inspect-legacy-migration: refused source_has_pending_journal": return .pendingJournal
        case "inspect-legacy-migration: refused unknown_or_mixed_legacy_schema",
             "inspect-legacy-migration: refused not_a_database": return .unrecognized
        default: return .unavailable
        }
    }

    public var message: String {
        switch self {
        case .inspected: return "Nothing was imported. The counts say what the export contains, not what Atlas can import row by row."
        case .wrongKey: return "The selected export couldn’t be opened with that key. Nothing was imported."
        case .pendingJournal: return "This database may still be in use. Close the old app and make a fresh offline export before checking it again."
        case .unrecognized: return "Atlas couldn’t identify this export. Make sure you chose an old Finance, Library, Images or Aperture database and entered its key if encrypted."
        case .unavailable: return "Atlas couldn’t complete the check. Nothing was imported."
        }
    }
}

public struct LegacyRecoveryCheck: Decodable, Equatable, Sendable {
    public struct Row: Decodable, Equatable, Sendable, Identifiable {
        public let position: Int
        fileprivate let status: String

        public var id: Int { position }
        public var matched: Bool { ["matched_original", "matched_media_original"].contains(status) }

        public var message: String {
            switch status {
            case "matched_original", "matched_media_original": return "Exact match"
            case "no_exact_match": return "No exact match"
            case "not_in_reviewed_case": return "Matches the catalogue, but not this case"
            case "ambiguous_case_original": return "These bytes cannot identify one unique case original"
            case "legacy_media_hash_unavailable": return "The old catalogue lacks a checksum for a possible match"
            case "missing_original_document": return "File unavailable"
            case "original_document_changed": return "File changed during the check"
            default: return "Couldn’t verify this file"
            }
        }
    }

    public static let maxFiles = 100
    public let items: [Row]
    public let ready: Bool
    public let matchedCount: Int
    public let reviewDigest: String?
    public let requiredCount: Int?
    public let caseID: Int?
    fileprivate let selectedCount: Int
    fileprivate let recoveryPerformed: Bool

    enum CodingKeys: String, CodingKey {
        case items, ready
        case matchedCount = "matched_count"
        case selectedCount = "selected_count"
        case recoveryPerformed = "recovery_performed"
        case reviewDigest = "review_sha256"
        case requiredCount = "required_count"
        case caseID = "case_id"
    }

    public static func parse(status: Int32, data: Data, selected: Int, expectedCase: Int? = nil) -> Self? {
        guard (1...maxFiles).contains(selected), data.count <= 16_384,
              let value = try? JSONDecoder().decode(Self.self, from: data),
              !value.recoveryPerformed, value.selectedCount == selected,
              value.items.map(\.position) == Array(1...selected),
              value.matchedCount == value.items.filter(\.matched).count,
              value.caseID == expectedCase,
              value.requiredCount.map({ (1...maxFiles).contains($0) && expectedCase != nil }) ?? (expectedCase == nil),
              (expectedCase == nil ? value.ready == (value.matchedCount == selected)
                 : (!value.ready || (value.matchedCount == selected && value.requiredCount == selected))),
              (value.ready ? value.reviewDigest?.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil : value.reviewDigest == nil),
              status == (value.ready ? 0 : 1) else { return nil }
        return value
    }
}

public struct LegacyVaultReceipt: Decodable, Equatable, Sendable {
    public let kind: LegacyInventory.Kind
    public let digest: String
    public let bytes: Int
    public let sourceKeyPreserved: Bool

    enum CodingKeys: String, CodingKey {
        case kind = "legacy_kind"
        case digest = "database_sha256"
        case bytes = "database_bytes"
        case sourceKeyPreserved = "source_key_preserved"
    }

    public static func parse(status: Int32, data: Data, expecting kind: LegacyInventory.Kind? = nil) -> Self? {
        guard status == 0, (1...2048).contains(data.count),
              let receipt = try? JSONDecoder().decode(Self.self, from: data),
              receipt.bytes > 0, receipt.digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil,
              kind == nil || kind == receipt.kind else { return nil }
        return receipt
    }
}

public struct LegacyVaultPage: Decodable, Equatable, Sendable {
    public struct Cell: Decodable, Equatable, Sendable {
        public let text: String?
        public let partial: Bool
    }

    public let table: String
    public let columns: [String]
    public let rows: [[Cell]]
    public let fieldsNotShown: Int
    public let total: Int
    public let offset: Int
    public let next: Int?
    public let previous: Int?
    public let digest: String
    public let kind: LegacyInventory.Kind

    enum CodingKeys: String, CodingKey {
        case table, columns, rows, total, offset, next, previous
        case fieldsNotShown = "fields_not_shown"
        case digest = "database_sha256"
        case kind = "legacy_kind"
    }

    public static func tables(for kind: LegacyInventory.Kind) -> Set<String> {
        switch kind {
        case .finance:
            return ["transactions", "budgets", "payslips", "goals", "holdings", "statement_files", "finance_docs", "write_audit",
                    "notes", "tasks", "people", "important_dates", "events", "audit_log", "truncation_audit"]
        case .library:
            return ["documents", "cases", "links", "trip_items", "pending_changes", "file_moves", "write_audit", "trace"]
        case .images, .aperture:
            return ["items", "move_batches", "moves"]
        }
    }

    public static let tables = [LegacyInventory.Kind.finance, .library, .images, .aperture].reduce(into: Set<String>()) {
        $0.formUnion(tables(for: $1))
    }

    public static func parse(status: Int32, data: Data, table: String, offset: Int, digest: String) -> Self? {
        guard status == 0, (1...1_048_576).contains(data.count), tables.contains(table),
              let page = try? JSONDecoder().decode(Self.self, from: data),
              page.table == table, page.offset == offset, tables(for: page.kind).contains(table), offset >= 0, offset.isMultiple(of: 25),
              page.total >= offset, page.total <= Int.max - 25, page.rows.count == min(25, page.total - offset),
              page.fieldsNotShown >= 0, (1...16).contains(page.columns.count),
              Set(page.columns).count == page.columns.count,
              page.columns.allSatisfy({ $0.range(of: #"\A[a-z_]{1,48}\z"#, options: .regularExpression) != nil }),
              page.rows.allSatisfy({ $0.count == page.columns.count && $0.allSatisfy({ ($0.text?.unicodeScalars.count ?? 0) <= 240 }) }),
              page.previous == (offset > 0 ? offset - 25 : nil),
              page.next == (offset + 25 < page.total ? offset + 25 : nil),
              page.digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil,
              digest == page.digest else { return nil }
        return page
    }
}

public struct LegacyFinanceNote: Decodable, Equatable, Sendable {
    public let id: Int
    public let body: String
    public let digest: String
    public let archiveExcerpt: String?

    enum CodingKeys: String, CodingKey {
        case id, body
        case digest = "database_sha256"
        case archiveExcerpt = "archive_excerpt"
    }

    public static func parse(status: Int32, data: Data, id: Int, digest: String, archiveExcerpt: String? = nil) -> Self? {
        guard status == 0, (1...131_072).contains(data.count), id > 0,
              digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil,
              let note = try? JSONDecoder().decode(Self.self, from: data),
              note.id == id, note.digest == digest, note.archiveExcerpt == archiveExcerpt, (1...16_384).contains(note.body.utf8.count),
              !note.body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        return note
    }
}

public struct LegacyTaskProject: Decodable, Equatable, Sendable {
    public let id: Int
    public let digest: String
    public let title: String
    public let dueOn: String
    public let done: Bool

    enum CodingKeys: String, CodingKey {
        case id, title, done
        case digest = "database_sha256"
        case dueOn = "due_on"
    }

    public static func verified(status: Int32, data: Data, expecting selection: Self) -> Self? {
        guard status == 0, (1...2048).contains(data.count),
              let verified = try? JSONDecoder().decode(Self.self, from: data), verified == selection else { return nil }
        return verified
    }

    public static let maxBatch = 20

    public static func batchPayload(_ items: [Self], now: Date) -> [String: Any]? {
        guard let first = items.first, (2...maxBatch).contains(items.count), Set(items.map(\.id)).count == items.count,
              items.allSatisfy({ $0.digest == first.digest }) else { return nil }
        return ["database_sha256": first.digest, "date": ISO8601DateFormatter().string(from: now),
                "items": items.map { ["id": $0.id, "title": $0.title, "due_on": $0.dueOn, "done": $0.done] as [String: Any] }]
    }

    public var recordID: String { "legacy-task-" + digest + "-" + String(id) }

    public var draft: RecordDraft {
        var record = RecordDraft(domain: .projects)
        record.title = title
        record.dueOn = dueOn
        record.resolved = done
        record.reference = "Legacy Finance task " + String(id)
        return record
    }

    /// Copy only a task with no lost recurrence, time of day, or contact relationship.
    public static func reviewedRow(_ page: LegacyVaultPage, row: Int) -> Self? {
        guard page.kind == .finance, page.table == "tasks", page.fieldsNotShown == 0, page.rows.indices.contains(row),
              page.digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
        let fields = ["id", "title", "due", "recurrence", "done", "person_id"]
        var cells: [String: LegacyVaultPage.Cell] = [:]
        for field in fields {
            guard let index = page.columns.firstIndex(of: field), page.rows[row].indices.contains(index),
                  !page.rows[row][index].partial else { return nil }
            cells[field] = page.rows[row][index]
        }
        let due = cells["due"]?.text ?? ""
        guard let raw = cells["id"]?.text, let id = Int(raw), id > 0, String(id) == raw,
              let name = cells["title"]?.text, (1...120).contains(name.unicodeScalars.count),
              name == name.trimmingCharacters(in: .whitespacesAndNewlines),
              cells["person_id"]?.text == nil, cells["recurrence"]?.text == "none",
              let status = cells["done"]?.text, status == "0" || status == "1",
              due.isEmpty || RecordedCivilDay.display(due, locale: Locale(identifier: "en_US_POSIX")) != nil else { return nil }
        return Self(id: id, digest: page.digest, title: name, dueOn: due, done: status == "1")
    }
}

public struct LegacyVaultTitleSearch: Decodable, Equatable, Sendable {
    public struct Hit: Decodable, Equatable, Identifiable, Sendable {
        public let row: Int
        public let offset: Int
        public let label: String
        public var id: Int { row }
    }

    public let table: String
    public let kind: LegacyInventory.Kind
    public let digest: String
    public let found: [Hit]
    public let examined: Int
    public let partial: Bool

    enum CodingKeys: String, CodingKey {
        case table, found, examined, partial
        case kind = "legacy_kind"
        case digest = "database_sha256"
    }

    public static let tables: Set<String> = ["documents", "cases", "notes", "tasks", "people", "important_dates", "events", "goals", "holdings", "finance_docs"]

    public static func accepts(_ value: String) -> Bool {
        let term = value.trimmingCharacters(in: .whitespacesAndNewlines)
        return (1...100).contains(term.unicodeScalars.count)
            && value == term && !term.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
    }

    public static func parse(status: Int32, data: Data, table: String, kind: LegacyInventory.Kind, digest: String) -> Self? {
        guard status == 0, (1...100_000).contains(data.count), tables.contains(table),
              let report = try? JSONDecoder().decode(Self.self, from: data), report.table == table, report.kind == kind,
              report.digest == digest, digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil,
              (0...10_000).contains(report.examined), report.found.count <= 40,
              report.found.map(\.row) == Array(Set(report.found.map(\.row))).sorted(),
              report.found.allSatisfy({ hit in
                  hit.row > 0 && hit.row <= report.examined && hit.offset == ((hit.row - 1) / 25) * 25
                      && (1...240).contains(hit.label.unicodeScalars.count) && !hit.label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                      && !hit.label.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
              }) else { return nil }
        return report
    }
}

public struct LegacyTaskCopyPlan: Decodable, Equatable, Sendable {
    public let inspected: Int
    public let eligible: Int
    public let keptInVault: [String: Int]
    public let limited: Bool
    public let migrationPerformed: Bool
    public let digest: String

    enum CodingKeys: String, CodingKey {
        case inspected, eligible, limited
        case keptInVault = "kept_in_vault"
        case migrationPerformed = "migration_performed"
        case digest = "database_sha256"
    }

    private static let reasons = [
        "linked_person": "linked to a person", "recurrence": "has a repeating schedule",
        "due_date_or_time": "has a time or an unreadable due date", "title": "has an unreadable title",
        "status_or_identity": "has an unreadable status or identity",
    ]

    public var stayed: Int { inspected - eligible }

    public var keptLines: [String] {
        keptInVault.keys.sorted().compactMap { key in
            guard let description = Self.reasons[key], let count = keptInVault[key], count > 0 else { return nil }
            return "\(count): \(description)"
        }
    }

    public static func parse(status: Int32, data: Data, digest: String) -> Self? {
        guard status == 0, (1...2048).contains(data.count),
              let plan = try? JSONDecoder().decode(Self.self, from: data), plan.digest == digest,
              digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil,
              !plan.migrationPerformed, (0...10_000).contains(plan.inspected),
              (0...plan.inspected).contains(plan.eligible), Set(plan.keptInVault.keys).isSubset(of: Set(reasons.keys)),
              plan.keptInVault.values.allSatisfy({ $0 > 0 && $0 <= plan.inspected }),
              plan.keptInVault.values.reduce(0, +) == plan.stayed,
              !plan.limited || plan.inspected == 10_000 else { return nil }
        return plan
    }
}
