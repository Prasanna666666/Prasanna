import Foundation

/// The owner's own Calendar, Contacts, Notes and Travel (UI/UX specification 4.6: views over shared Atlas context, shown only when the Core can serve them).
public enum OwnDomain: String, CaseIterable, Sendable {
    case calendar, contacts, notes, travel, inventory, admin, projects, commitments, groceries

    public var title: String {
        switch self {
        case .calendar: return "Calendar"
        case .contacts: return "Contacts"
        case .notes: return "Notes"
        case .travel: return "Travel"
        case .inventory: return "Inventory"
        case .admin: return "Administration"
        case .projects: return "Projects"
        case .commitments: return "People and commitments"
        case .groceries: return "Groceries"
        }
    }

    public var symbol: String {
        switch self {
        case .calendar: return "calendar"
        case .contacts: return "person.crop.circle"
        case .notes: return "note.text"
        case .travel: return "airplane"
        case .inventory: return "shippingbox"
        case .admin: return "doc.text"
        case .projects: return "checklist"
        case .commitments: return "heart.text.square"
        case .groceries: return "basket"
        }
    }

    /// Calendar events and trips have a start and an optional end.
    public var hasDates: Bool { self == .calendar || self == .travel }

    public var createAction: String { rawValue + ".create" }
    public var editAction: String { rawValue + ".edit" }
    public var archiveAction: String { rawValue + ".archive" }

    public init?(areaTitle: String) {
        guard let match = OwnDomain.allCases.first(where: { $0.title == areaTitle }) else { return nil }
        self = match
    }

    /// The short sentence under the title: what this area is for and the next useful step.
    public var emptyText: String {
        switch self {
        case .calendar: return "No events yet. Add one, and Atlas will tell you when two of them overlap."
        case .contacts: return "No contacts yet. Add the people you want Atlas to know about."
        case .notes: return "No notes yet. Add a note and Atlas can find it later."
        case .travel: return "No trips yet. Add one with its dates and booking, and keep it all in one place."
        case .inventory: return "No items yet. Add something you own with its location, return date or warranty."
        case .admin: return "No administrative items yet. Add a letter, renewal or deadline."
        case .projects: return "No projects yet. Add a deliverable and track its blockers, decisions and deadlines."
        case .commitments: return "No commitments yet. Add a date, an item to remember, or a message draft."
        case .groceries: return "Your grocery list is empty. Add something you need."
        }
    }
}

public enum ApplicationStage: String, CaseIterable {
    case project = "", saved, applied, interview, offer, closed

    public var title: String {
        switch self {
        case .project: return "Project"
        case .saved: return "Saved"
        case .applied: return "Applied"
        case .interview: return "Interview"
        case .offer: return "Offer"
        case .closed: return "Closed"
        }
    }

    public static func of(_ record: OwnRecord) -> Self {
        Self(rawValue: record.fields["application_stage"] ?? "") ?? .project
    }
}

public enum InventoryOwnership: String, CaseIterable {
    case owned, returned, sold
    public var title: String { rawValue.capitalized }
}

public enum InventoryRepair: String, CaseIterable {
    case none, inProgress = "in_progress", finished
    public var title: String {
        switch self {
        case .none: return "No repair"
        case .inProgress: return "In repair"
        case .finished: return "Repair finished"
        }
    }
}

public struct OwnRecord: Identifiable, Equatable {
    public let id: String
    public let title: String
    public let date: String
    public let version: Int
    public let fields: [String: String]

    /// One plain line of detail for a row, from the fields that matter for the domain.
    public func detail(for domain: OwnDomain, locale: Locale? = nil) -> String {
        func recorded(_ field: String, _ prefix: String) -> String? {
            guard let date = fields[field], !date.isEmpty else { return nil }
            if let locale {
                guard let day = RecordedCivilDay.display(date, locale: locale) else { return prefix + ": invalid recorded date" }
                return prefix + " " + day
            }
            return prefix + " " + date
        }
        switch domain {
        case .calendar:
            return [scheduled("starts"), scheduled("ends").map { "Ends " + $0 }, fields["location"]]
                .compactMap { $0 }.joined(separator: " · ")
        case .contacts: return [fields["organisation"], fields["phone"], fields["email"]].compactMap { $0 }.joined(separator: " · ")
        case .notes: return fields["text"] ?? ""
        case .travel:
            return [JourneyStatus.of(self).title, scheduled("starts"), scheduled("ends").map { "Ends " + $0 }, fields["booking"]]
                .compactMap { $0 }.joined(separator: " · ")
        case .commitments:
            let status = fields["status"] == "resolved" ? "Done" : "Open"
            let priority = status == "Open" && fields["follow_up_priority"] == "high" ? "Priority follow-up" : nil
            return [fields["person"], recorded("due_on", "On"), status, priority].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        case .projects:
            let stage = ApplicationStage.of(self)
            if stage != .project {
                return [fields["employer"], stage.title, stage == .closed ? nil : recorded("due_on", "Follow up")]
                    .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
            }
            let status = fields["status"] == "resolved" ? "Done" : "Open"
            return [status, recorded("due_on", "Due"), fields["deliverable"], fields["blocker"]].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        case .admin:
            let status = fields["status"] == "resolved" ? "Resolved" : "Open"
            return [fields["issuer"], recorded("due_on", "Due"), status].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        case .groceries:
            return [fields["quantity"], fields["note"], fields["status"] == "bought" ? "Bought" : "Needed"].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        case .inventory:
            let ownership = InventoryOwnership(rawValue: fields["ownership_status"] ?? "") ?? .owned
            let repair = InventoryRepair(rawValue: fields["repair_status"] ?? "") ?? .none
            let values = [ownership == .owned ? nil : ownership.title, fields["category"], fields["location"],
                          ownership == .owned ? recorded("warranty_until", "Warranty to") : nil,
                          ownership == .owned ? recorded("return_by", "Return by") : nil,
                          repair == .none ? nil : repair.title,
                          ownership == .owned && repair == .inProgress ? recorded("repair_due", "Follow up") : nil,
                          fields["note"]]
            return values.compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
        }
    }
    private func scheduled(_ endpoint: String) -> String? {
        ScheduledTimeLabel.saved(fields[endpoint], zone: fields[endpoint + "_zone"])
    }

}

public struct OwnRecordsPage: Equatable {
    public let offset: Int
    public let total: Int
    public let count: Int
    public let next: String?
    public let previous: String?

    public var summary: String { count == 0 ? "No records in this page." : "Showing \(offset + 1)–\(offset + count) of \(total)." }

    public init?(_ raw: [String: Any]) {
        guard let offset = raw["offset"] as? Int, let total = raw["total"] as? Int,
              let rows = raw["records"] as? [[String: Any]], offset >= 0, total >= 0, offset <= total,
              rows.count <= total - offset else { return nil }
        self.offset = offset
        self.total = total
        count = rows.count
        next = raw["next_cursor"] as? String
        previous = raw["previous_cursor"] as? String
    }
}

public enum RecordsOutcome {
    public static func from(_ response: [String: Any]) -> LoadState<[OwnRecord]> {
        guard let rows = response["records"] as? [[String: Any]] else { return .unavailable(.unknownState) }
        let records: [OwnRecord] = rows.compactMap { row in
            guard let id = row["id"] as? String, let title = row["title"] as? String, let date = row["date"] as? String, let version = row["version"] as? Int else { return nil }
            let fields = (row["fields"] as? [String: Any] ?? [:]).compactMapValues { $0 as? String }
            return OwnRecord(id: id, title: title, date: date, version: version, fields: fields)
        }
        var entries: [String: OwnRecord] = [:]
        var disputed = Set<String>()
        var order: [String] = []
        for row in records {
            if let earlier = entries[row.id] {
                if earlier != row { disputed.insert(row.id) }
            } else { order.append(row.id) }
            entries[row.id] = row
        }
        let usable = order.filter { !disputed.contains($0) }.compactMap { entries[$0] }
        if !disputed.isEmpty || records.count != rows.count {
            return .partial(usable, note: "Some records had conflicting versions or couldn’t be read. Atlas excluded them from the displayed counts without changing the originals.")
        }
        return usable.isEmpty ? .empty : .loaded(usable)
    }
}

/// What the owner typed to add something. Validation says what is wrong in plain words; the payload is exactly what the Core's action expects.
public struct RecordDraft: Equatable {
    public var domain: OwnDomain
    public var title = ""
    public var text = ""  // a note's text
    public var starts: Date?
    public var ends: Date?
    public var startsZone: String?
    public var endsZone: String?
    public var location = ""
    public var booking = ""
    public var person = ""
    public var preferences = ""
    public var priorityCommitment = false
    public var applicationStage: ApplicationStage = .project
    public var employer = ""
    public var deliverable = ""
    public var blocker = ""
    public var blockedBy = ""
    public var decision = ""
    public var issuer = ""
    public var reference = ""
    public var dueOn = ""
    public var evidenceNotes = ""
    public var responseDraft = ""
    public var resolved = false
    public var category = ""
    public var warrantyUntil = ""
    public var returnBy = ""
    public var receiptReference = ""
    public var serialReference = ""
    public var ownership = InventoryOwnership.owned
    public var repair = InventoryRepair.none
    public var repairDue = ""
    public var repairNote = ""
    public var returned: Bool {
        get { ownership == .returned }
        set { ownership = newValue ? .returned : .owned }
    }
    public var groceryQuantity = ""
    public var bought = false
    public var phone = ""
    public var email = ""

    public init(domain: OwnDomain) { self.domain = domain }

    public init(commitment record: OwnRecord) {
        domain = .commitments
        title = record.title
        dueOn = record.fields["due_on"] ?? ""
        person = record.fields["person"] ?? ""
        preferences = record.fields["preferences"] ?? ""
        priorityCommitment = record.fields["follow_up_priority"] == "high"
        responseDraft = record.fields["planned_message"] ?? ""
        resolved = record.fields["status"] == "resolved"
    }

    private var commitmentFields: [String: String] {
        ["due_on": dueOn, "person": person.trimmingCharacters(in: .whitespacesAndNewlines),
         "preferences": preferences, "planned_message": responseDraft, "status": resolved ? "resolved" : "open",
         "follow_up_priority": priorityCommitment ? "high" : "normal"]
    }

    public func commitmentEditPayload(for record: OwnRecord) -> [String: Any]? {
        guard domain == .commitments, problem() == nil else { return nil }
        return ["id": record.id, "expected_version": record.version,
                "title": title.trimmingCharacters(in: .whitespacesAndNewlines), "fields": commitmentFields]
    }

    public init(project record: OwnRecord) {
        domain = .projects
        title = record.title
        dueOn = record.fields["due_on"] ?? ""
        reference = record.fields["reference"] ?? ""
        applicationStage = ApplicationStage.of(record)
        employer = record.fields["employer"] ?? ""
        deliverable = record.fields["deliverable"] ?? ""
        decision = record.fields["decision"] ?? ""
        blocker = record.fields["blocker"] ?? ""
        blockedBy = record.fields["blocked_by"] ?? ""
        resolved = record.fields["status"] == "resolved"
    }

    private func projectFields(wasApplication: Bool = false) -> [String: String] {
        let closed = applicationStage == .project ? resolved : applicationStage == .closed
        var fields = ["due_on": dueOn, "reference": reference, "deliverable": deliverable, "decision": decision,
                      "blocker": blocker, "blocked_by": blockedBy, "status": closed ? "resolved" : "open"]
        if wasApplication || applicationStage != .project {
            fields["application_stage"] = applicationStage.rawValue
            fields["employer"] = applicationStage == .project ? "" : employer.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return fields
    }

    public func projectEditPayload(for record: OwnRecord) -> [String: Any]? {
        guard domain == .projects, problem() == nil else { return nil }
        return ["id": record.id, "expected_version": record.version,
                "title": title.trimmingCharacters(in: .whitespacesAndNewlines), "fields": projectFields(wasApplication: ApplicationStage.of(record) != .project)]
    }

    public init(admin record: OwnRecord) {
        domain = .admin
        title = record.title
        issuer = record.fields["issuer"] ?? ""
        reference = record.fields["reference"] ?? ""
        dueOn = record.fields["due_on"] ?? ""
        text = record.fields["letter_notes"] ?? ""
        evidenceNotes = record.fields["evidence_notes"] ?? ""
        responseDraft = record.fields["response_draft"] ?? ""
        resolved = record.fields["status"] == "resolved"
    }

    private var adminFields: [String: String] {
        ["issuer": issuer, "reference": reference, "due_on": dueOn, "letter_notes": text,
         "evidence_notes": evidenceNotes, "response_draft": responseDraft, "status": resolved ? "resolved" : "open"]
    }

    public func adminEditPayload(for record: OwnRecord) -> [String: Any]? {
        guard domain == .admin, problem() == nil else { return nil }
        return ["id": record.id, "expected_version": record.version,
                "title": title.trimmingCharacters(in: .whitespacesAndNewlines), "fields": adminFields]
    }

    public init(grocery record: OwnRecord) {
        domain = .groceries
        title = record.title
        groceryQuantity = record.fields["quantity"] ?? ""
        text = record.fields["note"] ?? ""
        bought = record.fields["status"] == "bought"
    }

    private var groceryFields: [String: String] {
        ["quantity": groceryQuantity.trimmingCharacters(in: .whitespacesAndNewlines), "note": text, "status": bought ? "bought" : "needed"]
    }

    public func groceryEditPayload(for record: OwnRecord) -> [String: Any]? {
        guard domain == .groceries, problem() == nil else { return nil }
        return ["id": record.id, "expected_version": record.version,
                "title": title.trimmingCharacters(in: .whitespacesAndNewlines), "fields": groceryFields]
    }

    public init(inventory record: OwnRecord) {
        domain = .inventory
        title = record.title
        category = record.fields["category"] ?? ""
        location = record.fields["location"] ?? ""
        warrantyUntil = record.fields["warranty_until"] ?? ""
        returnBy = record.fields["return_by"] ?? ""
        receiptReference = record.fields["receipt_ref"] ?? ""
        serialReference = record.fields["serial_ref"] ?? ""
        ownership = InventoryOwnership(rawValue: record.fields["ownership_status"] ?? "") ?? .owned
        repair = InventoryRepair(rawValue: record.fields["repair_status"] ?? "") ?? .none
        repairDue = record.fields["repair_due"] ?? ""
        repairNote = record.fields["repair_note"] ?? ""
        text = record.fields["note"] ?? ""
    }

    private var inventoryFields: [String: String] {
        ["category": category, "location": location, "warranty_until": warrantyUntil, "return_by": returnBy, "note": text,
         "receipt_ref": receiptReference.trimmingCharacters(in: .whitespacesAndNewlines),
         "serial_ref": serialReference.trimmingCharacters(in: .whitespacesAndNewlines),
         "ownership_status": ownership.rawValue, "repair_status": repair.rawValue,
         "repair_due": repairDue.trimmingCharacters(in: .whitespacesAndNewlines),
         "repair_note": repairNote.trimmingCharacters(in: .whitespacesAndNewlines)]
    }

    public func inventoryEditPayload(for record: OwnRecord) -> [String: Any]? {
        guard domain == .inventory, problem() == nil else { return nil }
        return [
            "id": record.id, "expected_version": record.version,
            "title": title.trimmingCharacters(in: .whitespacesAndNewlines),
            "fields": inventoryFields,
        ]
    }

    private static func iso(_ date: Date) -> String { ISO8601DateFormatter().string(from: date) }

    public func problem() -> String? {
        if title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return domain == .contacts ? "Enter a name." : (domain == .travel ? "Enter where you are going." : "Enter a title.") }
        switch domain {
        case .notes: return text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "Write the note." : nil
        case .calendar, .travel:
            guard let starts else { return "Choose when it starts." }
            if let ends, ends < starts { return "The end cannot be before the start." }
            return nil
        case .commitments: return person.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "Enter the person’s name." : nil
        case .projects:
            if applicationStage != .project && !(1...120).contains(employer.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count) {
                return "Enter an employer (up to 120 characters)."
            }
            return nil
        case .admin, .inventory, .contacts, .groceries: return nil
        }
    }

    /// The payload of the create action, or nil while the draft has a problem.
    public func createPayload(id: String, now: Date) -> [String: Any]? {
        guard problem() == nil else { return nil }
        let name = title.trimmingCharacters(in: .whitespacesAndNewlines)
        switch domain {
        case .notes: return ["id": id, "date": Self.iso(now), "title": name, "fields": ["text": text]]
        case .calendar, .travel:
            guard let starts else { return nil }
            var fields: [String: String] = ["starts": Self.iso(starts)]
            if let startsZone { fields["starts_zone"] = startsZone }
            if let ends {
                fields["ends"] = Self.iso(ends)
                if let endsZone { fields["ends_zone"] = endsZone }
            }
            if domain == .calendar, !location.isEmpty { fields["location"] = location }
            if domain == .travel, !booking.isEmpty { fields["booking"] = booking }
            return ["id": id, "date": Self.iso(starts), "title": name, "fields": fields]
        case .commitments:
            return ["id": id, "date": Self.iso(now), "title": name, "fields": commitmentFields]
        case .projects:
            return ["id": id, "date": Self.iso(now), "title": name, "fields": projectFields()]
        case .admin:
            return ["id": id, "date": Self.iso(now), "title": name, "fields": adminFields]
        case .groceries:
            return ["id": id, "date": Self.iso(now), "title": name, "fields": groceryFields]
        case .inventory:
            let fields = inventoryFields.filter { !$0.value.isEmpty && !($0.key == "repair_status" && repair == .none) }
            return ["id": id, "date": Self.iso(now), "title": name, "fields": fields]
        case .contacts:
            var fields: [String: String] = ["name": name]
            if !phone.isEmpty { fields["phone"] = phone }
            if !email.isEmpty { fields["email"] = email }
            return ["id": id, "date": Self.iso(now), "title": name, "fields": fields]
        }
    }
}

public enum RecordIdentity {
    /// A new, readable, unique id the Core accepts (`[A-Za-z0-9._-]{1,120}`).
    public static func make(domain: OwnDomain, uuid: UUID = UUID()) -> String { domain.rawValue + "-" + uuid.uuidString.lowercased() }
}

/// Checkmarks record what the owner reviewed. They are not verified bookings or entry advice.
public enum TripPreparation: String, CaseIterable {
    case route = "route_checked"
    case stay = "stay_checked"
    case documents = "documents_checked"
    case budget = "budget_checked"

    public var subject: String {
        switch self {
        case .route: return "Route and transport"
        case .stay: return "Accommodation"
        case .documents: return "Entry rules and documents"
        case .budget: return "Costs and budget"
        }
    }

    public var label: String { subject + " reviewed" }

    public func isChecked(in trip: OwnRecord) -> Bool { trip.fields[rawValue] == "yes" }

    public func editPayload(for trip: OwnRecord) -> [String: Any] {
        ["id": trip.id, "expected_version": trip.version, "fields": [rawValue: isChecked(in: trip) ? "no" : "yes"]]
    }
}

public enum GroceryChecklist {
    /// A readable, owner-copyable handoff. Include only needed items and their quantities, never private notes.
    public static func copyable(_ records: [OwnRecord]) -> String {
        records.compactMap { row -> String? in
            guard row.fields["status"] == "needed" else { return nil }
            let name = row.title.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            guard !name.isEmpty else { return nil }
            let quantity = (row.fields["quantity"] ?? "").split(whereSeparator: \.isWhitespace).joined(separator: " ")
            return "• " + name + (quantity.isEmpty ? "" : " (" + quantity + ")")
        }.joined(separator: "\n")
    }
}

public enum PaperworkQueue {
    public static func togglePayload(_ record: OwnRecord) -> [String: Any]? {
        guard let status = record.fields["status"], status == "open" || status == "resolved" else { return nil }
        return ["id": record.id, "expected_version": record.version,
                "fields": ["status": status == "open" ? "resolved" : "open"]]
    }

    /// Keep confirmed civil dates first, without assigning a date to undated
    /// paperwork or reopening an item the owner marked resolved.
    public static func ordered(_ records: [OwnRecord]) -> [OwnRecord] {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.isLenient = false
        let ranked = records.enumerated().map { entry -> (Int, String, Int, OwnRecord) in
            let row = entry.element
            guard row.fields["status"] == "open" else { return (2, "", entry.offset, row) }
            if let raw = row.fields["due_on"], let parsed = formatter.date(from: raw), formatter.string(from: parsed) == raw {
                return (0, raw, entry.offset, row)
            }
            return (1, "", entry.offset, row)
        }
        return ranked.sorted { ($0.0, $0.1, $0.2) < ($1.0, $1.1, $1.2) }.map { $0.3 }
    }
}

public enum JourneyStatus: String, CaseIterable {
    case planned, visited, notTaken = "not_taken"

    public var title: String {
        switch self {
        case .planned: return "Planned"
        case .visited: return "Visited"
        case .notTaken: return "Did not take"
        }
    }

    public static func of(_ record: OwnRecord) -> Self {
        Self(rawValue: record.fields["journey_status"] ?? "") ?? .planned
    }
}

public struct TripJournal: Equatable {
    public var status: JourneyStatus
    public var places: String
    public var events: String

    public init(record: OwnRecord) {
        status = JourneyStatus.of(record)
        places = record.fields["visited_places"] ?? ""
        events = record.fields["attended_events"] ?? ""
    }

    public static func entries(_ text: String) -> [String] {
        text.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    public func editPayload(for record: OwnRecord) -> [String: Any]? {
        let cleanedPlaces = Self.entries(places).joined(separator: "\n")
        let cleanedEvents = Self.entries(events).joined(separator: "\n")
        guard cleanedPlaces.unicodeScalars.count <= 1600, cleanedEvents.unicodeScalars.count <= 1600 else { return nil }
        return ["id": record.id, "expected_version": record.version,
                "fields": ["journey_status": status.rawValue, "visited_places": cleanedPlaces, "attended_events": cleanedEvents]]
    }
}

public enum AdminCorrespondence {
    /// Prepare a local question, never send it. Record labels are data, not instructions.
    public static func question(for record: OwnRecord) -> String {
        let reference = record.fields["reference"] ?? ""
        let item = [record.title, reference].filter { !$0.isEmpty }.joined(separator: " · ")
        let label = String(item.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(160))
        return """
        Find the official letter matching this record label: “\(label)”.
        Explain what it asks for in plain language. Quote and cite any deadline, required evidence and submission instructions from the letter. Flag anything not stated or unclear. Prepare an evidence checklist and an unsent draft response with blank placeholders for any unknown details. Do not invent requirements or file or send anything.
        """
    }
}

public enum ProjectReview {
    public static func question(for record: OwnRecord) -> String {
        let item = [record.title, record.fields["reference"] ?? ""].filter { !$0.isEmpty }.joined(separator: " · ")
        let label = String(item.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(160))
        if ApplicationStage.of(record) != .project {
            return """
            Review the job application matching “\(label)” using only my enabled documents and mail.
            Cite the posting or correspondence for each stated requirement, actual application stage, deadline and next step. Label anything unconfirmed or missing. Do not send, submit, or update anything.
            """
        }
        return """
        Review the project matching this label: “\(label)”.
        Use my enabled documents and mail to identify deliverables, due dates, decisions, blockers and dependencies. Cite the source for each finding. Separate agreed facts from suggestions and tell me what is missing. Do not send anything or update any records.
        """
    }
}

public enum TripPacking {
    public struct Item: Identifiable, Equatable, Sendable {
        public let id = UUID()
        public var name: String
        public var packed: Bool
        public var section: String
        public init(name: String, packed: Bool = false, section: String = "") {
            self.name = name
            self.packed = packed
            self.section = section
        }
        public var label: String { section.isEmpty ? name : section + " · " + name }
        public static func == (lhs: Self, rhs: Self) -> Bool {
            lhs.name == rhs.name && lhs.packed == rhs.packed && lhs.section == rhs.section
        }
    }

    private static let sections = Set(["Documents", "Money", "Clothes", "Toiletries", "Health", "Electronics", "Other"])
    public static let maxItems = 200
    public static let maxNameCharacters = 120
    public static let maxWireBytes = 24 * 1024

    public static func validName(_ text: String) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            text.unicodeScalars.count <= maxNameCharacters && !text.unicodeScalars.contains {
                $0.value < 32 || (127...159).contains($0.value) || $0.value == 0x2028 || $0.value == 0x2029
            }
    }

    public static func decode(_ wire: String) -> [Item]? {
        if wire.isEmpty { return [] }
        guard wire.utf8.count <= maxWireBytes else { return nil }
        let rows = wire.split(separator: "\n", omittingEmptySubsequences: false)
        guard rows.count <= maxItems else { return nil }
        let items: [Item] = rows.compactMap { row in
            let parts = row.split(separator: "\t", omittingEmptySubsequences: false)
            guard (2...3).contains(parts.count), parts[0] == "0" || parts[0] == "1",
                  let name = parts.last.map(String.init), validName(name) else { return nil }
            let section = parts.count == 3 ? String(parts[1]) : ""
            if parts.count == 3 && !sections.contains(section) { return nil }
            return Item(name: name, packed: parts[0] == "1", section: section)
        }
        return items.count == rows.count ? items : nil
    }

    public static func items(in trip: OwnRecord) -> [Item] {
        decode(trip.fields["packing_checklist"] ?? "") ?? []
    }

    public static func wire(_ items: [Item]) -> String? {
        guard items.count <= maxItems, items.allSatisfy({ validName($0.name) && ($0.section.isEmpty || sections.contains($0.section)) }) else { return nil }
        let formatted = items.map { ($0.packed ? "1\t" : "0\t") + ($0.section.isEmpty ? "" : $0.section + "\t") + $0.name }.joined(separator: "\n")
        return formatted.utf8.count <= maxWireBytes ? formatted : nil
    }

    public static func editPayload(_ items: [Item], for trip: OwnRecord) -> [String: Any]? {
        guard let value = wire(items) else { return nil }
        return ["id": trip.id, "expected_version": trip.version, "fields": ["packing_checklist": value]]
    }

    public static func importPreview(_ response: [String: Any]) throws -> [Item] {
        guard let status = response["status"] as? String, status == "ready" || status == "no_matching_trip",
              let packed = response["packed_count"] as? Int, let count = response["item_count"] as? Int,
              let value = response["checklist"] as? String, let items = decode(value),
              items.count == count, items.filter(\.packed).count == packed, (status == "ready") == !items.isEmpty else {
            throw AtlasError.local(importRefusal(response["reason"] as? String))
        }
        return items
    }

    private static func importRefusal(_ reason: String?) -> String {
        switch reason {
        case "wrong_key": return "This export couldn’t be opened with that key."
        case "vault_passphrase_invalid", "vault_authentication_failed": return "The vault couldn’t be opened. Check the passphrase and make sure you selected the original vault."
        case "source_has_pending_journal", "original_changed": return "Close the old app and select a fresh offline export."
        case "no_legacy_packing": return "This export has no Library packing lists."
        case "unmappable_checklist": return "This list contains items Atlas can’t import exactly. The original wasn’t changed."
        default: return "Atlas couldn’t verify the selected packing list. Nothing was imported."
        }
    }
}

public enum InventoryReceiptLookup {
    /// A short, literal local search draft. Never opens a path/URL, includes serial numbers, or sends a question.
    public static func query(for record: OwnRecord) -> String? {
        let text = (record.fields["receipt_ref"] ?? "").split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard !text.isEmpty, text.unicodeScalars.count <= 160,
              text.rangeOfCharacter(from: .controlCharacters) == nil else { return nil }
        return text
    }

    public static func sources(within grants: [String]) -> [String] {
        ["documents", "mail"].filter { grants.contains($0) }
    }
}
