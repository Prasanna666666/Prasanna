import AtlasKit
import SwiftUI

struct PhoneHandoffView: View {
    @ObservedObject var model: PhoneModel
    @Environment(\.scenePhase) private var scene
    @Environment(\.dismiss) private var dismiss
    @State private var offers: [PhoneHandoff] = []
    @State private var moreOffers = false
    @State private var checkedAt = Date.distantPast
    @State private var selected: String?
    @State private var result: AnswerView?
    @State private var phase: TaskPhase?
    @State private var message: String?
    @State private var epoch = UUID()
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Group {
                if scene != .active { Color(uiColor: .systemBackground) }
                else {
                    TimelineView(.periodic(from: .now, by: 1)) { context in
                        listing(at: context.date)
                    }
                }
            }
            .navigationTitle("Handoffs")
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } } }
        }
        .task(id: scene) {
            guard scene == .active else { clear(); return }
            while !Task.isCancelled {
                await refresh()
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
            }
        }
        .onChange(of: model.isPaired) { if !model.isPaired { clear() } }
        .onDisappear { clear() }
    }

    private func listing(at now: Date) -> some View {
        let fresh = now.timeIntervalSince(checkedAt) < 12 && model.isPaired
        let live = fresh ? offers.filter { $0.expiresAt > now } : []
        return List {
            Section {
                Text("Follow a question you shared from your Mac. This phone doesn’t start it again or keep a copy offline.")
                    .font(.footnote)
                if let message { Text(message).font(.footnote) }
                if busy { ProgressView() }
                if !fresh && !offers.isEmpty { Text("Atlas is checking phone access again.").font(.footnote) }
                if live.isEmpty && !busy && message == nil && (fresh || offers.isEmpty) { Text("No current handoffs.") }
                if fresh && moreOffers { Text("Only the newest shared questions are shown.").font(.footnote) }
            }
            ForEach(live) { offer in
                Button {
                    selected = offer.id
                    result = nil
                    phase = nil
                    Task { await refresh() }
                } label: {
                    VStack(alignment: .leading) {
                        Text(offer.question)
                        Text(offer.phase.label + " · until " + offer.expiresAt.formatted(date: .omitted, time: .shortened))
                            .font(.footnote)
                    }
                }.disabled(busy)
            }
            if live.contains(where: { $0.id == selected }) {
                if let phase { Section("Shared question") { Text(phase.label) } }
                if let result {
                    Section("Answer from your Mac") {
                        Text(result.text)
                        if let coverage = result.coverageLine { Text(coverage).font(.footnote) }
                        ForEach(result.citations, id: \.id) { link in Text(link.label).font(.footnote) }
                    }
                }
            }
        }
    }

    private func clear() {
        epoch = UUID()
        offers = []
        moreOffers = false
        checkedAt = .distantPast
        selected = nil
        phase = nil
        result = nil
        message = nil
        busy = false
    }

    private func refresh() async {
        guard scene == .active, !busy, model.isPaired else { return }
        let current = epoch
        busy = true
        result = nil
        defer { if epoch == current { busy = false } }
        func active() -> Bool { !Task.isCancelled && epoch == current && scene == .active && model.isPaired }
        do {
            let raw = try await model.readHandoffs()
            let next = try PhoneHandoff.list(raw).filter { $0.expiresAt > .now }
            guard active() else { return }
            offers = next
            checkedAt = .now
            moreOffers = raw["more"] as? Bool == true
            message = nil
            guard let selected, next.contains(where: { $0.id == selected }) else {
                selected = nil; phase = nil
                return
            }
            let reply = try await model.readHandoffs(selected)
            guard active(), self.selected == selected,
                  reply["task_id"] as? String == selected,
                  offers.contains(where: { $0.id == selected && $0.expiresAt > .now }) else { return }
            let state = TaskPhase.from(coreState: reply["state"] as? String ?? "")
            guard state != .unknown else { throw AtlasError.core(code: "internal_error") }
            phase = state
            if let answer = reply["answer"] as? [String: Any], answer["task_id"] as? String == selected {
                result = AnswerView(answer)
            }
        } catch {
            if active() {
                offers = []; moreOffers = false; result = nil; phase = nil
                message = "Atlas can’t confirm phone access to the shared question."
            }
        }
    }
}
