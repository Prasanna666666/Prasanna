import AtlasKit
import SwiftUI

struct TravelBookingPlanSheet: View {
    let offer: TravelBookingPreview.Offer
    let epoch: UUID
    let run: (TravelBookingPlan, TravelBookingPlanResult.Review?) async throws -> TravelBookingPlanResult
    let abandon: (String) async -> Void
    let activity: () -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var title = ""
    @State private var start = Date.now.addingTimeInterval(3600)
    @State private var end = Date.now.addingTimeInterval(7200)
    @State private var note = ""
    @State private var pending: Pending?
    @State private var state: Outcome?
    @State private var busy = false
    @State private var ticket: UUID?
    @State private var confirming = false

    private struct Pending {
        let plan: TravelBookingPlan
        let review: TravelBookingPlanResult.Review
    }
    private enum Outcome {
        case changed, unavailable, unknown
        case booked(TravelBookingPlanResult.Booking, localConfirmed: Bool)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Book and add a calendar entry", subtitle: "One provider booking, then a private Atlas calendar entry and optional note.")
            if scenePhase == .active {
                Text(verbatim: offer.itinerary).font(.headline)
                LabeledContent("Whole-party total", value: price)
                LabeledContent("Provider", value: offer.provider)
                Text(refundLine).font(.caption)
                if let state { result(state) }
                if let pending { review(pending) }
                else if !isTerminal { fields }
            } else {
                Text("The reviewed details are hidden while Atlas isn’t active.")
            }
            if busy { ProgressView("Waiting for confirmation…") }
            Button("Done") { dismiss() }.disabled(busy)
        }
        .padding(Space.xl).frame(width: 560)
        .interactiveDismissDisabled(busy)
        .confirmationDialog("Approve booking for " + price + "?", isPresented: $confirming) {
            if let pending {
                Button("Approve the charge and book") { submit(pending) }
            }
        } message: {
            Text("Atlas sends the exact offer to this provider. Only a confirmed booking is followed by local calendar and note writes. Undoing local records won’t cancel the booking.")
        }
        .onChange(of: epoch) { _, _ in if !busy { clearReview() } }
        .onChange(of: scenePhase) { _, phase in if phase != .active { confirming = false } }
        .onDisappear {
            confirming = false
            if !busy { clearReview() }
        }
    }

    private var price: String { TravelBookingPreview.displayAmount(offer.totalMinor, currency: offer.currency) }

    private var refundLine: String {
        if offer.refundPolicy == "refundable", let fee = offer.refundFeeMinor, let deadline = offer.refundBefore {
            return "Provider reports a cancellation fee of " + TravelBookingPreview.displayAmount(fee, currency: offer.currency)
                + " before " + deadline + "."
        }
        if offer.refundPolicy == "nonrefundable" { return "Provider reports this quote is non-refundable." }
        return "The provider hasn’t confirmed current refund terms."
    }

    private var isTerminal: Bool {
        switch state {
        case .booked, .unknown: return true
        default: return false
        }
    }

    private var fields: some View {
        let plan = TravelBookingPlan(offer: offer, title: title, starts: start, ends: end, note: note)
        return VStack(alignment: .leading, spacing: Space.sm) {
            Text("Enter your own calendar times. These aren’t inferred from the quote. Nothing is written to Apple Calendar.")
                .font(.caption)
            TextField("Private calendar title", text: $title)
            DatePicker("Starts", selection: $start)
            DatePicker("Ends", selection: $end)
            TextField("Optional private note", text: $note, axis: .vertical).lineLimit(1...4)
            Button("Check exact booking and calendar…") { prepare(plan) }.disabled(busy || !plan.valid(at: .now))
        }.disabled(busy)
    }

    private func review(_ pending: Pending) -> some View {
        TimelineView(.explicit([Date.now, pending.review.expiresAt].sorted())) { clock in
            VStack(alignment: .leading, spacing: Space.sm) {
                Text("Private calendar entry: " + pending.plan.title).font(.headline)
                Text(pending.plan.starts.formatted() + " to " + pending.plan.ends.formatted())
                if !pending.plan.note.isEmpty { Text(verbatim: pending.plan.note).textSelection(.enabled) }
                HStack {
                    Button("Change private details") { clearReview() }.disabled(busy)
                    Button("Review charge and confirm…") { confirming = true }
                        .buttonStyle(.borderedProminent)
                        .disabled(busy || pending.review.expiresAt <= clock.date || !pending.plan.valid(at: clock.date))
                }
            }
        }
    }

    @ViewBuilder private func result(_ state: Outcome) -> some View {
        switch state {
        case .changed:
            StateNotice(text: "The quote, approval or connection changed. Nothing was confirmed; read the current quote again.", style: .warning)
        case .unavailable:
            StateNotice(text: "Atlas couldn’t prepare this workflow. Check your travel connection and local write settings.", style: .warning)
        case .unknown:
            StateNotice(text: "Atlas couldn’t confirm the booking. Check the original provider and Activity before trying anything again.", style: .warning)
            Button("Open Activity") { activity(); dismiss() }
        case .booked(let booking, let localConfirmed):
            Text("Booking confirmed: " + booking.bookingReference).font(.headline)
            Text("Paid " + TravelBookingPreview.displayAmount(booking.paidMinor, currency: booking.currency))
            Text(localConfirmed ? "Your private calendar entry and any selected note were saved."
                                : "The booking is confirmed. Atlas couldn’t confirm all local records. Don’t book again.")
            Button("Open Activity") { activity(); dismiss() }
        }
    }

    private func clearReview() {
        let id = pending?.review.id
        ticket = nil; pending = nil; confirming = false; state = nil
        if let id { Task { await abandon(id) } }
    }

    private func prepare(_ plan: TravelBookingPlan) {
        guard scenePhase == .active, !busy, plan.valid(at: .now) else { return }
        busy = true; state = nil
        let request = UUID()
        ticket = request
        Task {
            let response = try? await run(plan, nil)
            guard ticket == request else {
                if let id = response?.review?.id { await abandon(id) }
                return
            }
            busy = false; ticket = nil
            if let review = response?.review, scenePhase == .active, plan.valid(at: .now), review.expiresAt > .now {
                pending = Pending(plan: plan, review: review)
            } else {
                if let id = response?.review?.id { await abandon(id) }
                state = response?.status == .changed ? .changed : .unavailable
            }
        }
    }

    private func submit(_ reviewed: Pending) {
        guard scenePhase == .active, !busy, pending?.review.id == reviewed.review.id,
              reviewed.review.expiresAt > .now, reviewed.plan.valid(at: .now) else { return }
        busy = true; pending = nil; confirming = false
        Task {
            let response = try? await run(reviewed.plan, reviewed.review)
            busy = false
            if let response, let booking = response.confirmed(for: offer) {
                state = .booked(booking, localConfirmed: response.status == .bookedAndSaved)
            } else if response?.status == .changed {
                state = .changed
            } else if response?.status == .unavailable {
                state = .unavailable
            } else {
                state = .unknown
            }
        }
    }
}
