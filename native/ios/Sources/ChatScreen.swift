import SwiftUI
import Foundation
import UIKit
import AtlasMacClient

@MainActor
struct MobileChatView: View {
    @ObservedObject var state: MobileState
    @State private var showSources = false
    @State private var showCitation = false

    var body: some View {
        VStack(spacing: 0) {
            LinkStatusView(state: state).padding(.horizontal, 12).padding(.top, 8)
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 18) {
                        if state.currentTurns.isEmpty {
                            VStack(alignment: .leading, spacing: 10) {
                                Text("What matters today?").font(.largeTitle.weight(.semibold))
                                Text("Ask Atlas using the sources permitted for this paired device.")
                                    .foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.top, 28)
                        }
                        ForEach(Array(state.currentTurns)) { turn in
                            MobileTurnView(turn: turn, state: state) { index in
                                showCitation = true
                                Task { await state.openCitation(turn.id, index: index) }
                            }
                            .id(turn.id)
                        }
                    }
                    .frame(maxWidth: 740)
                    .padding(18)
                    Color.clear.frame(height: 1).id("bottom")
                }
                .onChange(of: state.turns.count) { _, _ in
                    withAnimation { proxy.scrollTo("bottom", anchor: .bottom) }
                }
            }
            composer
        }
        .navigationTitle("Chat")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("New chat", systemImage: "square.and.pencil") { state.newChat() }
                    .labelStyle(.iconOnly)
                    .disabled(state.unresolvedTurn != nil || state.isSubmitting)
            }
        }
        .sheet(isPresented: $showSources) { sourceSheet }
        .sheet(isPresented: $showCitation, onDismiss: { state.clearCitation() }) {
            NavigationStack {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if let text = state.citationText { Text(text).textSelection(.enabled) }
                        else { Text(state.citationNotice ?? "No current source is open.").foregroundStyle(.secondary) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading).padding()
                }
                .navigationTitle("Source evidence")
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showCitation = false } } }
            }
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 6) {
            MobileAttachmentPreview(state: state)
            HStack(spacing: 8) {
                MobileAttachmentControls(state: state)
                Button {
                    showSources = true
                } label: {
                    Label("Sources \(state.selectedSources.count)", systemImage: "line.3.horizontal.decrease.circle")
                        .font(.caption.weight(.medium))
                }
                Spacer()
                Toggle("Temporary", isOn: $state.temporary).font(.caption)
                    .fixedSize(horizontal: true, vertical: false)
            }
            HStack(alignment: .bottom) {
                TextField("Ask Atlas…", text: $state.draft, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityLabel("Question")
                Button {
                    Task { await state.send() }
                } label: {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.system(size: 34))
                }
                .frame(minWidth: 44, minHeight: 44)
                .accessibilityLabel("Send question")
                .disabled(!state.canSend)
            }
            Text("Model choice is controlled on the Mac. Actual model and response metrics appear with a confirmed answer.")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(12)
        .background(.ultraThinMaterial)
    }

    private var sourceSheet: some View {
        NavigationStack {
            List {
                Section {
                    if state.allowedSources.isEmpty {
                        Text("No qualified source permission was supplied for this device.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(state.allowedSources, id: \.self) { source in
                        Toggle(source.capitalized, isOn: Binding(
                            get: { state.selectedSources.contains(source) },
                            set: { state.changeSource(source, include: $0) }
                        ))
                    }
                } footer: {
                    Text("Choose only the sources for this question. The Core checks their current grants and device ceiling again when you send.")
                }
            }
            .navigationTitle("Sources for this question")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showSources = false } } }
        }
    }
}

@MainActor
struct MobileTurnView: View {
    let turn: MobileTurn
    @ObservedObject var state: MobileState
    let openCitation: (Int) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Spacer(minLength: 38)
                Text(turn.question).textSelection(.enabled)
                    .padding(12)
                    .background(Color.accentColor.opacity(0.13), in: RoundedRectangle(cornerRadius: 16))
            }
            if state.isAuthorized, let answer = turn.answer {
                MobileAnswerView(answer: answer, openCitation: openCitation)
            } else if let task = turn.task {
                Label("Last observed: " + task.state.title, systemImage: task.state == .completed ? "checkmark.circle" : "clock")
                    .font(.subheadline.weight(.medium))
                if !state.isAuthorized { Text("Current state unavailable.").font(.caption) }
                if state.isAuthorized, task.cancelRequested { Text("Stop requested; waiting for the Core.").font(.caption) }
                if state.isAuthorized, let step = task.nextStep { Text(step).font(.caption).foregroundStyle(.secondary) }
            } else {
                Label("Request not yet confirmed", systemImage: "clock")
                    .font(.subheadline)
            }
            if let issue = turn.issue {
                Text(issue).font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 16) {
                if turn.taskID != nil {
                    Button("Refresh") { Task { await state.refreshTask(turn.id) } }
                        .disabled(!state.isAuthorized || state.isSubmitting)
                }
                if turn.pending, turn.taskID != nil {
                    Button("Stop", role: .destructive) { Task { await state.stop(turn.id) } }
                        .disabled(!state.isAuthorized || state.isSubmitting)
                }
                if turn.taskID == nil, !state.isSubmitting, !turn.abandoned {
                    Button("Retry same request") { Task { await state.retryUnconfirmed(turn.id) } }
                        .disabled(!state.isAuthorized)
                    Button("Leave unconfirmed") { state.leaveUnconfirmed(turn.id) }
                }
            }
            .font(.subheadline)
        }
        .accessibilityElement(children: .contain)
    }
}

@MainActor
struct MobileAnswerView: View {
    let answer: AnswerEnvelope
    let openCitation: ((Int) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Atlas", systemImage: "sparkle")
                .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            Text(answer.answer).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            if !answer.limitations.isEmpty {
                DisclosureGroup("Limitations") {
                    ForEach(Array(answer.limitations.enumerated()), id: \.offset) { _, value in
                        Text(value).font(.caption).foregroundStyle(.secondary)
                    }
                }.font(.subheadline)
            }
            if !answer.citations.isEmpty {
                DisclosureGroup("Sources (\(answer.citations.count))") {
                    ForEach(Array(answer.citations.enumerated()), id: \.offset) { index, citation in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(citation.evidence.sourceType.capitalized).font(.caption.weight(.semibold))
                            if let quote = citation.quote { Text(quote).font(.footnote).textSelection(.enabled) }
                            if let openCitation {
                                Button("Open source evidence") { openCitation(index) }
                                    .font(.caption.weight(.medium))
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 4)
                    }
                }.font(.subheadline)
            }
            DisclosureGroup("Details") {
                VStack(alignment: .leading, spacing: 7) {
                    detail("Model", answer.model?.modelId)
                    detail("Role", answer.model?.role)
                    detail("Runtime", answer.model?.runtime)
                    detail("Selection", answer.activity?.modelSelection)
                    detail("Input tokens", answer.activity?.inputTokens.map { String($0) })
                    detail("Output tokens", answer.activity?.outputTokens.map { String($0) })
                    detail("Generation", answer.activity?.generationMs.map { "\($0) ms" })
                    detail("Speed", answer.activity?.tokensPerSecond.map { String(format: "%.1f tokens/s", $0) })
                    detail("Coverage", answer.coverage.state)
                    detail("Searched items", String(answer.coverage.searched))
                    detail("Total items", answer.coverage.total.map { String($0) })
                    detail("As of", answer.coverage.asOf)
                    detail("Verification", answer.verification.status)
                    ForEach(Array(answer.notSearched.enumerated()), id: \.offset) { _, source in
                        detail("Not searched: \(source.sourceType)", source.reasonCode)
                    }
                    ForEach(Array((answer.withheldSources ?? []).enumerated()), id: \.offset) { _, source in
                        detail("Withheld: \(source.sourceType)", source.reasonCode)
                    }
                    Text("Only actual fields returned by the Core are shown. Unreported values are not estimated.")
                        .font(.caption2).foregroundStyle(.secondary)
                }.padding(.top, 8)
            }.font(.subheadline)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 16))
    }

    private func detail(_ name: String, _ value: String?) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(name).foregroundStyle(.secondary)
            Spacer(minLength: 8)
            Text(value ?? "Unavailable").multilineTextAlignment(.trailing)
        }.font(.caption)
    }
}
