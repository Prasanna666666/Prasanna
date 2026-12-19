import AtlasKit
import SwiftUI

struct PurchasePreviewPanel: View {
    let read: (String) async throws -> PurchasePreview
    let propose: (PurchasePreview.Offer) async -> Void

    @State private var reference = ""
    @State private var message: String?
    @State private var offer: PurchasePreview.Offer?
    @State private var request = UUID()
    @State private var busy = false

    private var quoteID: String { reference.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var valid: Bool { quoteID.range(of: #"^[A-Za-z0-9._-]{1,80}$"#, options: .regularExpression) != nil }

    var body: some View {
        DisclosureGroup("Review a shopping quote") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Read the final quote from your connected service. Looking it up doesn’t place an order.")
                HStack {
                    TextField("Provider quote ID", text: $reference)
                    Button("Check quote", action: lookup).disabled(!valid || busy)
                }
                if let message { StateNotice(text: message) }
                if let offer {
                    LabeledContent("Vendor", value: offer.vendor)
                    LabeledContent("Item and quantity", value: "(offer.item) × (offer.quantity)")
                    LabeledContent("Deliver to", value: offer.destination)
                    LabeledContent("Quoted delivery date", value: offer.deliverBy)
                    LabeledContent("Total including fees", value: TravelBookingPreview.displayAmount(offer.totalMinor, currency: offer.currency))
                    if let fee = offer.cancelFeeMinor, let deadline = SourceAccessHistory.date(offer.cancelBefore) {
                        Text("Cancel before (deadline.formatted()) for a fee of (TravelBookingPreview.displayAmount(fee, currency: offer.currency)).")
                    } else {
                        Text("The provider says this quote cannot be cancelled.")
                    }
                    Text("Returns: " + offer.returnTerms)
                    TimelineView(.periodic(from: .now, by: 1)) { clock in
                        Button("Review purchase for approval") { Task { await propose(offer) } }
                            .disabled(offer.cutoff.map { $0 <= clock.date } ?? true)
                    }
                }
            }.padding(.top, Space.sm)
        }
        .onChange(of: reference) { clear() }
        .onDisappear(perform: clear)
    }

    private func clear() {
        request = UUID()
        offer = nil
        message = nil
        busy = false
    }

    private func lookup() {
        guard valid, !busy else { return }
        let id = quoteID, ticket = UUID()
        request = ticket
        offer = nil
        message = nil
        busy = true
        Task { @MainActor in
            defer { if request == ticket { busy = false } }
            do {
                let result = try await read(id)
                guard request == ticket else { return }
                offer = result.checkedOffer(requestedID: id, now: Date())
                if offer == nil {
                    message = result.status == "not_connected" ? "Connect your shopping service first." :
                        "Atlas couldn’t confirm this quote and its full terms. Nothing was bought."
                }
            } catch {
                guard request == ticket else { return }
                message = "Atlas couldn’t read that quote. Nothing was bought."
            }
        }
    }
}
