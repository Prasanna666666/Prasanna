import Foundation
import XCTest
@testable import AtlasKit

@MainActor
final class PurchasePreviewTests: XCTestCase {
    private let exact: [String: Any] = [
        "id": "quote-fixture", "vendor": "Fixture vendor", "item": "Reusable bag", "quantity": 2,
        "destination": "Fixture delivery", "currency": "EUR", "total_minor": 3500, "fees_included": true,
        "deliver_by": "2026-12-20", "expires_at": "2026-12-17T14:00:00+00:00",
        "cancellation": "cancellable", "cancel_before": "2026-12-17T13:30:00+00:00", "cancel_fee_minor": 0,
        "return_terms": "Unused items returnable for 14 days.",
    ]

    func testPurchaseApprovalExpiresWithItsTermsAndNeedsAMatchingPaidReceipt() throws {
        let response: [String: Any] = ["status": "reported_offer", "offer": exact]
        let preview = try JSONDecoder().decode(PurchasePreview.self, from: JSONSerialization.data(withJSONObject: response))
        let before = try XCTUnwrap(SourceAccessHistory.date("2026-12-17T13:25:00+00:00"))
        let after = try XCTUnwrap(SourceAccessHistory.date("2026-12-17T13:30:00+00:00"))
        let offer = try XCTUnwrap(preview.checkedOffer(requestedID: "quote-fixture", now: before))
        XCTAssertNil(preview.checkedOffer(requestedID: "quote-fixture", now: after))
        let generated = ProposalRunner.step(
            ["status": "needs_approval", "approval_id": "fixture", "category": 2, "exact_payload": offer.exactApprovalPayload,
             "approval_expires_at": "2026-12-17T13:35:00+00:00"],
            action: "shopping.purchase", title: nil, now: before
        )
        guard case .needsApproval(let flow, _) = generated else { return XCTFail("Expected an exact preview") }
        XCTAssertFalse(flow.canApprove(now: after))
        XCTAssertTrue(flow.summary.rows.contains(where: { $0.value == "Fixture delivery" }))
        let receipt: [String: Any] = ["order_reference": "fixture-order", "paid_minor": Int64(3500), "currency": "EUR"]
        XCTAssertNotNil(ProposalRunner.purchaseConfirmation(["result": receipt], approved: offer.exactApprovalPayload))
        XCTAssertNil(ProposalRunner.purchaseConfirmation(["result": receipt.merging(["paid_minor": Int64(3501)]) { _, new in new }],
                                                         approved: offer.exactApprovalPayload))
    }
}
