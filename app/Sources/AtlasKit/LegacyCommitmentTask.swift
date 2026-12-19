import Foundation

/// One exact reviewed legacy task with a local display name, not a contact or send action.
public struct LegacyCommitmentTask: Decodable, Equatable, Sendable {
    public struct Selection: Equatable, Sendable {
        public let id: Int
        public let personID: Int
        public let digest: String
    }

    public let id: Int
    public let personID: Int
    public let person: String
    public let title: String
    public let dueOn: String
    public let done: Bool
    public let digest: String

    enum CodingKeys: String, CodingKey {
        case id, person, title, done
        case personID = "person_id"
        case dueOn = "due_on"
        case digest = "database_sha256"
    }

    public var selection: Selection { Selection(id: id, personID: personID, digest: digest) }

    public static func reviewedRow(_ page: LegacyVaultPage, row: Int) -> Selection? {
        guard page.kind == .finance, page.table == "tasks", page.fieldsNotShown == 0, page.rows.indices.contains(row),
              page.digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
        func cell(_ field: String) -> String? {
            guard let column = page.columns.firstIndex(of: field), page.rows[row].indices.contains(column),
                  !page.rows[row][column].partial else { return nil }
            return page.rows[row][column].text
        }
        guard let raw = cell("id"), let id = Int(raw), id > 0, String(id) == raw,
              let person = cell("person_id"), let personID = Int(person), personID > 0, String(personID) == person,
              cell("recurrence") == "none", let status = cell("done"), status == "0" || status == "1"
        else { return nil }
        return Selection(id: id, personID: personID, digest: page.digest)
    }

    public static func verified(status: Int32, data: Data, expecting selection: Selection) -> Self? {
        guard status == 0, (1...4096).contains(data.count),
              let task = try? JSONDecoder().decode(Self.self, from: data), task.selection == selection,
              [task.title, task.person].allSatisfy({ value in
                  (1...120).contains(value.unicodeScalars.count)
                      && value == value.trimmingCharacters(in: .whitespacesAndNewlines)
                      && !value.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
              }),
              task.dueOn.isEmpty || RecordedCivilDay.display(task.dueOn, locale: Locale(identifier: "en_US_POSIX")) != nil
        else { return nil }
        return task
    }

    public var recordID: String { "legacy-commitment-" + String(digest.prefix(40)) + "-" + String(id) }

    public var draft: RecordDraft {
        var record = RecordDraft(domain: .commitments)
        record.title = title
        record.person = person
        record.dueOn = dueOn
        record.resolved = done
        return record
    }
}
