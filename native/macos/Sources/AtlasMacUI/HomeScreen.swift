import AppKit
import AtlasMacClient
import SwiftUI
import UniformTypeIdentifiers

/// Home is the chat. Empty, it is a greeting with the field in the middle; the first question moves the field to the bottom, where it stays.
@MainActor
struct HomeScreen: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        Group {
            if model.turns.isEmpty && model.pendingQuestion == nil {
                VStack(spacing: 26) {
                    Spacer()
                    Image(systemName: "a.circle.fill").font(.system(size: 58)).foregroundStyle(AtlasStyle.accent).accessibilityHidden(true)
                    Text(greeting).font(AtlasStyle.display(38)).foregroundStyle(AtlasStyle.text).accessibilityAddTraits(.isHeader)
                    AskField(model: model).frame(maxWidth: 720)
                    if model.connected && model.allowedSources.isEmpty && model.isFirstRun {
                        VStack(spacing: 8) {
                            Button("Allow Atlas to read your records") { Task { await model.allowDefaultSources() } }
                                .buttonStyle(AtlasButtonStyle(solid: true))
                            QuietLine(text: "Documents, photos, calendar, notes and mail, read on this Mac. Money and health follow after a tested backup, in Settings.")
                                .multilineTextAlignment(.center)
                        }
                    } else if let notice = model.modelNotice {
                        QuietLine(text: notice)
                    }
                    Spacer(); Spacer()
                }
                .padding(32).frame(maxWidth: .infinity, maxHeight: .infinity).background(AtlasStyle.canvas)
                .transition(.opacity)
            } else {
                ChatScreen(model: model).transition(.opacity)
            }
        }
        .animation(.spring(duration: 0.4), value: model.turns.isEmpty && model.pendingQuestion == nil)
        .task { await model.refreshToday(); await model.refreshHistory() }
    }

    private var greeting: String {
        let hour = Calendar.current.component(.hour, from: Date())
        if hour < 12 { return "Good morning" }
        if hour < 18 { return "Good afternoon" }
        return "Good evening"
    }
}

/// The one Ask field. Enter sends, Shift+Enter starts a new line.
/// NA-34: Attach is an icon only. The chosen picture shows as a chip; what this Mac recognises in it goes with the question, never the picture.
@MainActor
struct AskField: View {
    @ObservedObject var model: WorkspaceModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .bottom, spacing: 16) {
                Button { chooseFile() } label: {
                    Image(systemName: "plus.circle").font(.system(size: 22))
                }
                .buttonStyle(.plain)
                .foregroundStyle(AtlasStyle.muted)
                .accessibilityLabel("Attach a picture")
                if let internet = model.internetForAnswers {  // the Core's owner switch, the same one as in Settings; off means no outside request
                    Button { Task { await model.setInternetForAnswers(!internet) } } label: {
                        Image(systemName: "globe").font(.system(size: 19))
                    }
                    .buttonStyle(.plain).foregroundStyle(internet ? AtlasStyle.accent : AtlasStyle.muted)
                    .help(internet ? "Internet is on" : "Internet is off")
                    .accessibilityLabel("Internet").accessibilityValue(internet ? "On" : "Off")
                }
                TextField("Ask Atlas", text: $model.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(AtlasStyle.lead)
                    .lineLimit(1...6)
                    .foregroundStyle(AtlasStyle.text)
                    .onKeyPress(keys: [.return]) { press in
                        if press.modifiers.contains(.shift) { return .ignored }
                        if model.canAsk { Task { await model.ask() } }
                        return .handled
                    }
                    .accessibilityLabel("Ask Atlas")
                if model.running {
                    Button { Task { await model.cancelTask() } } label: {
                        Image(systemName: "stop.circle.fill").font(.system(size: 30))
                    }
                    .buttonStyle(.plain).foregroundStyle(AtlasStyle.accent).accessibilityLabel("Stop")
                } else {
                    Button { Task { await model.ask() } } label: {
                        Image(systemName: "arrow.up.circle.fill").font(.system(size: 30))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(model.canAsk ? AtlasStyle.accent : AtlasStyle.muted)
                    .disabled(!model.canAsk)
                    .accessibilityLabel("Send")
                }
            }
            .modifier(ComposerSurface())
            if let file = model.attachedPicture {
                HStack(spacing: 8) {
                    Image(systemName: "photo").foregroundStyle(AtlasStyle.muted)
                    Text(file.lastPathComponent).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.text).lineLimit(1)
                    if model.photoSeen == nil { ProgressView().controlSize(.small) }
                    Button { Task { await model.attach(nil) } } label: {
                        Image(systemName: "xmark.circle.fill")
                    }
                    .buttonStyle(.plain).foregroundStyle(AtlasStyle.muted)
                    .accessibilityLabel("Remove attachment")
                }
                .padding(.horizontal, 10).padding(.vertical, 6)
                // NA-51: no box around the chip; a hairline rule only.
                .overlay(alignment: .bottom) { HairlineRule() }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .task { await model.loadInternetForAnswers() }
    }
}

extension AskField {
    /// NA-34: one file, chosen with the system open panel. Cancelling keeps the current choice.
    private func chooseFile() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.allowedContentTypes = [.image]
        if panel.runModal() == .OK, let url = panel.url { Task { await model.attach(url) } }
    }
}
