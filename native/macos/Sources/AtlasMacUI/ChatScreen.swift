import AtlasMacClient
import SwiftUI

@MainActor
struct ChatScreen: View {
    @ObservedObject var model: WorkspaceModel
    @State private var showSources = false
    @State private var share: ShareTask?
    private struct ShareTask: Identifiable { let id: String }
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Home").font(.largeTitle.weight(.semibold))
                    Text("Your private conversation").foregroundStyle(.secondary)
                }
                Spacer()
                if let choice = model.modelChoice {
                    Menu {
                        Button("Auto") { Task { await model.chooseModel("auto") } }
                        ForEach(choice.eligible ?? []) { candidate in
                            Button("\(candidate.modelId) · \(display(candidate.runtime))") { Task { await model.chooseModel(candidate.modelId) } }
                        }
                    } label: { Label(choice.choice == "auto" ? "Auto" : choice.choice, systemImage: "cpu") }
                        .disabled(model.modelChanging || model.running || model.waitingForRetry)
                        .accessibilityLabel("Model for the next answer")
                } else { Text("Model unavailable").font(.callout).foregroundStyle(.secondary) }
                Button { model.newChat() } label: { Label("New chat", systemImage: "square.and.pencil") }
                    .disabled(model.running || model.submitting || model.waitingForRetry)
            }.padding(20)
            Divider()
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 22) {
                        if model.turns.isEmpty {
                            Text("What’s on your mind?").font(.largeTitle.weight(.medium)).padding(.top, 40)
                            Text("Choose the sources for your question. Atlas checks access before reading.").foregroundStyle(.secondary)
                        }
                        ForEach(model.turns) { turn in
                            VStack(alignment: .leading, spacing: 16) {
                                HStack {
                                    Spacer(minLength: 48)
                                    Text(turn.question).textSelection(.enabled).padding(14)
                                        .background(Color.accentColor.opacity(0.13), in: RoundedRectangle(cornerRadius: 18))
                                }
                                if turn.freshness != .current {
                                    Text(turn.freshness == .offline ? "Core offline — task state unavailable" :
                                            turn.freshness == .reconnecting ? "Checking current task status" : "Current task state unavailable")
                                        .foregroundStyle(.secondary)
                                } else if let answer = turn.answer { AnswerCard(answer: answer, model: model) }
                                else {
                                    Label(turn.state.title, systemImage: turn.state.terminal ? "info.circle" : "hourglass").foregroundStyle(.secondary)
                                    if turn.state.hasAnswer { Text("No answer currently available.").foregroundStyle(.secondary) }
                                }
                                Button("Read on a paired device…") {
                                    share = ShareTask(id: turn.taskID)
                                    Task { await model.loadDevices() }
                                }.disabled(!model.connected || model.handoffBusy)
                            }.id(turn.taskID)
                        }
                    }.frame(maxWidth: 850, alignment: .leading).padding(24).frame(maxWidth: .infinity)
                }.onChange(of: model.turns.count) {
                    if let id = model.turns.last?.taskID { withAnimation { proxy.scrollTo(id, anchor: .bottom) } }
                }
            }
            Divider(); composer
        }.sheet(item: $share) { selected in
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("Continue reading on a paired device").font(.title2.weight(.semibold))
                    Spacer()
                    Button("Done") { share = nil }.keyboardShortcut(.cancelAction)
                }
                Text("Choose a device. The Core checks this task and the device grant. A read-only share cannot start another question or approve anything. With control, that device can also stop, pause, resume, continue and decide the held steps of this task only. Either share expires.")
                    .foregroundStyle(.secondary)
                if let devices = model.devices {
                    let active = devices.devices.filter { !$0.isRevoked }
                    if active.isEmpty { Text("No active paired devices are available.") }
                    ForEach(active) { device in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(device.label).font(.headline)
                                Text("Device · " + String(device.deviceId.suffix(4)) + " · " + device.connection).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button("Share read-only") { Task { await model.shareTask(selected.id, device: device); share = nil } }
                                .disabled(model.handoffBusy)
                            Button("Share with control") { Task { await model.shareTask(selected.id, device: device, control: true); share = nil } }
                                .disabled(model.handoffBusy)
                        }
                    }
                } else {
                    Text(model.handoffBusy ? "Checking enrolled devices…" : "Device information unavailable.")
                        .foregroundStyle(.secondary)
                }
                Button("Remove this task’s shared access", role: .destructive) {
                    Task { await model.revokeTaskHandoff(selected.id); share = nil }
                }.disabled(model.handoffBusy)
            }.padding(24).frame(minWidth: 480, minHeight: 260)
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Button { showSources.toggle() } label: {
                    Label("\(model.selectedSources.count) sources", systemImage: "line.3.horizontal.decrease.circle")
                }.popover(isPresented: $showSources) {
                    VStack(alignment: .leading, spacing: 12) {
                        Text("Sources for this question").font(.headline)
                        if model.allowedSources.isEmpty { Text("No permitted sources currently available.") }
                        ForEach(model.allowedSources, id: \.self) { source in
                            Toggle(display(source), isOn: Binding(
                                get: { model.selectedSources.contains(source) },
                                set: { allowed in if allowed { model.selectedSources.insert(source) } else { model.selectedSources.remove(source) } }
                            ))
                        }
                    }.padding(18).frame(width: 320)
                }.disabled(model.running || model.waitingForRetry)
                Toggle("Temporary", isOn: $model.temporary).toggleStyle(.switch)
                    .disabled(!model.turns.isEmpty || model.running || model.waitingForRetry)
                    .help("Saved facts are not read or learned. Core task history is still retained.")
                Spacer()
                if model.running {
                    Button("Resume status") { model.resumeStatus() }
                    Button("Stop") { Task { await model.cancelTask() } }
                    if model.agentRun {
                        Button(model.agentPaused ? "Resume work" : "Pause after this step") { Task { await model.setAgentPaused(!model.agentPaused) } }
                    }
                } else {
                    Button("Work through it") { Task { await model.ask(agent: true) } }.disabled(!model.canAsk)
                }
            }
            if model.waitingForReply {
                Text("One question before I start: what result do you want from this request?").font(.callout)
                HStack {
                    TextField("Your answer", text: $model.reply).textFieldStyle(.roundedBorder).accessibilityLabel("Your answer")
                    Button("Continue") { Task { await model.replyToAgentRun() } }.disabled(model.reply.isEmpty)
                }
            }
            if model.waitingForRetry {
                Text("The submission result is unknown. Retry the same request or check Past chats.").font(.callout).foregroundStyle(.secondary)
                HStack {
                    Button("Retry same submission") { Task { await model.retrySubmission() } }.buttonStyle(.borderedProminent)
                    Button("Check history instead") { model.abandonRetry(); model.destination = .history }
                }
            }
            HStack(alignment: .bottom) {
                TextField("Ask Atlas", text: $model.draft, axis: .vertical).lineLimit(1...7).textFieldStyle(.roundedBorder)
                    .disabled(model.submitting || model.waitingForRetry).accessibilityLabel("Question")
                Button { Task { await model.ask() } } label: { Image(systemName: "arrow.up.circle.fill").font(.title) }
                    .buttonStyle(.plain).foregroundStyle(model.canAsk ? Color.accentColor : Color.secondary)
                    .disabled(!model.canAsk).accessibilityLabel("Send question").keyboardShortcut(.return, modifiers: .command)
            }
            if model.selectedSources.isEmpty { Text("Select a permitted source before sending.").font(.caption).foregroundStyle(.secondary) }
        }.padding(18).frame(maxWidth: 850).frame(maxWidth: .infinity)
    }
}

@MainActor
private struct AnswerCard: View {
    let answer: AnswerEnvelope
    @ObservedObject var model: WorkspaceModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack { Image(systemName: "sparkle"); Text("Atlas").font(.headline)
                Text(display(answer.verification.status)).font(.caption).foregroundStyle(.secondary) }
            Text(answer.answer).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            if !answer.citations.isEmpty {
                DisclosureGroup("Sources (\(answer.citations.count))") {
                    ForEach(Array(answer.citations.indices), id: \.self) { index in
                        let citation = answer.citations[index]
                        VStack(alignment: .leading, spacing: 5) {
                            if let quote = citation.quote { Text(quote).textSelection(.enabled) }
                            Text(display(citation.evidence.sourceType)).font(.caption).foregroundStyle(.secondary)
                            Button("Open original passage") {
                                Task { await model.openSource(taskID: answer.taskId, index: index, citation: citation) }
                            }.disabled(answer.verification.citationFailures.contains(index))
                        }.padding(.vertical, 5)
                    }
                }
            }
            DisclosureGroup("Answer details") {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Coverage: \(display(answer.coverage.state)) · \(answer.coverage.searched) searched")
                    ForEach(answer.limitations, id: \.self) { Text(display($0)) }
                    ForEach(Array(answer.notSearched.indices), id: \.self) { index in
                        Text("Not searched: \(display(answer.notSearched[index].sourceType)) · \(display(answer.notSearched[index].reasonCode))")
                    }
                    ForEach((answer.withheldSources ?? []).map(\.sourceType), id: \.self) { Text("Withheld: \(display($0))") }
                    ForEach((answer.searchAttemptedSources ?? []).map(\.sourceType), id: \.self) { Text("Attempted, not established: \(display($0))") }
                    Text("Model: \(answer.model?.modelId ?? "Not reported")")
                    Text("Runtime: \(answer.model?.runtime ?? "Not reported")")
                    Text("Input tokens: \(answer.activity?.inputTokens.map { String($0) } ?? "Not reported")")
                    Text("Output tokens: \(answer.activity?.outputTokens.map { String($0) } ?? "Not reported")")
                    Text("Speed: \(answer.activity?.tokensPerSecond.map { $0.formatted(.number.precision(.fractionLength(2))) + " tokens/s" } ?? "Not reported")")
                    Text("Search calls: \(answer.activity?.modelSearches.map { String($0) } ?? "Not reported")")
                }.font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}
