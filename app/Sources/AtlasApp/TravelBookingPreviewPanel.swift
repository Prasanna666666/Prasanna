import AtlasKit
import SwiftUI

struct TravelBookingPreviewPanel: View {
    let read: (String) async throws -> TravelBookingPreview
    let run: (TravelBookingPlan, TravelBookingPlanResult.Review?) async throws -> TravelBookingPlanResult
    let abandon: (String) async -> Void
    let activity: () -> Void
    let epoch: UUID
    let propose: (TravelBookingPreview.Offer) async -> Void
    @State private var workflowOffer: TravelBookingPreview.Offer?
    @Environment(\.scenePhase) private var scenePhase
    @State private var reviewing: UUID?
    @State private var changed = false
    @State private var quote = ""
    @State private var lookup: String?
    @State private var result: TravelBookingPreview?
    @State private var unavailable = false

    var body: some View {
        DisclosureGroup("Look up an exact booking quote") {
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Read the reported price and cancellation terms from your connected travel provider. This does not book anything.")
                    .font(TextStyle.caption)
                HStack {
                    TextField("Provider quote ID", text: $quote).disabled(lookup != nil || reviewing != nil).onSubmit { search() }
                    Button("Check price and terms") { search() }.disabled(!valid || lookup != nil || reviewing != nil)
                }
                if lookup != nil || reviewing != nil { ProgressView("Checking the provider…") }
                if changed { StateNotice(text: "The price, timing or terms changed or couldn’t be confirmed. Check the quote again before approving.") }
                if unavailable { StateNotice(text: "Atlas couldn’t read the quote.", style: .warning) }
                if let result { report(result) }
            }
        }
        .onChange(of: quote) { clear() }
        .onChange(of: scenePhase) { _, phase in if phase == .background { clear() } }
        .onDisappear { clear() }
        .sheet(item: $workflowOffer) { offer in
            TravelBookingPlanSheet(offer: offer, epoch: epoch, run: run, abandon: abandon, activity: activity)
        }
        .onChange(of: epoch) { _, _ in clear() }
        .task(id: lookup) {
            guard let id = lookup else { return }
            do {
                let found = try await read(id)
                guard !Task.isCancelled, lookup == id else { return }
                result = found
            } catch {
                guard !Task.isCancelled, lookup == id else { return }
                unavailable = true
            }
            lookup = nil
        }
    }

    private var valid: Bool { quote.range(of: "^[A-Za-z0-9._-]{1,80}$", options: .regularExpression) != nil }

    private func clear() {
        lookup = nil
        reviewing = nil
        result = nil
        changed = false
        unavailable = false
    }

    private func search() {
        guard valid, lookup == nil, reviewing == nil else { return }
        clear()
        lookup = quote
    }

    private func review(_ offer: TravelBookingPreview.Offer) {
        guard reviewing == nil, offer.canReview(at: Date()), quote == offer.id else { return }
        let ticket = UUID()
        reviewing = ticket
        Task { @MainActor in
            let current = try? await read(offer.id)
            guard reviewing == ticket else { return }
            defer { if reviewing == ticket { reviewing = nil } }
            guard current?.status == .reported, current?.offer == offer, offer.canReview(at: Date()) else {
                result = nil
                changed = true
                return
            }
            await propose(offer)
        }
    }

    @ViewBuilder private func report(_ value: TravelBookingPreview) -> some View {
        switch value.status {
        case .notConnected: StateNotice(text: "Connect a travel provider in Connections first.")
        case .noMatch: StateNotice(text: "The provider didn’t return that quote ID.")
        case .expired: StateNotice(text: "That quote has expired. Ask the provider for a fresh one.")
        case .unavailable: StateNotice(text: "The provider didn’t return a usable, all-fees-included offer.")
        case .reported:
            if let offer = value.offer, offer.id == quote, let expiry = ISO8601DateFormatter().date(from: offer.expiresAt), expiry > Date() {
                Text(offer.itinerary).font(TextStyle.headline)
                Text("\(offer.provider) · \(offer.travellers) travellers").font(TextStyle.caption)
                LabeledContent("Whole-party total", value: TravelBookingPreview.displayAmount(offer.totalMinor, currency: offer.currency))
                LabeledContent("Quote expires", value: expiry.formatted(date: .abbreviated, time: .shortened))
                Text(refund(offer)).font(TextStyle.caption)
                if let change = offer.nextChange {
                    TimelineView(.explicit([Date(), change].sorted())) { context in
                        if offer.canReview(at: context.date) {
                            Button("Review booking approval…") { review(offer) }.disabled(reviewing != nil)
                            Button("Book and add a private calendar entry…") { workflowOffer = offer }.disabled(reviewing != nil)
                        } else {
                            StateNotice(text: "The quote or its refund terms reached a deadline. Check again before approving.")
                        }
                    }
                }
                Text("Nothing is booked or charged until you approve the exact offer and the provider confirms it.").font(TextStyle.caption)
            } else {
                StateNotice(text: "Check again for a current quote.")
            }
        }
    }

    private func refund(_ offer: TravelBookingPreview.Offer) -> String {
        switch offer.refundPolicy {
        case "refundable":
            if let stamp = offer.refundBefore, let date = ISO8601DateFormatter().date(from: stamp), let fee = offer.refundFeeMinor {
                return "Provider reports a whole-party cancellation fee of \(TravelBookingPreview.displayAmount(fee, currency: offer.currency)) before \(date.formatted(date: .abbreviated, time: .shortened))."
            }
            return "The refund terms could not be confirmed."
        case "nonrefundable": return "Provider reports that this fare is non-refundable."
        case "window_passed": return "The provider’s reported refund deadline has passed."
        default: return "The provider did not confirm refund terms."
        }
    }
}
