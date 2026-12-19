import Foundation

/// A provider-reported quote plus optional owner-written local follow-up. Only the exact reviewed plan is applied.
public struct TravelBookingPlan: Sendable {
    private let requestKey = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    public let offer: TravelBookingPreview.Offer
    public let title: String
    public let starts: Date
    public let ends: Date
    public let note: String

    public init(offer: TravelBookingPreview.Offer, title: String, starts: Date, ends: Date, note: String) {
        self.offer = offer
        self.title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        self.starts = starts
        self.ends = ends
        self.note = note.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var requestBody: [String: Any] {
        var body: [String: Any] = [
            "request_key": requestKey, "offer": offer.exactApprovalPayload,
            "calendar": ["title": title, "starts": starts.ISO8601Format(), "ends": ends.ISO8601Format()],
        ]
        if !note.isEmpty { body["note"] = note }
        return body
    }

    public func valid(at now: Date) -> Bool {
        offer.canReview(at: now) && !title.isEmpty && title.unicodeScalars.count <= 120 && note.unicodeScalars.count <= 1800 &&
            starts > now && ends.timeIntervalSince(starts) >= 60 && ends.timeIntervalSince(starts) <= 90 * 86_400
    }
}

public struct TravelBookingPlanResult: Decodable, Sendable {
    public enum Status: String, Decodable, Sendable {
        case ready, unavailable, changed, unconfirmed
        case bookedAndSaved = "booked_and_saved"
        case bookedLocalNotConfirmed = "booked_local_not_confirmed"
    }
    public struct Booking: Decodable, Sendable {
        public let bookingReference: String
        public let paidMinor: Int64
        public let currency: String
        enum CodingKeys: String, CodingKey {
            case bookingReference = "booking_reference", paidMinor = "paid_minor", currency
        }
    }
    public struct Review: Sendable {
        public let id: String
        public let stamp: String
        public let expiresAt: Date
    }
    public let status: Status
    public let booking: Booking?
    private let approvalID: String?
    private let reviewStamp: String?
    private let expiresAt: String?

    enum CodingKeys: String, CodingKey {
        case status, booking
        case approvalID = "approval_id", reviewStamp = "review_stamp", expiresAt = "expires_at"
    }

    public var review: Review? {
        guard status == .ready, let approvalID, let reviewStamp, let expiresAt,
              approvalID.range(of: "^[0-9a-f]{16}$", options: .regularExpression) != nil,
              reviewStamp.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil else { return nil }
        let formatter = ISO8601DateFormatter()
        if let end = formatter.date(from: expiresAt) { return Review(id: approvalID, stamp: reviewStamp, expiresAt: end) }
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: expiresAt).map { Review(id: approvalID, stamp: reviewStamp, expiresAt: $0) }
    }

    public func confirmed(for offer: TravelBookingPreview.Offer) -> Booking? {
        guard status == .bookedAndSaved || status == .bookedLocalNotConfirmed,
              let booking, booking.paidMinor == offer.totalMinor, booking.currency == offer.currency,
              booking.bookingReference.range(of: "^[A-Za-z0-9._-]{1,80}$", options: .regularExpression) != nil else { return nil }
        return booking
    }
}
