import AtlasKit
import SwiftUI

struct PreparationWorkflowSheet: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.timeZone) private var zone
    @State private var recipe: PreparationWorkflow.Recipe = .event
    @State private var title = ""
    @State private var note = ""
    @State private var start = Date.now
    @State private var end = Date.now.addingTimeInterval(3600)
    @State private var addsFollowUp = false
    @State private var followUpDate = Date.now
    @State private var review: PreparationWorkflow?
    @State private var inFlight = false
    @State private var result: PreparationWorkflow.Result?
    @State private var requestingStop = false
    @State private var stopResult: PreparationWorkflow.StopResult?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Make a plan with notes", subtitle: "Save a local calendar entry or trip plan, plus a note and optional follow-up. Nothing is sent, booked or written to Apple Calendar.")
            if scenePhase == .active {
                if let review {
                    Text("\(review.recipe.areaLabel): \(review.title)").font(.headline)
                    Text("\(review.start.formatted()) to \(review.end.formatted())")
                    Text("Notes: \(review.title)").font(.headline)
                    ScrollView { Text(review.note).frame(maxWidth: .infinity, alignment: .leading) }.frame(maxHeight: 160)
                    if let day = review.followUpOn { Text("Private self-follow-up: \(day)").font(.headline) }
                    controls(review)
                } else {
                    Picker("Plan type", selection: $recipe) {
                        if model.availablePreparationRecipes.contains(.event) { Text("Calendar event").tag(PreparationWorkflow.Recipe.event) }
                        if model.availablePreparationRecipes.contains(.trip) { Text("Trip").tag(PreparationWorkflow.Recipe.trip) }
                    }
                    TextField("Plan and note title", text: $title)
                    DatePicker("Starts", selection: $start)
                    DatePicker("Ends", selection: $end)
                    TextEditor(text: $note).frame(height: 110).accessibilityLabel("Preparation note")
                    if end.timeIntervalSince(start) < 60 { Text("Choose an end at least one minute after the start.") }
                    if model.servedRecordDomains.contains(.commitments) {
                        Toggle("Add a private follow-up for myself", isOn: $addsFollowUp)
                        if addsFollowUp { DatePicker("Follow-up date", selection: $followUpDate, displayedComponents: .date) }
                    }
                    Button(addsFollowUp ? "Review three records" : "Review both records") {
                        review = PreparationWorkflow(title: title, note: note, start: start, end: end, followUpOn: addsFollowUp ? followUpDay : nil, recipe: recipe)
                    }.disabled(!model.availablePreparationRecipes.contains(recipe) ||
                               !PreparationWorkflow.canReview(title: title, note: note, start: start, end: end))
                }
            } else {
                Text("The private preview is hidden while Atlas is inactive.")
            }
            Button("Done") { dismiss() }.disabled(inFlight)
        }.padding(Space.xl).frame(width: 520)
        .interactiveDismissDisabled(inFlight)
        .onChange(of: model.availablePreparationRecipes, initial: true) { _, available in
            if !available.contains(recipe), let first = available.first, !inFlight { recipe = first }
        }
        .onChange(of: model.servedRecordDomains) { _, available in
            if !available.contains(.commitments) && !inFlight { addsFollowUp = false }
        }
    }

    @ViewBuilder
    private func controls(_ draft: PreparationWorkflow) -> some View {
        if inFlight {
            ProgressView("Saving the reviewed records…")
            Button("Stop this save") { requestStop(draft) }
                .keyboardShortcut(".", modifiers: .command)
                .accessibilityHint("Stops remaining local work and checks any records already saved.")
                .disabled(requestingStop || stopResult == .requested)
            if let stopResult { StateNotice(text: stopResult.message) }
        } else {
            switch result {
            case nil:
                HStack {
                    Button("Edit") { review = nil }
                    Button(draft.followUpOn == nil ? "Save both to Atlas" : "Save all three to Atlas") { submit(draft) }
                }
            case .saved:
                Text(draft.followUpOn == nil
                     ? "Saved the " + draft.recipe.areaLabel.lowercased() + " and note in Atlas. You can undo either record from Activity, as long as it hasn’t changed."
                     : "Saved the " + draft.recipe.areaLabel.lowercased() + ", note and self-follow-up in Atlas. You can undo each unchanged record from Activity.")
                Button("Open action history") {
                    model.select(.activity)
                    dismiss()
                }
            case .reversed:
                Text("The workflow stopped. No new records remain from this attempt.")
            case .changed:
                Text("A record from this save was already undone. Atlas didn’t run the workflow again or change the other records.")
            case .refused:
                Text("Atlas refused this attempt without saving new records. Check the reviewed areas before starting again.")
            case .partial(let report):
                Text("The workflow did not finish cleanly. Check these records before starting again.")
                ForEach(report.reversed, id: \.self) { Text(PreparationWorkflow.Result.PartialReport.name($0) + ": reversal confirmed") }
                ForEach(report.notConfirmedReversed, id: \.self) { Text(PreparationWorkflow.Result.PartialReport.name($0) + ": reversal not confirmed") }
                ForEach(report.outcomeUnknown, id: \.self) { Text(PreparationWorkflow.Result.PartialReport.name($0) + ": initial outcome unknown") }
                Button("Open action history") { model.select(.activity); dismiss() }
            case .needsReview:
                Text("Atlas couldn’t confirm that all records were saved or fully reversed. Check the reviewed areas and your action history before trying again.")
            case .unconfirmed:
                Text("Atlas did not receive a confirmed result. You can retry the same reviewed save without creating duplicate records.")
                Button("Retry the same save") { submit(draft) }
            }
        }
    }

    private var followUpDay: String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = zone
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: followUpDate)
    }

    private func submit(_ draft: PreparationWorkflow) {
        guard scenePhase == .active, !inFlight else { return }
        inFlight = true
        stopResult = nil
        Task {
            result = await model.savePreparationWorkflow(draft)
            inFlight = false
        }
    }

    private func requestStop(_ draft: PreparationWorkflow) {
        guard scenePhase == .active, inFlight, !requestingStop else { return }
        requestingStop = true
        Task {
            let reply = await model.stopPreparationWorkflow(draft)
            if inFlight, review == draft { stopResult = reply }
            requestingStop = false
        }
    }
}
