import AtlasKit
import SwiftUI

/// A read-only check of the owner-selected steps; no connector is invoked.
struct WorkflowPreflightSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @State private var choices: [CapabilityView] = []
    @State private var steps: [String] = []
    @State private var review: [CapabilityView]?
    @State private var reviewID: UUID?
    @State private var notice: String?
    @State private var request: UUID?
    private let maxSteps = 3

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Check a workflow", subtitle: "Choose up to three actions in order. Atlas checks what is currently set up without running anything.")
            if request != nil { ProgressView("Checking current setup…") }
            if let notice { StateNotice(text: notice, style: .warning) }
            ScrollView {
                VStack(alignment: .leading, spacing: Space.sm) {
                    selectedSteps
                    ForEach(choices.filter { !steps.contains($0.id) }) { choice in
                        Button("Add: " + choice.title) { append(choice.id) }
                            .disabled(request != nil || steps.count >= maxSteps)
                    }
                }
            }.frame(maxHeight: 340)
            if let review {
                StateNotice(text: review.allSatisfy { $0.group == .works }
                    ? "The listed steps are available individually. This does not confirm they can run together."
                    : "At least one step is not available now. Nothing ran.")
            }
            HStack {
                Button("Check selected steps") { start(checkSelection: true) }.disabled(steps.isEmpty || request != nil)
                Button("Refresh action list") { start(checkSelection: false) }.disabled(request != nil)
                Button("Done") { dismiss() }
            }
        }
        .padding(Space.xl).frame(width: 560, height: 480)
        .onAppear { start(checkSelection: false) }
        .task(id: reviewID) {
            guard let checked = reviewID else { return }
            do { try await Task.sleep(for: .seconds(30)) } catch { return }
            guard !Task.isCancelled, reviewID == checked else { return }
            review = nil
            notice = "This was a point-in-time check. Check again for current availability."
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear { clear() }
    }

    private var selectedSteps: some View {
        ForEach(steps, id: \.self) { id in
            let checked = review?.first { $0.id == id }
            let title = choices.first { $0.id == id }?.title ?? "Unavailable action"
            HStack {
                Text("\((steps.firstIndex(of: id) ?? 0) + 1). \(title)")
                Spacer()
                if let checked { Text(checked.stateLine).font(.caption) }
                Button("Remove") { steps.removeAll { $0 == id }; review = nil; reviewID = nil; notice = nil }
                    .disabled(request != nil)
            }
        }
    }

    private func append(_ id: String) {
        guard request == nil, !steps.contains(id), steps.count < maxSteps else { return }
        steps.append(id)
        review = nil
        reviewID = nil
        notice = nil
    }

    private func start(checkSelection: Bool) {
        guard request == nil, scenePhase == .active else { return }
        let ticket = UUID()
        request = ticket
        review = nil
        reviewID = nil
        notice = nil
        Task { @MainActor in
            let fresh = await model.readWorkflowActions()
            guard request == ticket, scenePhase == .active else { return }
            request = nil
            guard let fresh else {
                notice = "Atlas could not verify the current action list. No step is confirmed."
                return
            }
            choices = fresh
            guard !fresh.isEmpty else { notice = "No actions are listed by this Mac."; return }
            guard checkSelection else { return }
            let checked = steps.compactMap { id in fresh.first { $0.id == id } }
            guard checked.count == steps.count else {
                notice = "A selected action is no longer listed. Remove it and check again."
                return
            }
            review = checked
            reviewID = UUID()
        }
    }

    private func clear() {
        request = nil
        choices = []
        steps = []
        review = nil
        reviewID = nil
        notice = nil
    }
}
